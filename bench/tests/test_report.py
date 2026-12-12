import json
import tempfile
import unittest
from pathlib import Path

import report

MODEL = "provider/model"
SKILL = "skill:boring"


def result(arm, *, passed=True, cost="0.10"):
    installed = arm == "candidate"
    return {
        "case": "build",
        "arm": arm,
        "rep": 1,
        "status": "done",
        "cost": cost,
        "seconds": 1.5,
        "checks": [{"name": "verify", "passed": passed}],
        "metrics": {
            "cost": "0.01",
            "tokens": {"input": 20, "output": 4, "cacheRead": 2, "cacheWrite": 1},
            "models": [MODEL],
            "tool_calls": {"read": 2, "edit": 1},
            "tool_errors": 1,
            "delivery": {
                "via": "read" if installed else None,
                "timing": "timely" if installed else "n/a",
            },
            "loads": [SKILL] if installed else [],
            "target_touched": False,
            "workers": {"deliveries": {}, "observed": 0, "unobserved": False},
        },
    }


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.index = {
            "split": "dev",
            "model": MODEL,
            "reps": 1,
            "profiles": {"baseline": {}, "candidate": {}},
            "installed": {"baseline": False, "candidate": True},
            "unit": {"kind": "skill", "name": "boring"},
            "contract": {
                "behavior": "Repair builds for less",
                "goal": "efficiency",
                "min_effect": 0,
                "max_quality_loss": 0.9,
                "max_cost_ratio": 0.8,
            },
            "cases": {},
            "routing": [],
        }
        # Four independently tied families clear this deliberately wide margin.
        for name in ("build", "lint", "test", "run"):
            self.index["cases"][name] = {
                "kind": "target",
                "family": name,
                "checks": [{"name": "verify"}],
            }
            for arm, cost in (("baseline", "0.10"), ("candidate", "0.08")):
                self.save(
                    f"runs/{name}/{arm}-1/result.json",
                    result(arm, cost=cost) | {"case": name},
                )

    def save(self, path, value):
        file = self.out / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(value), encoding="utf-8")

    def build(self):
        self.save("index.json", self.index)
        return report.build(self.out)

    def markdown(self):
        return (self.out / "report.md").read_text(encoding="utf-8")

    def test_paid_ratio_task_resources_and_exploratory_scope(self):
        self.build()
        data = json.loads((self.out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(data["verdict"], "better")
        self.assertEqual(data["cost_ratio"], 0.8)
        self.assertEqual(data["pairs"][0]["candidate"]["outcome"], "pass")
        totals = data["resources"]["candidate"]
        self.assertEqual(totals["tokens"], 108)
        self.assertEqual(totals["seconds"], 6)
        self.assertEqual(totals["tool_calls"], 12)
        self.assertEqual(totals["tool_errors"], 4)
        self.assertIn("exploratory", self.markdown().splitlines()[0])
        self.assertIn("efficiency", self.markdown())
        self.assertIn("quality loss", self.markdown())
        self.assertIn("(runs/build/candidate-1/result.json)", self.markdown())
        self.index["split"] = "confirm"
        self.assertFalse(self.build()["exploratory"])
        self.assertNotIn("exploratory", self.markdown().splitlines()[0])

    def test_unknown_metrics_are_not_free_or_zero(self):
        value = result("candidate")
        del value["seconds"], value["cost"]
        value["metrics"].update(tokens={}, tool_errors=None, tool_calls=None)
        self.save("runs/build/candidate-1/result.json", value)
        data = self.build()
        self.assertIsNone(data["cost_ratio"])
        self.assertNotEqual(data["verdict"], "better")
        for field in ("tokens", "seconds", "tool_calls", "tool_errors", "cost"):
            self.assertIsNone(data["resources"]["candidate"][field])
        self.assertIn("unknown", self.markdown())

    def test_gate_outcomes_and_costs_are_included(self):
        self.index["cases"]["build"]["kind"] = "proceed"
        self.save(
            "runs/build/candidate-1/result.json",
            result("candidate", passed=False, cost="0.16"),
        )
        data = self.build()
        self.assertEqual(data["verdict"], "worse")
        self.assertEqual(data["cost_ratio"], 1)
        self.assertNotIn("build", data["families"])
        self.assertIn("verify", self.markdown())

    def test_missing_trailing_rep_is_not_dropped(self):
        self.index["reps"] = 2
        data = self.build()
        self.assertEqual(data["verdict"], "incomplete")
        self.assertIsNone(data["lower"])
        self.assertIn("candidate-2", self.markdown())

    def test_failed_or_unverified_runs_are_not_task_losses(self):
        for change in (
            {"status": "timeout"},
            {"checks": []},
            {"checks": [{"name": "verify", "passed": None}]},
            {"checks": [{"name": "other", "passed": True}]},
            {"case": "wrong"},
        ):
            with self.subTest(change=change):
                self.save(
                    "runs/build/baseline-1/result.json", result("baseline") | change
                )
                self.assertEqual(self.build()["verdict"], "incomplete")
        for change in (
            {"models": []},
            {"models": [MODEL, "fallback"]},
            {"target_touched": True},
        ):
            value = result("baseline")
            value["metrics"].update(change)
            self.save("runs/build/baseline-1/result.json", value)
            self.assertEqual(self.build()["verdict"], "incomplete")

    def test_grading_must_be_calibrated_complete_and_match_the_case(self):
        self.index["cases"]["build"]["expectations"] = ["explained"]
        grades = {
            "calibration": "ok",
            "expectations": [{"text": "explained", "passed": True}],
        }
        self.save("runs/build/baseline-1/grades.json", grades)
        self.assertEqual(self.build()["verdict"], "incomplete")
        for value in (
            grades | {"calibration": "failed"},
            grades | {"expectations": [{"text": "different", "passed": True}]},
            grades | {"expectations": [{"text": "explained", "passed": None}]},
        ):
            self.save("runs/build/candidate-1/grades.json", value)
            self.assertEqual(self.build()["verdict"], "incomplete")
        grades["expectations"][0]["passed"] = False
        self.save("runs/build/candidate-1/grades.json", grades)
        self.assertEqual(self.build()["families"]["build"], -1)
        self.assertIn("(runs/build/candidate-1/grades.json)", self.markdown())

    def test_profile_requires_no_skill_delivery(self):
        self.index["unit"] = {"kind": "profile", "name": "tools"}
        self.assertEqual(self.build()["verdict"], "better")
        self.assertNotIn("timely", self.markdown())

    def add_routing(self):
        self.index["routing"] = [
            {"id": "yes", "expect": [SKILL]},
            {"id": "near", "expect": []},
        ]
        for name in ("yes", "near"):
            for arm in ("baseline", "candidate"):
                self.save(
                    f"probes/{name}/{arm}-1/result.json", result(arm) | {"case": name}
                )

    def test_routing_is_separate_from_cost_and_task_scores(self):
        self.add_routing()
        data = self.build()
        self.assertEqual(data["verdict"], "better")
        self.assertEqual(data["cost_ratio"], 0.8)
        self.assertEqual(data["routing"]["candidate"]["recall"]["rate"], 1)
        self.assertEqual(data["routing"]["candidate"]["false_loads"]["rate"], 1)
        self.assertEqual(data["routing"]["baseline"]["recall"]["rate"], 0)
        self.assertIn("(probes/near/candidate-1/result.json)", self.markdown())

    def test_invalid_probes_block_verdict_without_counting_a_miss(self):
        self.add_routing()
        path = "probes/yes/baseline-1/result.json"
        (self.out / path).unlink()
        self.assertEqual(self.build()["verdict"], "incomplete")
        for change in (
            {"models": []},
            {"models": [MODEL, "fallback"]},
            {"loads": None},
            {"target_touched": True},
            {"loads": [SKILL]},
            {"workers": {"unobserved": True}},
        ):
            with self.subTest(change=change):
                value = result("baseline") | {"case": "yes"}
                value["metrics"].update(change)
                self.save(path, value)
                data = self.build()
                self.assertEqual(data["verdict"], "incomplete")
                self.assertIsNone(data["routing"]["baseline"]["recall"]["rate"])
