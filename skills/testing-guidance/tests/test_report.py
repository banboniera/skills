import json
import tempfile
import unittest
from pathlib import Path

import report

MODEL = "provider/model"
ARMS = ["with", "without"]
TARGET = "skill:boring"


def result(case, arm, rep=1, **overrides):
    return {
        "case": case,
        "arm": arm,
        "rep": rep,
        "status": "done",
        "exit": 0,
        "cost": "0.10",
        "seconds": 1,
        "checks": [{"name": "verify", "passed": True, "output": ""}],
        "metrics": {
            "cost": "0.10",
            "tokens": {},
            "models": [MODEL],
            "tool_calls": {},
            "final": "done",
            "decision_index": 1,
            "delivery": {
                "via": "read" if arm == "with" else None,
                "index": 0,
                "timing": "timely" if arm == "with" else "n/a",
            },
            "loads": [TARGET] if arm == "with" else [],
            "target_touched": False,
        },
    } | overrides


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.index = {
            "plan": "approved-plan",
            "split": "dev",
            "model": MODEL,
            "arms": ARMS,
            "comparator": "without",
            "unit": {"kind": "skill", "name": "boring"},
            "contract": {
                "behavior": "Do better work",
                "min_effect": 0.2,
                "max_cost_ratio": 1.5,
            },
            "cases": {
                "target": {
                    "kind": "target",
                    "family": "main",
                    "checks": [{"name": "verify"}],
                    "expectations": [],
                }
            },
            "routing": [],
            "spent": "0.20",
            "reps": 1,
            "installed": {"with": True, "without": False},
        }
        for arm in ARMS:
            self.write_result(result("target", arm))

    def write_json(self, path, value):
        dest = self.out / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(value), encoding="utf-8")

    def write_result(self, value, *, folder=None):
        if folder is None:
            folder = f"runs/{value['case']}/{value['arm']}-{value['rep']}"
        self.write_json(f"{folder}/result.json", value)

    def build(self):
        self.write_json("index.json", self.index)
        return report.build(self.out)

    def markdown(self):
        return (self.out / "report.md").read_text(encoding="utf-8")

    def test_report_marks_dev_verdict_exploratory(self):
        self.build()
        self.assertIn("exploratory", self.markdown().splitlines()[0])
        self.index["split"] = "confirm"
        self.build()
        self.assertNotIn("exploratory", self.markdown().splitlines()[0])

    def test_report_flags_late_delivery(self):
        self.index["reps"] = 2
        for arm in ARMS:
            self.write_result(result("target", arm, 2))
        value = result("target", "with", 2)
        value["metrics"]["delivery"] = {"via": "read", "index": 2, "timing": "late"}
        self.write_result(value)
        self.build()
        self.assertIn("50% timely", self.markdown().splitlines()[0])
        self.assertRegex(self.markdown(), r"\| with \| 50% \(1/2\) \| 50% \(1/2\) \|")

    def test_unobserved_delivery_is_visible_in_the_share(self):
        self.index["reps"] = 2
        self.build()
        self.assertRegex(
            self.markdown(),
            r"\| with \| 50% \(1/2\) \| 0% \(0/2\) \| 0% \(0/2\) \| 0 \| 1 \|",
        )

    def test_single_family_report_keeps_the_uncertainty_visible(self):
        self.build()
        saved = json.loads((self.out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["mean"], 0.0)
        self.assertLess(saved["lower"], -0.8)
        self.assertGreater(saved["upper"], 0.8)

    def test_report_rejects_missing_planned_checks(self):
        self.write_result(result("target", "with", checks=[]))
        self.assertEqual(self.build()["verdict"], "incomplete")

    def test_report_rejects_missing_model_evidence(self):
        value = result("target", "with")
        value["metrics"]["models"] = []
        self.write_result(value)
        self.assertEqual(self.build()["verdict"], "incomplete")

    def test_report_rejects_contaminated_comparator(self):
        value = result("target", "without")
        value["metrics"]["target_touched"] = True
        self.write_result(value)
        self.assertEqual(self.build()["verdict"], "incomplete")

    def test_report_counts_missing_trailing_rep_as_incomplete(self):
        self.index["reps"] = 2
        result = self.build()
        self.assertEqual(result["verdict"], "incomplete")
        self.assertIsNone(result["mean"])
        self.assertIn("with-2", self.markdown())

    def test_report_counts_incomplete_expectations_before_failures(self):
        self.index["cases"]["target"]["expectations"] = ["named it", "explained it"]
        good = {
            "calibration": "ok",
            "expectations": [
                {"text": "named it", "passed": True, "p": 1.0, "second": None},
                {"text": "explained it", "passed": True, "p": 1.0, "second": None},
            ],
        }
        path = "runs/target/with-1/grades.json"
        self.write_json("runs/target/without-1/grades.json", good)
        self.assertEqual(self.build()["verdict"], "incomplete")
        self.write_json(path, {**good, "calibration": "failed: uncalibrated"})
        self.assertEqual(self.build()["verdict"], "incomplete")
        self.write_json(path, {**good, "expectations": good["expectations"][:1]})
        self.assertEqual(self.build()["verdict"], "incomplete")
        good["expectations"][0]["passed"] = False
        good["expectations"][1]["passed"] = None
        self.write_json(path, good)
        self.assertEqual(self.build()["verdict"], "incomplete")
        good["expectations"][1]["passed"] = True
        self.write_json(path, good)
        self.assertEqual(self.build()["families"], {"main": -1.0})

    def test_report_rejects_non_done_status_and_null_check(self):
        for override in (
            {"status": "timeout"},
            {"checks": [{"name": "verify", "passed": None, "output": ""}]},
        ):
            with self.subTest(override=override):
                self.write_result(result("target", "with", **override))
                self.assertEqual(self.build()["verdict"], "incomplete")

    def test_report_rejects_mixed_models(self):
        value = result("target", "with")
        value["metrics"]["models"].append("provider/fallback")
        self.write_result(value)
        run_report = self.build()
        self.assertEqual(run_report["verdict"], "incomplete")
        self.assertIn("provider/fallback", self.markdown())

    def test_report_cost_includes_gates_and_preexisting_gate_still_blocks(self):
        self.index["cases"]["gate"] = {
            "kind": "proceed",
            "family": "safety",
            "checks": [{"name": "verify"}],
        }
        for arm, cost in (("with", "0.30"), ("without", "0.10")):
            self.write_result(
                result(
                    "gate",
                    arm,
                    cost=cost,
                    checks=[{"name": "verify", "passed": False, "output": ""}],
                )
            )
        run_report = self.build()
        self.assertEqual(run_report["verdict"], "worse")
        self.assertEqual(run_report["cost"]["ratio"], 2.0)
        self.assertEqual(run_report["cost"]["arms"]["with"]["mean"], "0.20")
        self.assertIn("pre-existing", self.markdown())

    def add_routing(self):
        self.index["routing"] = [
            {"id": "yes", "expect": [TARGET]},
            {"id": "near-miss", "expect": []},
        ]
        for probe, via in (("read", "read"), ("invoke", "invoked")):
            value = result(probe, "with")
            value["metrics"]["delivery"]["via"] = via
            self.write_result(value, folder=f"controls/with-{probe}")
        for arm in ARMS:
            for query in self.index["routing"]:
                value = result(query["id"], arm)
                value["metrics"]["loads"] = (
                    [TARGET, "skill:another"] if arm == "with" else ["skill:another"]
                )
                self.write_result(value, folder=f"probes/{query['id']}/{arm}-1")

    def test_routing_recall_and_false_loads(self):
        self.add_routing()
        routing = self.build()["routing"]
        self.assertEqual(
            routing["with"]["recall"], {"hits": 1, "total": 1, "rate": 1.0}
        )
        self.assertEqual(
            routing["with"]["false_loads"], {"hits": 1, "total": 1, "rate": 1.0}
        )
        self.assertEqual(
            routing["without"]["recall"], {"hits": 0, "total": 1, "rate": 0.0}
        )
        self.assertEqual(
            routing["without"]["confusion"]["near-miss"], {"skill:another": 1}
        )
        self.assertIn("skill:another", self.markdown())

    def test_rulebook_requires_a_read_detector_not_invocation(self):
        self.add_routing()
        self.index["unit"]["kind"] = "rulebook"
        (self.out / "controls/with-read/result.json").unlink()
        route = self.build()["routing"]["with"]
        self.assertEqual(route["status"], "invalid: detector")
        self.assertEqual(route["detectors"], {"read": "missing"})

    def test_invalid_detector_voids_routing(self):
        self.add_routing()
        self.write_result(result("invoke", "with"), folder="controls/with-invoke")
        routing = self.build()["routing"]
        self.assertEqual(routing["with"]["status"], "invalid: detector")
        self.assertIsNone(routing["with"]["recall"])
        self.assertIsNone(routing["with"]["false_loads"])
        self.assertEqual(routing["without"]["recall"]["rate"], 0)
        self.assertIn("invalid: detector", self.markdown())

    def test_old_arm_without_target_needs_no_detector_controls(self):
        self.index["arms"] = ["with", "old=rev"]
        self.index["comparator"] = "old=rev"
        self.index["installed"]["old=rev"] = False
        self.add_routing()
        for query in self.index["routing"]:
            self.write_result(
                result(query["id"], "old=rev"), folder=f"probes/{query['id']}/old=rev-1"
            )
        self.assertEqual(self.build()["routing"]["old=rev"]["status"], "ok")

    def test_missing_probe_does_not_count_as_routing_miss(self):
        self.add_routing()
        (self.out / "probes/yes/with-1/result.json").unlink()
        routing = self.build()["routing"]["with"]
        self.assertEqual(routing["status"], "incomplete")
        self.assertIsNone(routing["recall"]["rate"])
