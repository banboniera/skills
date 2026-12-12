"""Offline validation uses synthetic observations only."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts" / "validate_usage.py"


class UsageTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.report = root / "report.json"
        self.usage = root / "usage.json"
        self.data = {
            "sampling": "Every second eligible task, followed for seven days",
            "baseline": {
                "eligible": 2,
                "sampled": 1,
                "observations": [
                    {
                        "id": "private1",
                        "selected": False,
                        "accepted": True,
                        "abandoned": False,
                        "reverted": False,
                        "corrections": 1,
                        "review_seconds": 5,
                        "repair_seconds": 12,
                    },
                ],
            },
            "candidate": {
                "eligible": 6,
                "sampled": 3,
                "observations": [
                    {
                        "id": "private2",
                        "selected": True,
                        "accepted": True,
                        "abandoned": False,
                        "reverted": True,
                        "corrections": 0,
                        "review_seconds": 3.5,
                        "repair_seconds": 0,
                    },
                    {
                        "id": "private3",
                        "selected": False,
                        "accepted": False,
                        "abandoned": True,
                        "corrections": 4,
                        "review_seconds": 2.5,
                        "repair_seconds": None,
                    },
                ],
            },
        }
        self.save_report(0.25)

    def save_report(self, mean, **fields):
        data = {
            "split": "dev",
            "quality": "incomplete" if mean is None else "uncertain",
            "mean": mean,
            "recommendation": "keep baseline",
            "resources": {"candidate": {"seconds": 400, "asks": 7}},
            **fields,
        }
        raw = json.dumps(data).encode()
        self.report.write_bytes(raw)
        self.data["report_sha256"] = hashlib.sha256(raw).hexdigest()

    def run_cli(self, *, valid=True):
        self.usage.write_text(json.dumps(self.data), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, CLI, "--report", self.report, "--usage", self.usage],
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(result.returncode, 0 if valid else 1, result.stderr)
        self.assertNotIn("private", result.stdout + result.stderr)
        if valid:
            return json.loads(result.stdout)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Traceback", result.stderr)
        return result.stderr

    def test_selection_missing_rows_and_missing_fields_have_distinct_denominators(self):
        before = self.report.read_bytes()
        result = self.run_cli()
        self.assertEqual(self.report.read_bytes(), before)
        self.assertEqual(result["sampling"], self.data["sampling"])
        arm = result["candidate"]
        self.assertEqual(arm["eligible"], 6)
        self.assertEqual(arm["sampled"], 3)
        self.assertEqual(arm["missing_rows"], 1)
        metrics = arm["metrics"]
        self.assertEqual(metrics["selected"]["mean"], 0.5)
        self.assertEqual(metrics["accepted"]["mean"], 0.5)
        self.assertEqual(metrics["abandoned"]["mean"], 0.5)
        self.assertEqual(metrics["corrections"]["mean"], 2)
        self.assertEqual(metrics["review_seconds"]["mean"], 3)
        self.assertEqual(metrics["reverted"], {"mean": 1, "observed": 1, "missing": 2})
        self.assertEqual(
            metrics["repair_seconds"], {"mean": 0, "observed": 1, "missing": 2}
        )
        self.assertEqual(result["candidate_minus_baseline"]["repair_seconds"], -12)

    def test_acceptance_compared_with_quality_delta_not_policy_or_machine_time(self):
        result = self.run_cli()
        self.assertEqual(result["offline"]["direction"], "higher")
        self.assertEqual(result["acceptance_direction"], "lower")
        self.assertIsNotNone(result["same_direction"])
        self.assertFalse(result["same_direction"])
        self.save_report(-0.2)
        self.assertTrue(self.run_cli()["same_direction"])
        self.save_report(0)
        self.assertEqual(self.run_cli()["offline"]["direction"], "flat")
        self.save_report(None)
        self.assertIsNone(self.run_cli()["same_direction"])

    def test_confirmation_agreement_requires_directional_evidence(self):
        for split, evidence, expected in (
            ("dev", "improved", None),
            ("confirm", "inconclusive", None),
            ("confirm", "equivalent", None),
            ("confirm", "improved", False),
            ("confirm", "regressed", True),
        ):
            mean = -0.2 if evidence == "regressed" else 0.2
            self.save_report(mean, split=split, evidence=evidence)
            self.assertIs(self.run_cli()["confirmed_same_direction"], expected)

    def test_invalid_or_nonpredictive_runs_do_not_claim_directional_agreement(self):
        for evidence, contract in (
            ("invalid", {}),
            ("improved", {"calibration": True}),
            ("improved", {"diagnostic": "forced"}),
            ("improved", {"diagnostic": "disabled"}),
        ):
            with self.subTest(evidence=evidence, contract=contract):
                self.save_report(1, evidence=evidence, contract=contract)
                result = self.run_cli()
                self.assertIsNone(result["same_direction"])
                self.assertEqual(result["acceptance_direction"], "lower")
                offline = result["offline"]
                self.assertIsNone(offline["direction"])
                self.assertEqual(offline["mean"], 1)
                self.assertEqual(offline["evidence"], evidence)
                self.assertEqual(
                    offline["calibration"], contract.get("calibration", False)
                )
                self.assertEqual(offline["diagnostic"], contract.get("diagnostic"))

    def test_weighted_mean_tolerates_only_suite_roundoff(self):
        for mean, direction in (
            (1.0000000000005, "higher"),
            (-1.0000000000005, "lower"),
        ):
            with self.subTest(mean=mean):
                self.save_report(mean, evidence="inconclusive")
                result = self.run_cli()
                self.assertEqual(result["offline"]["direction"], direction)
                self.assertEqual(result["offline"]["mean"], mean)
        self.save_report(1.000000000002)
        self.run_cli(valid=False)

    def test_unmeasured_arm_is_not_a_zero_or_a_tie(self):
        self.data["candidate"]["observations"] = []
        result = self.run_cli()
        self.assertIsNone(result["same_direction"])
        self.assertIsNone(result["acceptance_direction"])
        self.assertIsNone(result["candidate_minus_baseline"]["review_seconds"])
        self.assertEqual(
            result["candidate"]["metrics"]["repair_seconds"],
            {"mean": None, "observed": 0, "missing": 3},
        )

    def test_usage_must_match_exact_saved_report(self):
        self.report.write_bytes(self.report.read_bytes() + b"\n")
        self.assertIn("report_sha256", self.run_cli(valid=False))

    def test_impossible_or_duplicate_observations_do_not_enter_summary(self):
        rows = self.data["candidate"]["observations"]
        original = rows[0]
        for change in (
            {"id": "private1"},
            {"accepted": False},
            {"abandoned": True},
            {"selected": 1},
            {"review_seconds": -1},
            {"repair_seconds": float("nan")},
            {"corrections": True},
            {"corrections": 1.5},
            {"session": "private"},
        ):
            with self.subTest(change=change):
                rows[0] = original | change
                self.run_cli(valid=False)

    def test_sampling_must_be_accounted_for(self):
        for sampled in (1, 7):
            self.data["candidate"]["sampled"] = sampled
            self.run_cli(valid=False)
        self.data["candidate"]["sampled"] = 3
        self.data["sampling"] = " "
        self.run_cli(valid=False)

    def test_invalid_report_is_not_treated_as_a_prediction(self):
        self.save_report(mean=True)
        self.run_cli(valid=False)
