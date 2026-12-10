"""trials.db: approved plans, their spend, held-out batch claims and run summaries.

One SQLite file under ${XDG_STATE_HOME:-~/.local/state}/omp-trials/. Every check and the
write it allows run in one BEGIN IMMEDIATE transaction, so concurrent invocations share one
budget and one claim. Money is exact decimal text.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from common import now

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY, receipt TEXT NOT NULL UNIQUE, eval_key TEXT NOT NULL,
    evals_path TEXT NOT NULL, criteria TEXT NOT NULL, target TEXT NOT NULL,
    target_id TEXT NOT NULL, model TEXT NOT NULL, arms TEXT NOT NULL, reps INTEGER NOT NULL,
    iterations INTEGER NOT NULL, budget TEXT NOT NULL, goal TEXT NOT NULL,
    answer TEXT NOT NULL, flags TEXT NOT NULL, batch TEXT,
    superseded INTEGER NOT NULL DEFAULT 0, approved TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS plans_by_eval ON plans(eval_key, id);
CREATE TABLE IF NOT EXISTS invocations (
    id TEXT PRIMARY KEY, plan_id INTEGER NOT NULL REFERENCES plans,
    command TEXT NOT NULL, out TEXT NOT NULL, started TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY, plan_id INTEGER NOT NULL REFERENCES plans,
    invocation TEXT NOT NULL, out TEXT NOT NULL, cap TEXT NOT NULL, cost TEXT,
    started TEXT NOT NULL, settled TEXT);
CREATE INDEX IF NOT EXISTS sessions_by_plan ON sessions(plan_id);
CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY, evals_path TEXT NOT NULL UNIQUE, target_id TEXT, full_run TEXT,
    registered TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS run_summaries (
    invocation TEXT NOT NULL, case_id TEXT NOT NULL, arm TEXT NOT NULL, rep INTEGER NOT NULL,
    outcome TEXT NOT NULL, complete INTEGER NOT NULL, cost TEXT, seconds REAL, revision TEXT,
    criteria TEXT, evals_sha TEXT, plan_id INTEGER, model TEXT, out TEXT, at TEXT NOT NULL,
    PRIMARY KEY (invocation, case_id, arm, rep));
PRAGMA user_version = 1;
"""


def db_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    return Path(base) / "omp-trials/trials.db"


def connect(path: Path | None = None) -> sqlite3.Connection:
    """The database, created with its schema; autocommit, so each write below opens its
    own BEGIN IMMEDIATE."""
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=60, isolation_level=None)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


def connect_existing(path: Path | None = None) -> sqlite3.Connection | None:
    """The database, or None when it does not exist: reports, rechecks, ledger and history
    never create the database that holds approvals."""
    path = path or db_path()
    if not path.is_file():
        return None
    return sqlite3.connect(
        path.resolve().as_uri() + "?mode=rw", uri=True, timeout=60, isolation_level=None
    )


@dataclass(frozen=True)
class PlanRow:
    id: int
    eval_key: str
    evals_path: str
    criteria: str
    target: str
    target_id: str
    model: str
    arms: list[dict]
    reps: int
    iterations: int
    budget: Decimal
    goal: str
    answer: str
    receipt: str
    flags: dict
    batch: str | None
    superseded: bool
    approved: str


SELECT_PLANS = (
    "SELECT id, eval_key, evals_path, criteria, target, target_id, model, arms, reps,"
    " iterations, budget, goal, answer, receipt, flags, batch, superseded, approved"
    " FROM plans WHERE id = coalesce(?, id) AND evals_path = coalesce(?, evals_path)"
    " ORDER BY id"
)


