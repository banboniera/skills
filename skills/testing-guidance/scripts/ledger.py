"""Durable approvals, reservations, and one-use confirmation batches."""

import json
import os
import secrets
import sqlite3
from contextlib import closing, contextmanager
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, Context, Decimal, localcontext
from itertools import chain
from pathlib import Path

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
CREATE TABLE IF NOT EXISTS freezes (
    id TEXT PRIMARY KEY,
    target TEXT NOT NULL,
    digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS batches (
    digest TEXT PRIMARY KEY,
    freeze_id TEXT NOT NULL REFERENCES freezes(id),
    plan_id TEXT REFERENCES plans(id)
);
"""


def _money(amount: Decimal) -> str:
    if not amount.is_finite() or amount < 0:
        msg = "money must be finite and nonnegative"
        raise ValueError(msg)
    return str(amount)


def session_ceiling(cap: Decimal, count: int) -> Decimal:
    with localcontext(Context(prec=MAX_PREC, Emin=MIN_EMIN, Emax=MAX_EMAX)):
        return cap * count


def _encode(value):
    if isinstance(value, Decimal):
        return _money(value)
    msg = f"cannot serialize {type(value).__name__} in a plan"
    raise TypeError(msg)


def _plan(row) -> dict:
    plan_id, fields, answer, budget = row
    return {**json.loads(fields), "id": plan_id, "answer": answer, "budget": budget}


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
                    json.dumps(fields, default=_encode, allow_nan=False),
                    answer,
                    _money(budget),
                ),
            )
        return plan_id

    def plan(self, plan_id: str) -> dict:
        with self._connect() as db:
            row = db.execute(
                "SELECT id, fields, answer, budget FROM plans WHERE id = ?", (plan_id,)
            ).fetchone()
        if row is None:
            raise KeyError(plan_id)
        return _plan(row)

    def reserve(self, plan_id: str, key: str, amount: Decimal) -> int | None:
        tickets = self.reserve_sessions(plan_id, [key], amount)
        return tickets[0] if tickets is not None else None

    def reserve_sessions(
        self, plan_id: str, keys: list[str], cap: Decimal
    ) -> list[int] | None:
        """Reserve every session or none, including across concurrent invocations."""
        stored = _money(cap)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if session_ceiling(cap, len(keys)) > _status(db, plan_id)["left"]:
                return None
            return [
                db.execute(
                    "INSERT INTO sessions (plan_id, key, amount) VALUES (?, ?, ?)",
                    (plan_id, key, stored),
                ).lastrowid
                for key in keys
            ]

    def settle(self, session: int, cost: Decimal) -> None:
        with self._connect() as db:
            if not db.execute(
                "UPDATE sessions SET cost = ? WHERE id = ? AND cost IS NULL",
                (_money(cost), session),
            ).rowcount:
                msg = f"no open reservation for session {session}"
                raise KeyError(msg)

    def status(self, plan_id: str) -> dict:
        with self._connect() as db:
            return _status(db, plan_id)

    def freeze(self, target: str, digest: str) -> str:
        freeze_id = secrets.token_hex(6)
        with self._connect() as db:
            db.execute(
                "INSERT INTO freezes (id, target, digest) VALUES (?, ?, ?)",
                (freeze_id, target, digest),
            )
        return freeze_id

    def register(self, batch_digest: str, freeze_id: str) -> None:
        with self._connect() as db:
            if (
                db.execute(
                    "SELECT id FROM freezes WHERE id = ?", (freeze_id,)
                ).fetchone()
                is None
            ):
                msg = f"unknown freeze {freeze_id}"
                raise ValueError(msg)
            if not db.execute(
                "INSERT INTO batches (digest, freeze_id) VALUES (?, ?) ON CONFLICT(digest) DO NOTHING",
                (batch_digest, freeze_id),
            ).rowcount:
                msg = f"confirmation batch {batch_digest} is already registered"
                raise ValueError(msg)

    def claim(
        self, batch_digest: str, plan_id: str, candidate_digest: str
    ) -> str | None:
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
            if row[1] != candidate_digest:
                return "confirmation candidate does not match the freeze"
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

    def plans(self) -> list[dict]:
        with self._connect() as db:
            return [
                _plan(row)
                for row in db.execute(
                    "SELECT id, fields, answer, budget FROM plans ORDER BY rowid"
                )
            ]
