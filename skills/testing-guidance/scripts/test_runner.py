import argparse
import os
import tempfile
import threading
import types
import unittest
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import sandbox
import state
import trial_sessions
import workspace
from common import dollars
from runner import Runner, run_checks
from test_support import assistant, jsonl, write


def approved_plan(db_file: Path, budget: float, eval_key: str = "evals.json") -> int:
    """A plan with `budget`; one per (eval_key, budget), so runners share its ledger."""
    with closing(state.connect(db_file)) as db:
        return state.record_plan(
            db,
            {
                "receipt": f"{eval_key}:{budget}",
                "eval_key": f"{eval_key}:{budget}",
                "evals_path": eval_key,
                "criteria": "c",
                "target": "t",
                "target_id": "t",
                "model": "p/test",
                "arms": [{"label": "with", "commit": None}],
                "reps": 1,
                "iterations": 1,
                "budget": dollars(budget),
                "goal": "g",
                "answer": "yes",
                "flags": {},
                "batch": None,
            },
        )


def paid_runner(
    args: argparse.Namespace, out: Path, db_file: Path, budget: float
) -> Runner:
    """A runner admitted under the plan with `budget`, as trial.py admits one."""
    plan_id = approved_plan(db_file, budget)
    with closing(state.connect(db_file)) as db:
        invocation = state.new_invocation(db, plan_id, "run", out)
    return Runner(args, out, state.Ledger(db_file, plan_id), invocation)