def record_plan(db: sqlite3.Connection, plan: dict) -> int:
    """Record an approved plan once per receipt, superseding every older plan for its eval
    file; recording the same receipt again returns the plan it recorded."""
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute(
            "SELECT id FROM plans WHERE receipt = ?", (plan["receipt"],)
        ).fetchone()
        if row is not None:
            db.execute("ROLLBACK")
            return row[0]
        db.execute(
            "UPDATE plans SET superseded = 1 WHERE eval_key = ?", (plan["eval_key"],)
        )
        plan_id = db.execute(
            "INSERT INTO plans (receipt, eval_key, evals_path, criteria, target, target_id,"
            " model, arms, reps, iterations, budget, goal, answer, flags, batch, approved)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan["receipt"],
                plan["eval_key"],
                plan["evals_path"],
                plan["criteria"],
                plan["target"],
                plan["target_id"],
                plan["model"],
                json.dumps(plan["arms"]),
                plan["reps"],
                plan["iterations"],
                str(plan["budget"]),
                plan["goal"],
                plan["answer"],
                json.dumps(plan["flags"], sort_keys=True),
                plan["batch"],
                now(),
            ),
        ).lastrowid
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")
    return plan_id


def plan_row(row: tuple) -> PlanRow:
    (pid, key, path, crit, target, tid, model, arms, reps, its, budget, goal, answer,
     receipt, flags, batch, superseded, approved) = row  # fmt: skip
    return PlanRow(
        pid, key, path, crit, target, tid, model, json.loads(arms), reps, its,
        Decimal(budget), goal, answer, receipt, json.loads(flags), batch,
        bool(superseded), approved,
    )  # fmt: skip


def load_plan(db: sqlite3.Connection, plan_id: int) -> PlanRow | None:
    row = db.execute(SELECT_PLANS, (plan_id, None)).fetchone()
    return None if row is None else plan_row(row)


def plans(
    db: sqlite3.Connection, evals_path: str | None = None, plan_id: int | None = None
) -> list[PlanRow]:
    return [
        plan_row(r) for r in db.execute(SELECT_PLANS, (plan_id, evals_path)).fetchall()
    ]


def new_invocation(
    db: sqlite3.Connection, plan_id: int, command: str, out: Path
) -> str:
    invocation = secrets.token_hex(8)
    db.execute(
        "INSERT INTO invocations (id, plan_id, command, out, started) VALUES (?, ?, ?, ?, ?)",
        (invocation, plan_id, command, str(out), now()),
    )
    return invocation


def counted(db: sqlite3.Connection, plan_id: int) -> Decimal:
    """Every settled cost of the plan, plus the cap of every session not settled."""
    rows = db.execute(
        "SELECT coalesce(cost, cap) FROM sessions WHERE plan_id = ?", (plan_id,)
    ).fetchall()
    return sum((Decimal(cost) for (cost,) in rows), Decimal(0))


class Ledger:
    """One plan's spend, shared by every invocation under it: each session's cap is recorded
    before the session starts and replaced by its cost when it ends. A session that never
    ended (its invocation died) keeps counting at its cap."""

    def __init__(self, path: Path, plan_id: int) -> None:
        self.path = path
        self.plan_id = plan_id
        connect(path).close()

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=60, isolation_level=None)

    def total(self) -> Decimal:
        with closing(self.connect()) as db:
            return counted(db, self.plan_id)

    def budget(self) -> Decimal:
        with closing(self.connect()) as db:
            return Decimal(
                db.execute(
                    "SELECT budget FROM plans WHERE id = ?", (self.plan_id,)
                ).fetchone()[0]
            )

    def reserve(self, out: Path, cap: Decimal, invocation: str) -> int | None:
        """Record a session's cap when `invocation` belongs to the plan, the plan is current
        and its approved budget left covers the cap; its ticket, else None."""
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT p.superseded, p.budget FROM plans p JOIN invocations i"
                " ON i.plan_id = p.id WHERE p.id = ? AND i.id = ?",
                (self.plan_id, invocation),
            ).fetchone()
            if (
                row is None
                or row[0]
                or Decimal(row[1]) - counted(db, self.plan_id) < cap
            ):
                db.execute("ROLLBACK")
                return None
            ticket = db.execute(
                "INSERT INTO sessions (plan_id, invocation, out, cap, started)"
                " VALUES (?, ?, ?, ?, ?)",
                (self.plan_id, invocation, str(out), str(cap), now()),
            ).lastrowid
            db.execute("COMMIT")
            return ticket

    def settle(self, ticket: int, cost: Decimal, invocation: str) -> None:
        """Replace the cap of `invocation`'s own ticket by its cost."""
        with closing(self.connect()) as db:
            db.execute(
                "UPDATE sessions SET cost = ?, settled = ?"
                " WHERE id = ? AND invocation = ? AND plan_id = ?",
                (str(cost), now(), ticket, invocation, self.plan_id),
            )  # a string reads back exactly

    def refusal(self, invocation: str) -> str | None:
        """Why no session of `invocation` may reserve under the plan whatever its budget:
        the invocation is not the plan's, or the plan was superseded."""
        with closing(self.connect()) as db:
            return plan_refusal(db, self.plan_id, invocation)


