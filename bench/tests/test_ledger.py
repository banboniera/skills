import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal, localcontext
from pathlib import Path
from threading import Barrier

from ledger import Ledger


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.path = (
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "state/ledger.db"
        )
        self.ledger = Ledger(self.path)
        self.plan_id = self.ledger.record_plan(
            {"model": "vendor/model"}, "approve this plan", Decimal("1.00")
        )

    def test_recover_only_unstarted(self):
        plan = self.plan_id
        a, b, c = self.ledger.reserve_sessions(plan, ["a", "b", "c"], Decimal(".2"))
        self.assertTrue(self.ledger.start(a))
        self.ledger.settle(a, Decimal(".1"))
        self.assertTrue(self.ledger.start(b))
        self.assertEqual(Ledger(self.path).recover(plan), 1)
        self.assertFalse(self.ledger.start(c))
        self.assertEqual(self.ledger.recover(plan), 0)
        self.assertEqual(self.ledger.status(plan)["reserved"], Decimal(".2"))
        self.assertEqual(self.ledger.status(plan)["settled"], Decimal(".1"))

    def test_recovery_and_launch_are_mutually_exclusive(self):
        plan = self.plan_id
        (ticket,) = self.ledger.reserve_sessions(plan, ["one"], Decimal(1))
        ready = Barrier(2, timeout=5)

        def compete(operation, key):
            ready.wait()
            return operation(key)

        with ThreadPoolExecutor(max_workers=2) as pool:
            launch = pool.submit(compete, self.ledger.start, ticket)
            cancel = pool.submit(compete, self.ledger.recover, plan)
        self.assertEqual(int(launch.result()) + cancel.result(), 1)
        self.assertEqual(self.ledger.status(plan)["reserved"], int(launch.result()))

    def test_unfunded_batch_reserves_nothing(self):
        self.assertIsNone(
            self.ledger.reserve_sessions(self.plan_id, ["a", "b"], Decimal("0.51"))
        )
        first, second = self.ledger.reserve_sessions(
            self.plan_id, ["a", "b"], Decimal("0.50")
        )
        self.assertNotEqual(first, second)
        self.assertEqual(self.ledger.status(self.plan_id)["left"], Decimal(0))

    def test_concurrent_reserves_never_overspend(self):
        contenders = 10
        barrier = Barrier(contenders, timeout=5)

        def attempt(n):
            other = Ledger(self.path)
            barrier.wait()
            return other.reserve_sessions(
                self.plan_id, [f"attempt-{n}"], Decimal("0.30")
            )

        with ThreadPoolExecutor(max_workers=contenders) as pool:
            reservations = [
                ticket
                for batch in pool.map(attempt, range(contenders))
                for ticket in batch or ()
            ]
        self.assertEqual(len(set(reservations)), 3)
        self.assertEqual(len(reservations), 3)
        self.assertEqual(self.ledger.status(self.plan_id)["left"], Decimal("0.10"))

    def test_settle_releases_reservation(self):
        (session,) = self.ledger.reserve_sessions(
            self.plan_id, ["attempt"], Decimal("0.80")
        )
        self.ledger.settle(session, Decimal("0.15"))
        self.assertEqual(
            self.ledger.status(self.plan_id),
            {
                "budget": Decimal("1.00"),
                "settled": Decimal("0.15"),
                "reserved": Decimal(0),
                "left": Decimal("0.85"),
            },
        )
        self.assertIsNotNone(
            self.ledger.reserve_sessions(self.plan_id, ["attempt"], Decimal("0.85"))
        )

    def legacy_freeze(self, candidate="candidate"):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "INSERT INTO freezes (id, target, digest) VALUES (?, ?, ?)",
                (candidate, "skills/widget", candidate),
            )
            db.commit()
        return candidate

    def test_legacy_freeze_still_accepts_independent_batches(self):
        freeze_id = self.legacy_freeze()
        for digest in ("first", "second"):
            self.ledger.register(digest, freeze_id, None, digest)
            self.assertIsNone(self.ledger.claim(digest, self.plan_id, "candidate"))

    def test_legacy_inspection_allows_multiple_independent_panels_only(self):
        old = self.legacy_freeze()
        other = self.legacy_freeze("other")
        for digest in ("first", "second"):
            self.ledger.inspect(digest, old, digest)
        for digest in ("second", "first"):
            with self.assertRaisesRegex(ValueError, "already"):
                self.ledger.register(digest, other, None, digest)
            self.ledger.register(digest, old, None, digest)
            self.assertIsNone(self.ledger.claim(digest, self.plan_id, "candidate"))

    def test_inspection_and_registration_cannot_race_for_the_same_panel(self):
        design = {"families": {"target": 10}}
        first = self.ledger.freeze("one", {"design": design})
        second = self.ledger.freeze("two", {"design": design})
        ready = Barrier(2, timeout=5)

        def compete(operation, *args):
            ready.wait()
            try:
                operation(*args)
            except ValueError as exc:
                self.assertIn("already", str(exc))
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            inspect = pool.submit(compete, self.ledger.inspect, "a", first, "panel")
            register = pool.submit(
                compete, self.ledger.register, "b", second, design, "panel"
            )
        self.assertNotEqual(inspect.result(), register.result())
        if inspect.result():
            self.ledger.register("a", first, design, "panel")
        else:
            self.assertEqual(self.ledger.registration("b", inspect=False).id, second)

    def test_legacy_registration_burns_the_same_panel_for_new_freezes(self):
        self.ledger.register("old-tree", self.legacy_freeze(), None, "panel")
        self.assertIsNone(self.ledger.claim("old-tree", self.plan_id, "candidate"))
        design = {"families": {"target": 10}}
        fresh = self.ledger.freeze("skills/widget", {"design": design})
        with self.assertRaisesRegex(ValueError, "already"):
            self.ledger.register("new-tree", fresh, design, "panel")
        self.ledger.register("new-tree", fresh, design, "independent")

    def test_new_freeze_binds_design_and_only_one_batch_across_processes(self):
        design = {"families": {"target": 10}}
        experiment = {"design": design, "profiles": {"candidate": "candidate"}}
        freeze_id = self.ledger.freeze("skills/widget", experiment)
        with self.assertRaisesRegex(ValueError, "design"):
            self.ledger.register("wrong", freeze_id, {"families": {"target": 9}}, "a")
        barrier = Barrier(2, timeout=5)

        def compete(digest):
            other = Ledger(self.path)
            barrier.wait()
            try:
                other.register(digest, freeze_id, design, "a")
            except ValueError as exc:
                self.assertIn("already", str(exc))
                return None
            return digest

        with ThreadPoolExecutor(max_workers=2) as pool:
            (batch,) = filter(None, pool.map(compete, ["first", "second"]))
        self.assertRegex(self.ledger.claim(batch, self.plan_id, "candidate"), "freeze")
        with self.assertRaisesRegex(ValueError, "already"):
            self.ledger.register("third", freeze_id, design, "b")
        second = self.ledger.freeze("skills/widget", experiment)
        with self.assertRaisesRegex(ValueError, "already"):
            self.ledger.register("reformatted", second, design, "a")

    def test_batch_claimed_once(self):
        freeze_id = self.legacy_freeze()
        self.ledger.register("batch", freeze_id, None, "panel")
        self.assertIsNone(self.ledger.claim("batch", self.plan_id, "candidate"))
        self.assertRegex(
            self.ledger.claim("batch", self.plan_id, "candidate"), r"already"
        )
        plan_id = self.ledger.record_plan({}, "yes", Decimal(1))
        self.assertRegex(self.ledger.claim("batch", plan_id, "candidate"), r"already")

    def test_batch_refuses_other_candidate(self):
        freeze_id = self.legacy_freeze()
        self.ledger.register("batch", freeze_id, None, "panel")
        self.assertRegex(
            self.ledger.claim("batch", self.plan_id, "other"), r"candidate"
        )
        self.assertIsNone(self.ledger.claim("batch", self.plan_id, "candidate"))

    def test_batch_registration_cannot_be_rebound(self):
        freeze_id = self.legacy_freeze()
        other_freeze_id = self.legacy_freeze("other")
        self.ledger.register("batch", freeze_id, None, "panel")
        with self.assertRaises(ValueError):
            self.ledger.register("batch", other_freeze_id, None, "other")
        self.assertIsNone(self.ledger.claim("batch", self.plan_id, "candidate"))

    def test_approval_is_persisted_with_the_plan(self):
        with closing(sqlite3.connect(self.path)) as db:
            fields, answer = db.execute(
                "SELECT fields, answer FROM plans WHERE id = ?", (self.plan_id,)
            ).fetchone()
        self.assertEqual(json.loads(fields), {"model": "vendor/model"})
        self.assertEqual(answer, "approve this plan")

    def test_reopened_ledger_preserves_budget_and_pending_charges(self):
        self.ledger.reserve_sessions(self.plan_id, ["a", "b"], Decimal("0.41"))
        other = Ledger(self.path)
        self.assertEqual(other.status(self.plan_id)["left"], Decimal("0.18"))
        self.assertIsNone(other.reserve_sessions(self.plan_id, ["c"], Decimal("0.19")))
        with self.assertRaises(KeyError):
            other.status("unknown")

    def test_low_decimal_precision_does_not_allow_overspend(self):
        self.assertIsNotNone(
            self.ledger.reserve_sessions(self.plan_id, ["first"], Decimal("0.991"))
        )
        with localcontext(prec=1):
            self.assertIsNone(
                self.ledger.reserve_sessions(self.plan_id, ["second"], Decimal("0.01"))
            )
            self.assertEqual(self.ledger.status(self.plan_id)["left"], Decimal("0.009"))

    def test_negative_or_nonfinite_money_cannot_change_balance(self):
        (session,) = self.ledger.reserve_sessions(
            self.plan_id, ["first"], Decimal("0.6")
        )
        for amount in (Decimal(-1), Decimal("NaN"), Decimal("Infinity")):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError):
                    self.ledger.reserve_sessions(self.plan_id, ["invalid"], amount)
                with self.assertRaises(ValueError):
                    self.ledger.settle(session, amount)
        self.assertEqual(self.ledger.status(self.plan_id)["left"], Decimal("0.40"))
        self.assertTrue(self.ledger.start(session))

    def test_settle_records_metered_overage_and_blocks_further_spend(self):
        (session,) = self.ledger.reserve_sessions(
            self.plan_id, ["first"], Decimal("1.00")
        )
        self.ledger.settle(session, Decimal("1.01"))
        self.assertEqual(self.ledger.status(self.plan_id)["left"], Decimal("-0.01"))
        self.assertIsNone(
            self.ledger.reserve_sessions(self.plan_id, ["second"], Decimal("0.00"))
        )
