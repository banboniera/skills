"""Durable approvals, reservations, and one-use confirmation batches."""

import json
import os
import secrets
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, Context, Decimal, localcontext
from itertools import chain
from pathlib import Path

from profiles import fingerprint

_SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    fields TEXT NOT NULL,
    answer TEXT NOT NULL,
    budget TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES plans(id),
    key TEXT NOT NULL,
    amount TEXT NOT NULL,
    cost TEXT
);
CREATE INDEX IF NOT EXISTS sessions_plan ON sessions(plan_id);
CREATE TABLE IF NOT EXISTS pending_launch (
    ticket INTEGER PRIMARY KEY REFERENCES sessions(id)
);
CREATE TABLE IF NOT EXISTS freezes (
    id TEXT PRIMARY KEY,
    target TEXT NOT NULL,
    digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS experiments (
    freeze_id TEXT PRIMARY KEY REFERENCES freezes(id),
    fields TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS batches (
    digest TEXT PRIMARY KEY,
    freeze_id TEXT NOT NULL REFERENCES freezes(id),
    plan_id TEXT REFERENCES plans(id)
);
CREATE TABLE IF NOT EXISTS panels (
    batch_digest TEXT PRIMARY KEY REFERENCES batches(digest),
    holdout TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS inspections (
    digest TEXT PRIMARY KEY,
    holdout TEXT NOT NULL UNIQUE,
    freeze_id TEXT NOT NULL REFERENCES freezes(id)
);
CREATE INDEX IF NOT EXISTS inspections_freeze ON inspections(freeze_id);
"""


def _money(amount: Decimal) -> str:
    if not amount.is_finite() or amount < 0:
        msg = "money must be finite and nonnegative"
        raise ValueError(msg)
    return str(amount)


def session_ceiling(cap: Decimal, count: int) -> Decimal:
    with localcontext(Context(prec=MAX_PREC, Emin=MIN_EMIN, Emax=MAX_EMAX)):
        return cap * count


def _status(db: sqlite3.Connection, plan_id: str) -> dict:
    rows = db.execute(
        """SELECT plans.budget, sessions.amount, sessions.cost
           FROM plans LEFT JOIN sessions ON sessions.plan_id = plans.id
           WHERE plans.id = ?""",
        (plan_id,),
    )
    first = rows.fetchone()
    if first is None:
        raise KeyError(plan_id)
    budget = Decimal(first[0])
    settled = reserved = Decimal(0)
    # The admission decision cannot inherit rounding from the caller's context.
    with localcontext(Context(prec=MAX_PREC, Emin=MIN_EMIN, Emax=MAX_EMAX)):
        for _, amount, cost in chain((first,), rows):
            if cost is not None:
                settled += Decimal(cost)
            elif amount is not None:
                reserved += Decimal(amount)
        left = budget - settled - reserved
    return {"budget": budget, "settled": settled, "reserved": reserved, "left": left}


@dataclass(frozen=True)
class Freeze:
    id: str
    digest: str
    experiment: dict | None
    holdout: str | None = None
    registered: bool = False

    @property
    def legacy(self):
        return self.experiment is None

    def check_design(self, design):
        if not self.legacy and fingerprint(self.experiment["design"]) != fingerprint(
            design
        ):
            msg = "confirmation suite does not match the frozen design"
            raise ValueError(msg)


def _available(db, freeze_id):
    row = db.execute(
        """SELECT freezes.digest, fields,
                  EXISTS(SELECT 1 FROM batches WHERE freeze_id = freezes.id)
           FROM freezes
           LEFT JOIN experiments ON experiments.freeze_id = freezes.id
           WHERE freezes.id = ?""",
        (freeze_id,),
    ).fetchone()
    if row is None:
        msg = f"unknown freeze {freeze_id}"
        raise ValueError(msg)
    if row[1] is not None and row[2]:
        msg = f"freeze {freeze_id} already registered; use a fresh freeze"
        raise ValueError(msg)
    # Historical candidate-only freezes have no experiment row.
    return Freeze(freeze_id, row[0], json.loads(row[1]) if row[1] is not None else None)


def _inspected(db, freeze, batch_digest, holdout):
    # Match either identity, or the one allowed panel of a modern experiment.
    # Both inspection and registration hold the write lock through the transition.
    row = db.execute(
        """SELECT digest, holdout, freeze_id FROM inspections
           WHERE digest = ? OR holdout = ? OR freeze_id = ?""",
        (batch_digest, holdout, None if freeze.legacy else freeze.id),
    ).fetchone()
    if row is not None and row != (batch_digest, holdout, freeze.id):
        msg = "confirmation already inspected; use the original freeze, tree and panel"
        raise ValueError(msg)
    return row is not None


class Ledger:
    def __init__(self, path: Path | None = None):
        if path is None:
            state = Path(
                os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
            )
            path = state / "omp-trials/ledger.db"
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _connect(self):
        # Per-operation connections work across threads and processes. Explicit
        # transactions are committed or rolled back by the connection manager.
        with (
            closing(
                sqlite3.connect(
                    self.path,
                    isolation_level=None,
                    autocommit=sqlite3.LEGACY_TRANSACTION_CONTROL,
                )
            ) as db,
            db,
        ):
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def record_plan(self, fields: dict, answer: str, budget: Decimal) -> str:
        plan_id = secrets.token_hex(6)
        with self._connect() as db:
            db.execute(
                "INSERT INTO plans (id, fields, answer, budget) VALUES (?, ?, ?, ?)",
                (
                    plan_id,
                    json.dumps(fields, allow_nan=False),
                    answer,
                    _money(budget),
                ),
            )
        return plan_id

    def reserve_sessions(
        self, plan_id: str, keys: list[str], cap: Decimal
    ) -> list[int] | None:
        """Reserve every session or none, including across concurrent invocations."""
        stored = _money(cap)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if session_ceiling(cap, len(keys)) > _status(db, plan_id)["left"]:
                return None
            tickets = [
                db.execute(
                    "INSERT INTO sessions (plan_id, key, amount) VALUES (?, ?, ?)",
                    (plan_id, key, stored),
                ).lastrowid
                for key in keys
            ]
            db.executemany(
                "INSERT INTO pending_launch VALUES (?)", ((t,) for t in tickets)
            )
            return tickets

    def start(self, ticket: int) -> bool:
        with self._connect() as db:
            return bool(
                db.execute(
                    "DELETE FROM pending_launch WHERE ticket = ?", (ticket,)
                ).rowcount
            )

    def recover(self, plan_id: str) -> int:
        # Legacy and in-flight tickets have no pending marker. Never guess spend.
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            _status(db, plan_id)
            count = db.execute(
                """UPDATE sessions SET cost = '0' WHERE plan_id = ?
                   AND cost IS NULL AND id IN (SELECT ticket FROM pending_launch)""",
                (plan_id,),
            ).rowcount
            db.execute(
                """DELETE FROM pending_launch WHERE ticket IN
                   (SELECT id FROM sessions WHERE plan_id = ?)""",
                (plan_id,),
            )
            return count

    def settle(self, session: int, cost: Decimal) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM pending_launch WHERE ticket = ?", (session,))
            if not db.execute(
                "UPDATE sessions SET cost = ? WHERE id = ? AND cost IS NULL",
                (_money(cost), session),
            ).rowcount:
                msg = f"no open reservation for session {session}"
                raise KeyError(msg)

    def status(self, plan_id: str) -> dict:
        with self._connect() as db:
            return _status(db, plan_id)

    def freeze(self, target: str, experiment: dict) -> str:
        if not isinstance(experiment, dict) or not experiment.get("design"):
            msg = "new freezes require an experiment design"
            raise ValueError(msg)
        freeze_id = secrets.token_hex(6)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO freezes (id, target, digest) VALUES (?, ?, ?)",
                (freeze_id, target, fingerprint(experiment)),
            )
            db.execute(
                "INSERT INTO experiments (freeze_id, fields) VALUES (?, ?)",
                (freeze_id, json.dumps(experiment, allow_nan=False)),
            )
        return freeze_id

    def require_freeze(self, freeze_id: str) -> None:
        """Inspection can name either an unused or an already registered freeze."""
        with self._connect() as db:
            if not db.execute(
                "SELECT 1 FROM freezes WHERE id = ?", (freeze_id,)
            ).fetchone():
                msg = f"unknown freeze {freeze_id}"
                raise ValueError(msg)

    def available(self, freeze_id: str) -> Freeze:
        """Check the freeze before opening any holdout files."""
        with self._connect() as db:
            return _available(db, freeze_id)

    def inspect(self, batch_digest: str, freeze_id: str, holdout: str) -> None:
        """Pin an unregistered holdout before exposing any inspection results."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            freeze = _available(db, freeze_id)
            if _inspected(db, freeze, batch_digest, holdout):
                return
            if db.execute(
                """SELECT 1 FROM batches WHERE digest = ?
                   UNION ALL SELECT 1 FROM panels WHERE holdout = ?""",
                (batch_digest, holdout),
            ).fetchone():
                msg = "confirmation batch or cases already registered"
                raise ValueError(msg)
            db.execute(
                "INSERT INTO inspections VALUES (?, ?, ?)",
                (batch_digest, holdout, freeze_id),
            )

    def register(
        self,
        batch_digest: str,
        freeze_id: str,
        design: dict | None,
        holdout: str,
    ) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            freeze = _available(db, freeze_id)
            freeze.check_design(design)
            if _inspected(db, freeze, batch_digest, holdout):
                db.execute("DELETE FROM inspections WHERE digest = ?", (batch_digest,))
            if not db.execute(
                "INSERT INTO batches (digest, freeze_id) VALUES (?, ?) ON CONFLICT(digest) DO NOTHING",
                (batch_digest, freeze_id),
            ).rowcount:
                msg = f"confirmation batch {batch_digest} is already registered"
                raise ValueError(msg)

            if not db.execute(
                "INSERT INTO panels VALUES (?, ?) ON CONFLICT(holdout) DO NOTHING",
                (batch_digest, holdout),
            ).rowcount:
                msg = "confirmation cases are already registered"
                raise ValueError(msg)

    def registration(self, batch_digest: str, *, inspect: bool) -> Freeze | None:
        with self._connect() as db:
            row = db.execute(
                """SELECT freezes.id, freezes.digest, experiments.fields,
                          panels.holdout, batches.plan_id FROM batches
                   JOIN freezes ON batches.freeze_id = freezes.id
                   LEFT JOIN experiments ON experiments.freeze_id = freezes.id
                   LEFT JOIN panels ON panels.batch_digest = batches.digest
                   WHERE batches.digest = ?""",
                (batch_digest,),
            ).fetchone()
        if row is None:
            return None
        if row[4] is not None and not inspect:
            msg = "confirmation batch has already been claimed"
            raise ValueError(msg)
        return Freeze(
            row[0],
            row[1],
            json.loads(row[2]) if row[2] is not None else None,
            row[3],
            registered=True,
        )

    def claim(self, batch_digest: str, plan_id: str, digest: str) -> str | None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT batches.plan_id, freezes.digest FROM batches
                   JOIN freezes ON batches.freeze_id = freezes.id WHERE batches.digest = ?""",
                (batch_digest,),
            ).fetchone()
            if row is None:
                return "confirmation batch is not registered"
            if row[0] is not None:
                return "confirmation batch has already been claimed"
            if row[1] != digest:
                return "confirmation candidate or experiment does not match the freeze"
            if (
                db.execute("SELECT id FROM plans WHERE id = ?", (plan_id,)).fetchone()
                is None
            ):
                return "confirmation plan is not recorded"
            db.execute(
                "UPDATE batches SET plan_id = ? WHERE digest = ?",
                (plan_id, batch_digest),
            )
        return None