FULL_RUN_TAKEN = (
    "this held-out batch already had its full run; with the user's approval, "
    "rerun missing cases with --eval into a fresh --out"
)


def full_run_owner(db: sqlite3.Connection, batch: str) -> str | None:
    return db.execute("SELECT full_run FROM batches WHERE id = ?", (batch,)).fetchone()[
        0
    ]


def register_batch(db: sqlite3.Connection, evals_path: Path) -> str:
    """The file's batch id: a new one, or the one an earlier registration of the file gave
    it (its id never reached the file, or two registrations raced)."""
    db.execute(
        "INSERT OR IGNORE INTO batches (id, evals_path, registered) VALUES (?, ?, ?)",
        (secrets.token_hex(8), str(evals_path), now()),
    )
    return db.execute(
        "SELECT id FROM batches WHERE evals_path = ?", (str(evals_path),)
    ).fetchone()[0]


def batch_known(db: sqlite3.Connection, batch: str) -> bool:
    return (
        db.execute("SELECT 1 FROM batches WHERE id = ?", (batch,)).fetchone()
        is not None
    )


def admit(
    db: sqlite3.Connection, plan_id: int, batch: str | None, command: str, out: Path
) -> tuple[str | None, str | None]:
    """(the new invocation's id, None), or (None, why not): in one transaction the plan must
    be current and, for a held-out batch, the batch bound to the plan's approved candidate
    (bound here on its first paid admission)."""
    db.execute("BEGIN IMMEDIATE")
    try:
        superseded, target_id = db.execute(
            "SELECT superseded, target_id FROM plans WHERE id = ?", (plan_id,)
        ).fetchone()
        if superseded:
            db.execute("ROLLBACK")
            return None, SUPERSEDED
        if batch is not None:
            bound = db.execute(
                "SELECT target_id FROM batches WHERE id = ?", (batch,)
            ).fetchone()[0]
            if bound not in (None, target_id):
                db.execute("ROLLBACK")
                return None, (
                    f"this batch already decided candidate {bound}; write a fresh batch"
                )
            db.execute(
                "UPDATE batches SET target_id = ? WHERE id = ?", (target_id, batch)
            )
        invocation = new_invocation(db, plan_id, command, out)
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")
    return invocation, None


SUPERSEDED = "a newer approval superseded this plan: run under the newest plan's --plan"
FOREIGN = (
    "this invocation is not under its plan in trials.db: the database was replaced"
)


def plan_refusal(db: sqlite3.Connection, plan_id: int, invocation: str) -> str | None:
    """FOREIGN when `invocation` is not under the plan, SUPERSEDED when the plan was."""
    row = db.execute(
        "SELECT p.superseded FROM plans p JOIN invocations i ON i.plan_id = p.id"
        " WHERE p.id = ? AND i.id = ?",
        (plan_id, invocation),
    ).fetchone()
    if row is None:
        return FOREIGN
    return SUPERSEDED if row[0] else None