class Budget(unittest.TestCase):
    def runner(
        self,
        d: str,
        out: str,
        budget: float,
        max_cost: float = 3.0,
        jobs: int = 8,
    ) -> Runner:
        """A paid invocation under the plan with `budget`: every runner in `d` with that
        budget shares its ledger."""
        target = write(Path(d) / "skills/pdf/SKILL.md", "---\nname: pdf\n---\n").parent
        return paid_runner(
            argparse.Namespace(target=target, max_cost=max_cost, jobs=jobs),
            Path(d) / "ws/pdf" / out,
            Path(d) / "state/trials.db",
            budget,
        )

    def admit_in_background(
        self, runner: Runner, cap: Decimal
    ) -> tuple[threading.Thread, list]:
        tickets: list[int | None] = []
        waiting = threading.Thread(target=lambda: tickets.append(runner.admit(cap)))
        waiting.start()
        waiting.join(0.2)
        self.assertTrue(waiting.is_alive(), "the run waits")
        return waiting, tickets

    def test_budget_covers_every_iteration_of_a_target(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            first = self.runner(d, "iteration-1", 1.0)
            cap = first.admit(Decimal("0.5"))
            first.charge(0.75, cap)
            second = self.runner(d, "iteration-2", 1.0)
            self.assertIsNone(second.admit(Decimal("0.5")))
            self.assertIn("leaves $0.25, less than one run's cap $0.50", second.stopped)
            self.assertIsNotNone(
                self.runner(d, "iteration-3", 2.0).admit(Decimal("0.5"))
            )

    def test_a_run_reserves_its_full_cap_or_waits(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 5.0)
            two = Decimal(2)
            first, second = runner.admit(two), runner.admit(two)
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            waiting, tickets = self.admit_in_background(runner, two)
            runner.charge(0.4, first)
            waiting.join(5)
            self.assertEqual((len(tickets), runner.stopped), (1, ""))
            self.assertIsNotNone(tickets[0])

    def test_no_run_starts_on_less_than_its_cap(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 1.0)
            self.assertIsNone(runner.admit(Decimal(3)))
            self.assertIn("less than one run's cap $3.00", runner.stopped)

    def test_a_waiting_run_stops_when_the_spend_leaves_less_than_its_cap(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 2.5)
            one = Decimal(1)
            first, second = runner.admit(one), runner.admit(one)
            waiting, tickets = self.admit_in_background(runner, one)
            runner.charge(1.0, first)
            runner.charge(1.0, second)
            waiting.join(5)
            self.assertFalse(waiting.is_alive())
            self.assertEqual(tickets, [None])
            self.assertIn("leaves $0.50, less than one run's cap $1.00", runner.stopped)

    def test_a_stop_found_while_charging_comes_before_the_release(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 3.0, jobs=1)
            runner.guarded = [write(Path(d) / "guarded/file", "before").parent]
            runner.before = workspace.guard_snapshot(runner.guarded)
            first = runner.admit(Decimal(1))
            waiting, tickets = self.admit_in_background(runner, Decimal(1))
            write(Path(d) / "guarded/file", "changed during the run")
            runner.charge(0.1, first)
            waiting.join(5)
            self.assertEqual(tickets, [None], "no run starts after the stop")
            self.assertIn("files outside the trial changed", runner.stopped)

    def test_budget_arithmetic_is_exact(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 0.15)
            runner.charge(0.10, runner.admit(Decimal("0.05")))
            last = runner.admit(Decimal("0.05"))
            self.assertIsNotNone(last)
            runner.charge(Decimal("0.05"), last)
            self.assertIsNone(runner.admit(Decimal("0.05")))

    def test_the_journal_keeps_session_costs_exact(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            session = Path(d) / "session"
            costs = (0.009000000000000001, 0.05)
            jsonl(session / "main.jsonl", [assistant([], cost=c) for c in costs])
            cost = trial_sessions.session_metrics(session, "go")["cost"]
            budget = Decimal("0.109000000000000001")  # this run plus exactly $0.05
            first = self.runner(d, "iteration-1", budget)
            first.charge(cost, first.admit(cost))
            # A new invocation reads the spend back from the journal.
            second = self.runner(d, "iteration-2", budget)
            self.assertIsNotNone(second.admit(Decimal("0.05")))

    def test_concurrent_admits_never_reserve_past_the_budget(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 3.0)
            tickets: list[int | None] = []

            def run() -> None:
                ticket = runner.admit(Decimal(1))
                tickets.append(ticket)
                if ticket is not None:
                    runner.charge(1.0, ticket)  # spends its whole cap

            threads = [threading.Thread(target=run) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertFalse(any(t.is_alive() for t in threads), "no run deadlocks")
            self.assertEqual(tickets.count(None), 5)

    def test_admit_waits_at_the_worker_limit(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 10.0, jobs=1)
            first = runner.admit(Decimal(1))
            waiting, tickets = self.admit_in_background(runner, Decimal(1))
            runner.charge(0.1, first)
            waiting.join(5)
            self.assertEqual(len(tickets), 1)
            self.assertIsNotNone(tickets[0])

    def test_the_worker_limit_halves_on_a_throttle_and_grows_back(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 100.0, jobs=6)
            broker = types.SimpleNamespace(throttled=0, lock=threading.Condition())
            runner.isolation = types.SimpleNamespace(broker=broker)
            self.assertEqual(runner.limit, 4)
            limits = []
            for throttled in (0, 0, 0, 1, 1, 5, 5):
                ticket = runner.admit(Decimal(1))
                broker.throttled = throttled
                runner.charge(0.01, ticket)
                limits.append(runner.limit)
            # +1 per clean run up to --jobs, half on each new throttle, never below 1
            self.assertEqual(limits, [5, 6, 6, 3, 4, 2, 3])

    def test_a_session_in_flight_counts_at_its_cap_for_every_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            first = self.runner(d, "iteration-1", 3.0)
            ticket = first.admit(Decimal(2))
            second = self.runner(d, "iteration-2", 3.0)
            self.assertIsNone(second.admit(Decimal(2)))
            self.assertIn("leaves $1.00, less than one run's cap $2.00", second.stopped)
            first.charge(Decimal("0.5"), ticket)
            self.assertIsNotNone(self.runner(d, "iteration-3", 3.0).admit(Decimal(2)))

    def test_a_session_whose_invocation_died_keeps_counting_at_its_cap(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.runner(d, "iteration-1", 3.0).admit(Decimal(2))  # never settles
            later = self.runner(d, "iteration-2", 3.0)
            self.assertEqual(later.spent_before, Decimal(2))
            self.assertIsNone(later.admit(Decimal(2)))

    def test_a_held_out_batch_gets_one_full_run_whatever_its_approval(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            first = self.runner(d, "heldout-1-run", 3.0)
            with closing(state.connect(first.ledger.path)) as db:
                batch = state.register_batch(db, Path(d) / "heldout-1/evals.json")
            first.full_run = batch
            self.assertTrue(first.session_may_start())
            self.assertTrue(first.session_may_start(), "its own later workers start")
            again = self.runner(d, "heldout-1-again", 5.0)  # re-approved: a new plan
            again.full_run = batch
            self.assertFalse(again.session_may_start())
            self.assertIn("already had its full run", again.stopped)

    def test_a_session_reserved_under_a_superseded_plan_never_starts(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 3.0)
            ticket = runner.admit(Decimal(1))
            with closing(state.connect(runner.ledger.path)) as db:
                old = state.load_plan(db, runner.ledger.plan_id)
                state.record_plan(
                    db, {**old.__dict__, "receipt": "again", "budget": old.budget}
                )
            self.assertFalse(runner.session_may_start())
            self.assertIn("superseded", runner.stopped)
            runner.charge(Decimal(0), ticket)
            self.assertEqual(runner.ledger.total(), Decimal(0))

    def test_a_run_is_refused_when_its_largest_cap_cannot_fit(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 0.75)
            self.assertFalse(runner.affords(Decimal(1)))
            self.assertIn("leaves $0.75, less than one run's cap $1.00", runner.stopped)
            self.assertTrue(self.runner(d, "iteration-2", 0.75).affords(Decimal("0.5")))

    def test_two_invocations_never_share_an_out(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            first, second = (self.runner(d, "iteration-1", 3.0) for _ in range(2))
            first.out.mkdir(parents=True)  # empty, as a script may create it
            first.claim()
            with self.assertRaises(SystemExit) as refused:
                second.claim()  # before the first wrote any output of its own
            self.assertIn("holds earlier output", str(refused.exception))


class Checks(unittest.TestCase):
    def test_exit_125_and_a_timeout_give_no_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            case = {
                "checks": [
                    {"name": "pass", "run": "exit 0"},
                    {"name": "fail", "run": "exit 1"},
                    {"name": "undecided", "run": "exit 125"},
                    {"name": "slow", "run": "exec sleep 5", "timeout": 0.2},
                ]
            }
            box = workspace.Box(sandbox.View(dict(os.environ), Path(d)))
            checks = run_checks(box, case, Path(d), "HEAD")
        self.assertEqual(
            [(c["passed"], c["exit_code"]) for c in checks],
            [(True, 0), (False, 1), (None, 125), (None, None)],
        )


if __name__ == "__main__":
    unittest.main()
