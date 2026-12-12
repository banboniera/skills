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

    def test_unfunded_batch_reserves_nothing(self):
        self.assertIsNone(
            self.ledger.reserve_sessions(self.plan_id, ["a", "b"], Decimal("0.51"))
        )
        self.assertEqual(self.ledger.status(self.plan_id)["reserved"], Decimal(0))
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

    def test_batch_claimed_once(self):
        freeze_id = self.ledger.freeze("skills/widget", "candidate")
        self.ledger.register("batch", freeze_id)
        self.assertIsNone(self.ledger.claim("batch", self.plan_id, "candidate"))
        self.assertRegex(
            self.ledger.claim("batch", self.plan_id, "candidate"), r"already"
        )
        plan_id = self.ledger.record_plan({}, "yes", Decimal(1))
        self.assertRegex(self.ledger.claim("batch", plan_id, "candidate"), r"already")

    def test_batch_refuses_other_candidate(self):
        freeze_id = self.ledger.freeze("skills/widget", "candidate")
        self.ledger.register("batch", freeze_id)
        self.assertRegex(
            self.ledger.claim("batch", self.plan_id, "other"), r"candidate"
        )
        self.assertIsNone(self.ledger.claim("batch", self.plan_id, "candidate"))

    def test_batch_registration_cannot_be_rebound(self):
        freeze_id = self.ledger.freeze("skills/widget", "candidate")
        other_freeze_id = self.ledger.freeze("skills/widget", "other")
        self.ledger.register("batch", freeze_id)
        with self.assertRaises(ValueError):
            self.ledger.register("batch", other_freeze_id)
        self.assertIsNone(self.ledger.claim("batch", self.plan_id, "candidate"))

    def test_approval_is_persisted_with_the_plan(self):
        with closing(sqlite3.connect(self.path)) as db:
            fields, answer, budget = db.execute(
                "SELECT fields, answer, budget FROM plans WHERE id = ?", (self.plan_id,)
            ).fetchone()
        self.assertEqual(json.loads(fields), {"model": "vendor/model"})
        self.assertEqual((answer, budget), ("approve this plan", "1.00"))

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

    def test_settle_records_metered_overage_and_blocks_further_spend(self):
        (session,) = self.ledger.reserve_sessions(
            self.plan_id, ["first"], Decimal("1.00")
        )
        self.ledger.settle(session, Decimal("1.01"))
        self.assertEqual(self.ledger.status(self.plan_id)["left"], Decimal("-0.01"))
        self.assertIsNone(
            self.ledger.reserve_sessions(self.plan_id, ["second"], Decimal("0.00"))
        )