def dispatch(
    db: sqlite3.Connection, plan_id: int, batch: str | None, invocation: str
) -> str | None:
    """Why a session reserved under the plan may not start now, or None: the invocation is
    not the plan's, the plan was superseded, or another invocation holds the batch's full
    run. Claims the full run for `invocation` in the same transaction."""
    db.execute("BEGIN IMMEDIATE")
    try:
        refused = plan_refusal(db, plan_id, invocation)
        if refused is None and batch is not None:
            owner = full_run_owner(db, batch)
            if owner is None:
                db.execute(
                    "UPDATE batches SET full_run = ? WHERE id = ?", (invocation, batch)
                )
            elif owner != invocation:
                refused = FULL_RUN_TAKEN
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")
    return refused


def plan_status(db: sqlite3.Connection, plan_id: int) -> dict:
    """A plan's settled spend, the caps its unsettled sessions hold and its budget left."""
    rows = db.execute(
        "SELECT cap, cost FROM sessions WHERE plan_id = ?", (plan_id,)
    ).fetchall()
    settled = sum((Decimal(c) for _, c in rows if c is not None), Decimal(0))
    reserved = sum((Decimal(cap) for cap, c in rows if c is None), Decimal(0))
    budget = Decimal(
        db.execute("SELECT budget FROM plans WHERE id = ?", (plan_id,)).fetchone()[0]
    )
    return {
        "settled": settled,
        "reserved": reserved,
        "left": budget - settled - reserved,
        "unsettled": sum(c is None for _, c in rows),
    }


SUMMARY_FIELDS = (
    "case_id", "arm", "rep", "outcome", "complete", "cost", "seconds", "revision",
    "criteria", "evals_sha", "model", "out",
)  # fmt: skip


def replace_summaries(
    db: sqlite3.Connection, invocation: str, plan_id: int, rows: list[dict]
) -> None:
    """An invocation's summary rows as its latest report scored them."""
    db.execute("BEGIN IMMEDIATE")
    try:
        clear_summaries(db, invocation)
        db.executemany(
            "INSERT INTO run_summaries (invocation, plan_id, at, case_id, arm, rep, outcome,"
            " complete, cost, seconds, revision, criteria, evals_sha, model, out)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    invocation,
                    plan_id,
                    now(),
                    *(
                        str(r[k]) if k == "cost" and r[k] is not None else r[k]
                        for k in SUMMARY_FIELDS
                    ),
                )
                for r in rows
            ],
        )
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


def clear_summaries(db: sqlite3.Connection, invocation: str) -> None:
    db.execute("DELETE FROM run_summaries WHERE invocation = ?", (invocation,))


def history(db: sqlite3.Connection, plan_id: int, *, all_plans: bool) -> list[dict]:
    """One column per invocation with summary rows, in launch order, never pooled: per
    (case, arm), passes among complete runs and the incomplete count. With `all_plans`,
    also earlier plans for the same eval file with the same criteria and model."""
    rows = db.execute(
        "SELECT i.id, i.out, s.case_id, s.arm, s.outcome, s.complete"
        " FROM invocations i JOIN run_summaries s ON s.invocation = i.id"
        " JOIN plans p ON p.id = i.plan_id JOIN plans me ON me.id = ?"
        " WHERE p.id = me.id OR (? AND p.eval_key = me.eval_key"
        " AND p.criteria = me.criteria AND p.model = me.model AND p.id < me.id)"
        " ORDER BY i.rowid",
        (plan_id, all_plans),
    ).fetchall()
    columns: dict[str, dict] = {}
    for inv, out, case, arm, outcome, complete in rows:
        column = columns.get(inv)
        if column is None:
            column = {"out": Path(out).name, "cells": {}}
            columns[inv] = column
        cells = column["cells"]
        key = (case, arm)
        cell = cells.get(key)
        if cell is None:
            cell = {"passed": 0, "complete": 0, "incomplete": 0}
            cells[key] = cell
        if complete:
            cell["complete"] += 1
            cell["passed"] += outcome == "pass"
        else:
            cell["incomplete"] += 1
    return list(columns.values())
