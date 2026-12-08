import os
import tempfile
import unittest
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from unittest import mock

import state


def plan(
    receipt: str = "r1", eval_key: str = "repo:evals/x/evals.json", **over
) -> dict:
    return {
        "eval_key": eval_key,
        "evals_path": "/repo/evals/x/evals.json",
        "criteria": "c",
        "target": "/repo/skills/x",
        "target_id": "t",
        "model": "p/m",
        "arms": [{"label": "with", "commit": None}],
        "reps": 1,
        "iterations": 1,
        "budget": Decimal(3),
        "goal": "g",
        "answer": "yes",
        "receipt": receipt,
        "flags": {},
        "batch": None,
        **over,
    }


class State(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = state.db_path()

    def db(self):
        return closing(state.connect(self.path))

    def test_reopens_a_database_whose_path_has_uri_characters(self) -> None:
        path = Path(self.tmp.name) / "a?b#c%20d/trials.db"
        state.connect(path).close()
        db = state.connect_existing(path)
        self.assertIsNotNone(db)
        with closing(db):
            self.assertEqual(db.execute("SELECT count(*) FROM plans").fetchone()[0], 0)
        self.assertFalse((Path(self.tmp.name) / "a").exists())

    def test_db_path_follows_xdg_state_home(self) -> None:
        self.assertEqual(self.path, Path(self.tmp.name) / "omp-trials/trials.db")
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": ""}):
            self.assertTrue(
                str(state.db_path()).endswith(".local/state/omp-trials/trials.db")
            )

    def test_same_receipt_records_once(self) -> None:
        with self.db() as db:
            first = state.record_plan(db, plan())
            self.assertEqual(state.record_plan(db, plan()), first)
            self.assertEqual(db.execute("SELECT count(*) FROM plans").fetchone()[0], 1)

    def invoke(self, plan_id: int) -> str:
        """An admitted invocation under the plan, as a paid run gets one."""
        with self.db() as db:
            return state.new_invocation(db, plan_id, "run", Path("o"))

    def test_newer_plan_supersedes_older(self) -> None:
        with self.db() as db:
            old = state.record_plan(db, plan("r1"))
        mine = self.invoke(old)
        with self.db() as db:
            new = state.record_plan(db, plan("r2"))
            self.assertTrue(state.load_plan(db, old).superseded)
            self.assertFalse(state.load_plan(db, new).superseded)
        ledger = state.Ledger(self.path, old)
        self.assertIsNone(ledger.reserve(Path("out"), Decimal(1), mine))
        self.assertEqual(ledger.refusal(mine), state.SUPERSEDED)

    def test_reserve_refuses_past_budget(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan())
        ledger, mine = state.Ledger(self.path, pid), self.invoke(pid)
        ticket = ledger.reserve(Path("o"), Decimal(2), mine)
        self.assertIsNotNone(ticket)
        self.assertIsNone(ledger.reserve(Path("o"), Decimal(2), mine))
        ledger.settle(ticket, Decimal("0.5"), mine)
        self.assertIsNotNone(ledger.reserve(Path("o"), Decimal(2), mine))
        self.assertEqual(ledger.total(), Decimal("2.5"))

    def test_cap_above_stored_budget_refused(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan())
        ledger = state.Ledger(self.path, pid)
        self.assertEqual(ledger.budget(), Decimal(3))
        self.assertIsNone(ledger.reserve(Path("o"), Decimal(4), self.invoke(pid)))

    def test_unsettled_counts_at_cap(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan())
        ledger = state.Ledger(self.path, pid)
        ledger.reserve(Path("o"), Decimal(3), self.invoke(pid))
        self.assertEqual(ledger.total(), Decimal(3))

    def test_two_connections_share_one_budget(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan(budget=Decimal(4)))
        a, b = state.Ledger(self.path, pid), state.Ledger(self.path, pid)
        tickets = [
            a.reserve(Path("run"), Decimal(3), self.invoke(pid)),
            b.reserve(Path("triggers"), Decimal(3), self.invoke(pid)),
        ]
        self.assertEqual(sum(t is not None for t in tickets), 1)

    def test_candidate_locks_once(self) -> None:
        with self.db() as db:
            batch = state.register_batch(db, Path("/repo/evals/x/heldout-1/evals.json"))
            self.assertTrue(state.batch_known(db, batch))
            self.assertFalse(state.batch_known(db, "deadbeef"))
            first = state.record_plan(db, plan("r1", target_id="a", batch=batch))
            self.assertIsNotNone(state.admit(db, first, batch, "run", Path("o"))[0])
            self.assertIsNotNone(state.admit(db, first, batch, "run", Path("o"))[0])
            other = state.record_plan(db, plan("r2", target_id="z", batch=batch))
            invocation, refused = state.admit(db, other, batch, "run", Path("o"))
            self.assertIsNone(invocation)
            self.assertIn("already decided candidate a", refused)

    def test_full_run_owner_passes_other_refused(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan())
            batch = state.register_batch(db, Path("/repo/evals/x/heldout-1/evals.json"))
        first, second = self.invoke(pid), self.invoke(pid)
        with self.db() as db:
            self.assertIsNone(state.dispatch(db, pid, batch, first))
            self.assertIsNone(state.dispatch(db, pid, batch, first))
            self.assertEqual(
                state.dispatch(db, pid, batch, second), state.FULL_RUN_TAKEN
            )

    def test_superseded_plan_dispatches_nothing(self) -> None:
        with self.db() as db:
            old = state.record_plan(db, plan("r1"))
        mine = self.invoke(old)
        ticket = state.Ledger(self.path, old).reserve(Path("o"), Decimal(1), mine)
        self.assertIsNotNone(ticket)
        with self.db() as db:
            state.record_plan(db, plan("r2"))  # approved again while the session set up
            self.assertEqual(state.dispatch(db, old, None, mine), state.SUPERSEDED)

    def test_decimal_budget_round_trips(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan(budget=Decimal("0.0000001")))
            self.assertEqual(state.load_plan(db, pid).budget, Decimal("0.0000001"))

    def test_invocations_are_distinct(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan())
        self.assertNotEqual(self.invoke(pid), self.invoke(pid))

    def test_status_shows_left_and_reserved(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan())
        ledger, mine = state.Ledger(self.path, pid), self.invoke(pid)
        ledger.settle(ledger.reserve(Path("o"), Decimal(1), mine), Decimal("0.5"), mine)
        ledger.reserve(Path("o"), Decimal(1), mine)
        with self.db() as db:
            self.assertEqual(
                state.plan_status(db, pid),
                {
                    "settled": Decimal("0.5"),
                    "reserved": Decimal(1),
                    "left": Decimal("1.5"),
                    "unsettled": 1,
                },
            )

    def summary(
        self, case: str, outcome: str, *, complete: bool = True, **over
    ) -> dict:
        return {
            "case_id": case, "arm": "with", "rep": 1, "outcome": outcome,
            "complete": complete, "cost": None, "seconds": None, "revision": None,
            "criteria": "c", "evals_sha": None, "model": "p/m", "out": "o", **over,
        }  # fmt: skip

    def test_history_never_pools_invocations(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan())
            first = state.new_invocation(db, pid, "run", Path("/c/iteration-1"))
            second = state.new_invocation(db, pid, "run", Path("/c/iteration-2"))
            state.replace_summaries(db, first, pid, [self.summary("a", "pass")])
            state.replace_summaries(
                db,
                second,
                pid,
                [
                    self.summary("a", "pass"),
                    self.summary("a", "fail", complete=False, rep=2),
                ],
            )
            columns = state.history(db, pid, all_plans=False)
        self.assertEqual([c["out"] for c in columns], ["iteration-1", "iteration-2"])
        self.assertEqual(
            columns[1]["cells"][("a", "with")],
            {"passed": 1, "complete": 1, "incomplete": 1},
        )

    def test_report_twice_replaces_rows_and_clear_removes_them(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan())
            inv = state.new_invocation(db, pid, "run", Path("o"))
            state.replace_summaries(db, inv, pid, [self.summary("a", "fail")])
            state.replace_summaries(db, inv, pid, [self.summary("a", "pass")])
            rows = db.execute("SELECT outcome FROM run_summaries").fetchall()
            self.assertEqual(rows, [("pass",)])
            state.clear_summaries(db, inv)
            self.assertEqual(
                db.execute("SELECT count(*) FROM run_summaries").fetchone()[0], 0
            )

    def test_all_plans_needs_same_criteria_and_model(self) -> None:
        with self.db() as db:
            old = state.record_plan(db, plan("r1"))
            other = state.record_plan(db, plan("r2", criteria="changed"))
            new = state.record_plan(db, plan("r3"))
            for pid in (old, other, new):
                inv = state.new_invocation(db, pid, "run", Path(f"/c/p{pid}"))
                state.replace_summaries(db, inv, pid, [self.summary("a", "pass")])
            outs = [c["out"] for c in state.history(db, new, all_plans=True)]
        self.assertEqual(outs, [f"p{old}", f"p{new}"])

    def test_one_batch_id_per_file_also_on_retry(self) -> None:
        path = Path("/repo/evals/x/heldout-1/evals.json")
        with self.db() as db:
            first = state.register_batch(db, path)
            self.assertEqual(state.register_batch(db, path), first, "a retried publish")
            self.assertEqual(
                db.execute("SELECT count(*) FROM batches").fetchone()[0], 1
            )

    def test_an_invocation_of_a_replaced_database_never_spends(self) -> None:
        with self.db() as db:
            pid = state.record_plan(db, plan())
            stale = "invocation-of-the-lost-database"
            ledger = state.Ledger(self.path, pid)
            self.assertIsNone(ledger.reserve(Path("o"), Decimal(1), stale))
            self.assertEqual(state.dispatch(db, pid, None, stale), state.FOREIGN)
            mine = state.new_invocation(db, pid, "run", Path("o"))
        ticket = ledger.reserve(Path("o"), Decimal(1), mine)
        ledger.settle(ticket, Decimal("0.25"), stale)  # another invocation's ticket
        self.assertEqual(
            ledger.total(), Decimal(1), "only its own invocation settles it"
        )

    def test_admission_binds_the_candidate_only_for_a_current_plan(self) -> None:
        with self.db() as db:
            batch = state.register_batch(db, Path("/repo/evals/x/heldout-1/evals.json"))
            old = state.record_plan(db, plan("r1", target_id="a", batch=batch))
            new = state.record_plan(db, plan("r2", target_id="b", batch=batch))
            invocation, refused = state.admit(db, old, batch, "run", Path("o"))
            self.assertIsNone(invocation)
            self.assertIn("superseded", refused)
            self.assertEqual(
                db.execute("SELECT target_id FROM batches").fetchone()[0], None
            )
            invocation, refused = state.admit(db, new, batch, "run", Path("o"))
            self.assertIsNotNone(invocation, refused)
            self.assertEqual(
                db.execute("SELECT target_id FROM batches").fetchone()[0], "b"
            )


if __name__ == "__main__":
    unittest.main()
