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
            "main_models": [MODEL],
            "worker_models": [],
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
            "index_version": 1,
            "split": "dev",
            "model": MODEL,
            "reps": 1,
            "profiles": {"baseline": {}, "candidate": {}},
            "roles": {"baseline": {}, "candidate": {}},
            "installed": {"baseline": False, "candidate": True},
            "unit": {"kind": "skill", "name": "boring"},
            "contract": {
                "behavior": "Repair builds for less",
                "goal": "efficiency",
                "min_effect": 0,
                "max_quality_loss": 0.9,
                "max_cost_ratio": 0.8,
                "routing": "manual",
                "pilot": "Stop if the next build needs manual repair.",
            },
            "cases": {},
            "routing": [],
        }
        # Four independently tied families clear this deliberately wide margin.
        for name in ("build", "lint", "test", "run"):
            self.index["cases"][name] = {
                "kind": "target",
                "family": name,
                "prompt": f"Use skill://boring for {name}.",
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

    def test_legacy_marker_inferred_only_for_unmarked_confirmation(self):
        self.assertFalse(self.build()["legacy_freeze"])
        self.index["split"] = "confirm"
        del self.index["contract"]["pilot"]
        self.assertTrue(self.build()["legacy_freeze"])
        self.assertIn("legacy", self.markdown().lower())
        self.index["legacy_freeze"] = False
        self.assertFalse(self.build()["legacy_freeze"])
        self.assertNotIn("legacy", self.markdown().lower())

    def test_absolute_rates_reliability_and_legacy_freeze(self):
        self.index.update(split="confirm", legacy_freeze=True, reps=2)
        del self.index["contract"]["pilot"]
        for name in self.index["cases"]:
            for arm, cost in (("baseline", "0.10"), ("candidate", "0.08")):
                passed = not (name == "lint" and arm == "baseline")
                sample = result(arm, passed=passed, cost=cost)
                self.save(
                    f"runs/{name}/{arm}-2/result.json",
                    sample | {"case": name, "rep": 2},
                )
        data = self.build()
        self.assertTrue(data["legacy_freeze"])
        self.assertEqual(data["pass_rate"], {"baseline": 0.875, "candidate": 1})
        self.assertEqual(data["slices"]["target"]["all_reps"]["baseline"], 0.75)
        self.assertEqual(data["evidence"], "inconclusive")
        self.assertEqual(data["recommendation"], "adopt")
        self.assertIn("legacy", self.markdown().lower())
        self.assertIn("0.875", self.markdown())

    def test_agent_cap_exhaustion_needs_valid_evidence_and_is_not_a_probe_miss(self):
        path = "runs/build/candidate-1/result.json"
        sample = result("candidate") | {"status": "exhausted", "checks": []}
        self.save(path, sample)
        data = self.build()
        self.assertEqual(data["family_counts"]["build"]["losses"], 1)
        self.assertIn("cap", data["pairs"][0]["candidate"]["reason"])
        self.add_routing()
        self.save("probes/yes/candidate-1/result.json", sample | {"case": "yes"})
        data = self.build()
        self.assertIsNone(data["routing"]["candidate"]["recall"]["rate"])
        for change in ({"models": []}, {"target_touched": True}):
            self.save(path, sample | {"metrics": sample["metrics"] | change})
            self.assertEqual(self.build()["evidence"], "invalid")

    def test_diagnostics_and_calibration_do_not_recommend_a_change(self):
        contract = self.index["contract"]
        del contract["pilot"]
        for mode in ("forced", "disabled"):
            contract["diagnostic"] = mode
            self.assertEqual(self.build()["recommendation"], "diagnostic only")
            self.assertIn(mode, self.markdown())
        del contract["diagnostic"]
        contract["calibration"] = True
        self.assertEqual(self.build()["recommendation"], "calibration only")

    def test_pilot_projection_uses_variance_and_budget_never_holdout(self):
        self.index["cap"] = "0.50"
        contract = self.index["contract"]
        contract.update(bound="bernstein", confirmation_budget_usd=1000)
        plan = self.build()["sizing"]
        self.assertTrue(plan["fits_budget"])
        self.assertGreater(plan["families"]["target"], 4)
        self.assertIn("pilot", self.markdown().lower())
        for arm, cost in (("baseline", "0.10"), ("candidate", "0.08")):
            name = "build" if arm == "baseline" else "test"
            self.save(
                f"runs/{name}/{arm}-1/result.json",
                result(arm, passed=False, cost=cost) | {"case": name},
            )
        contract["confirmation_budget_usd"] = 1
        noisy = self.build()["sizing"]
        self.assertFalse(noisy["fits_budget"])
        self.assertGreater(noisy["families"]["target"], plan["families"]["target"])
        contract["max_quality_loss"] = 0.1
        self.assertGreater(
            self.build()["sizing"]["families"]["target"], noisy["families"]["target"]
        )
        self.index["split"] = "confirm"
        del contract["pilot"]
        self.assertIsNone(self.build()["sizing"])

    def test_slice_regression_blocks_but_shared_failure_does_not(self):
        self.index["split"] = "confirm"
        del self.index["contract"]["pilot"]
        self.index["contract"]["max_quality_loss"] = 0.89
        for i in range(60):
            name = f"routine{i}"
            self.index["cases"][name] = {
                "kind": "ordinary",
                "family": name,
                "checks": [{"name": "verify"}],
            }
            for arm, cost in (("baseline", "0.10"), ("candidate", "0.08")):
                self.save(
                    f"runs/{name}/{arm}-1/result.json",
                    result(arm, passed=False, cost=cost) | {"case": name},
                )
        self.assertEqual(self.build()["recommendation"], "adopt")
        for i in range(60):
            name = f"routine{i}"
            self.save(
                f"runs/{name}/baseline-1/result.json",
                result("baseline") | {"case": name},
            )
        data = self.build()
        self.assertEqual(data["recommendation"], "revise")
        self.assertEqual(data["safeguards"], "passed")
        self.assertIn("regressed", self.markdown())

    def test_collateral_uncertainty_blocks_confirmation(self):
        self.index["split"] = "confirm"
        del self.index["contract"]["pilot"]
        for kind in ("ordinary", "adjacent"):
            self.index["cases"]["extra"] = {
                "kind": kind,
                "family": "extra",
                "checks": [{"name": "verify"}],
            }
            for arm, cost in (("baseline", "0.10"), ("candidate", "0.08")):
                self.save(
                    f"runs/extra/{arm}-1/result.json",
                    result(arm, cost=cost) | {"case": "extra"},
                )
            data = self.build()
            self.assertEqual(data["quality"], "met")
            self.assertEqual(data["recommendation"], "keep baseline")
            self.assertIn(kind, " ".join(data["reasons"]))

    def test_cost_weights_family_means_not_session_counts(self):
        self.index["contract"]["usage_weights"] = {"target": 0.2, "ordinary": 0.8}
        for name in ("lint", "test", "run"):
            self.index["cases"][name]["kind"] = "ordinary"
        self.index["cases"]["lint"]["family"] = "test"
        self.save(
            "runs/run/candidate-1/result.json",
            result("candidate", cost="0.18") | {"case": "run"},
        )
        data = self.build()
        self.assertAlmostEqual(data["cost_ratio"], 1.2)
        self.assertEqual(data["resources"]["candidate"]["cost"], "0.42")
        self.assertEqual(data["cost"], "exceeded")

    def test_missing_ordinary_evidence_vetoes_even_unweighted_confirmation(self):
        self.index["split"] = "confirm"
        del self.index["contract"]["pilot"]
        self.index["cases"]["routine"] = {
            "kind": "ordinary",
            "family": "routine",
            "checks": [{"name": "verify"}],
        }
        data = self.build()
        self.assertEqual(data["quality"], "met")
        self.assertEqual(data["evidence"], "invalid")
        self.assertEqual(data["recommendation"], "keep baseline")
        self.index["contract"]["usage_weights"] = {"target": 1}
        data = self.build()
        self.assertIsNone(data["mean"])
        self.assertEqual(data["recommendation"], "keep baseline")

    def test_clarifications_are_not_corrections(self):
        interaction = {
            "turns": [],
            "clarifications": 2,
            "redundant": 0,
            "corrections": 1,
            "refusals": 0,
            "stops": 0,
        }
        self.index["cases"]["build"]["interaction"] = {"turns": []}
        self.save(
            "runs/build/candidate-1/result.json",
            result("candidate") | {"interaction": interaction},
        )
        data = self.build()
        self.assertEqual(data["pairs"][0]["candidate"]["interaction"]["corrections"], 1)
        self.assertIn("clarifications: 2", self.markdown())
        self.assertIn("corrections: 1", self.markdown())

    def test_unanimous_calibration_wins_are_not_an_improvement_claim(self):
        self.index["unit"] = {"kind": "profile"}
        self.index["installed"]["candidate"] = False
        self.index["contract"] = {
            "behavior": "Measure repeatability",
            "calibration": True,
            "min_effect": 0,
            "max_cost_ratio": 1,
        }
        for name in self.index["cases"]:
            self.save(
                f"runs/{name}/baseline-1/result.json",
                result("baseline", passed=False) | {"case": name},
            )
        summary = self.build()
        self.assertEqual(summary["mean"], 1)
        self.assertEqual(summary["recommendation"], "calibration only")

    def test_approved_worker_only_in_its_role(self):
        self.index["roles"] = {"candidate": {"review": "p/other"}, "baseline": {}}
        self.index["cases"]["build"]["required_workers"] = {"candidate": 1}
        path = "runs/build/candidate-1/result.json"
        sample = result("candidate")
        metrics = sample["metrics"]
        self.save(path, sample)
        self.assertEqual(self.build()["pairs"][0]["candidate"]["outcome"], "fail")
        metrics["workers"]["observed"] = 1
        metrics["models"].append("p/other")
        worker = {"role": "review", "models": ["p/other"]}
        metrics["worker_models"].append(worker)
        self.save(path, sample)
        self.assertEqual(self.build()["pairs"][0]["candidate"]["outcome"], "pass")
        worker["role"] = "wrong"
        self.save(path, sample)
        self.assertEqual(self.build()["quality"], "incomplete")

    def test_seconds_override_zero_dollars_but_not_missing_time(self):
        self.index["contract"]["cost_metric"] = "seconds"
        for name in self.index["cases"]:
            for arm, seconds in (("baseline", 10), ("candidate", 8)):
                sample = result(arm, cost="0") | {"case": name, "seconds": seconds}
                self.save(f"runs/{name}/{arm}-1/result.json", sample)
        self.assertEqual(self.build()["cost"], "met")
        for value in (0, None):
            for name in self.index["cases"]:
                sample = result("baseline") | {"case": name, "seconds": value}
                self.save(f"runs/{name}/baseline-1/result.json", sample)
            self.assertEqual(self.build()["cost"], "unknown")

    def test_preselected_resource_ratio(self):
        self.index["contract"]["cost_metric"] = "tokens"
        sample = result("candidate", cost="0.08")
        sample["metrics"]["tokens"]["cacheRead"] += 54
        self.save("runs/build/candidate-1/result.json", sample)
        data = self.build()
        self.assertEqual(data["cost_ratio"], 1.5)
        self.assertEqual(data["cost"], "exceeded")
        self.assertEqual(data["family_counts"]["build"]["ties"], 1)
        self.assertTrue(any("ceiling" in reason for reason in data["reasons"]))

    def markdown(self):
        return (self.out / "report.md").read_text(encoding="utf-8")

    def test_paid_ratio_task_resources_and_exploratory_scope(self):
        self.build()
        data = json.loads((self.out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(data["quality"], "met")
        self.assertEqual(data["recommendation"], "provisional")
        markdown = self.markdown()
        self.assertIn("manual repair", markdown)
        self.assertEqual(data["cost_ratio"], 0.8)
        self.assertEqual(data["pairs"][0]["candidate"]["outcome"], "pass")
        totals = data["resources"]["candidate"]
        self.assertEqual(totals["tokens"], 108)
        self.assertEqual(totals["seconds"], 6)
        self.assertEqual(totals["tool_calls"], 12)
        self.assertEqual(totals["tool_errors"], 4)
        self.assertIn("exploratory", markdown.splitlines()[0])
        self.assertIn("efficiency", markdown)
        self.assertIn("quality loss", markdown)
        self.assertIn("(runs/build/candidate-1/result.json)", markdown)
        self.index["split"] = "confirm"
        del self.index["contract"]["pilot"]
        self.assertEqual(self.build()["recommendation"], "adopt")
        self.assertNotIn("exploratory", self.markdown().splitlines()[0])

    def test_incompatible_indexes_leave_the_saved_report_intact(self):
        self.build()
        original = self.markdown()
        del self.index["index_version"]
        with self.assertRaisesRegex(ValueError, "index"):
            self.build()
        self.index["index_version"] = 1
        del self.index["contract"]["routing"]
        with self.assertRaisesRegex(ValueError, "routing"):
            self.build()
        self.assertEqual(self.markdown(), original)

    def test_manual_use_requires_an_explicit_target_prompt(self):
        self.index["cases"]["build"]["prompt"] = "Build the project"
        with self.assertRaisesRegex(ValueError, "explicit"):
            self.build()

    def test_unknown_metrics_are_not_free_or_zero(self):
        value = result("candidate")
        del value["seconds"], value["cost"]
        value["metrics"].update(tokens={}, tool_errors=None, tool_calls=None)
        self.save("runs/build/candidate-1/result.json", value)
        data = self.build()
        self.assertIsNone(data["cost_ratio"])
        self.assertEqual(data["quality"], "met")
        self.assertEqual(data["cost"], "unknown")
        self.assertEqual(data["recommendation"], "keep baseline")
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
        self.assertEqual(data["safeguards"], "blocked")
        self.assertEqual(data["recommendation"], "revise")
        self.assertEqual(data["cost_ratio"], 1)
        self.assertNotIn("build", data["families"])
        self.assertIn("verify", self.markdown())

    def test_missing_trailing_rep_is_not_dropped(self):
        self.index["reps"] = 2
        data = self.build()
        self.assertEqual(data["quality"], "incomplete")
        self.assertEqual(data["recommendation"], "keep baseline")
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
                self.assertEqual(self.build()["quality"], "incomplete")
        for change in (
            {"models": []},
            {"models": [MODEL, "fallback"]},
            {"target_touched": True},
        ):
            value = result("baseline")
            value["metrics"].update(change)
            self.save("runs/build/baseline-1/result.json", value)
            self.assertEqual(self.build()["quality"], "incomplete")

    def test_grading_must_be_calibrated_complete_and_match_the_case(self):
        self.index["cases"]["build"]["expectations"] = ["explained"]
        grades = {
            "calibration": "ok",
            "expectations": [{"text": "explained", "passed": True}],
        }
        self.save("runs/build/baseline-1/grades.json", grades)
        self.assertEqual(self.build()["quality"], "incomplete")
        for value in (
            grades | {"calibration": "failed"},
            grades | {"expectations": [{"text": "different", "passed": True}]},
            grades | {"expectations": [{"text": "explained", "passed": None}]},
        ):
            self.save("runs/build/candidate-1/grades.json", value)
            self.assertEqual(self.build()["quality"], "incomplete")
        grades["expectations"][0]["passed"] = False
        self.save("runs/build/candidate-1/grades.json", grades)
        self.assertEqual(self.build()["families"]["build"], -1)
        self.assertIn("(runs/build/candidate-1/grades.json)", self.markdown())

    def test_profile_requires_no_skill_delivery(self):
        self.index["unit"] = {"kind": "profile", "name": "profile"}
        self.index["installed"]["candidate"] = False
        del self.index["contract"]["routing"]
        for name in self.index["cases"]:
            sample = result("candidate", cost="0.08") | {"case": name}
            del sample["metrics"]["delivery"], sample["metrics"]["loads"]
            self.save(f"runs/{name}/candidate-1/result.json", sample)
        data = self.build()
        self.assertEqual(data["selection"], "not tested")
        self.assertEqual(data["recommendation"], "provisional")
        self.assertNotIn("timely", self.markdown())

    def test_pilot_needs_a_rollback_and_no_task_regression(self):
        contract = self.index["contract"]
        rollback = contract.pop("pilot")
        self.assertEqual(self.build()["recommendation"], "keep baseline")
        contract["pilot"] = rollback
        contract["max_quality_loss"] = 0.03
        self.assertEqual(self.build()["recommendation"], "provisional")
        self.save(
            "runs/build/candidate-1/result.json",
            result("candidate", passed=False, cost="0.08"),
        )
        self.assertEqual(self.build()["recommendation"], "keep baseline")

    def test_no_timely_use_cannot_support_a_skill_recommendation(self):
        for name in self.index["cases"]:
            value = result("candidate", cost="0.08")
            value["metrics"]["delivery"]["timing"] = "partial"
            value["case"] = name
            self.save(f"runs/{name}/candidate-1/result.json", value)
        data = self.build()
        self.assertEqual(data["quality"], "met")
        self.assertEqual(data["recommendation"], "keep baseline")
        self.assertIn("timely", self.markdown())

    def test_unconfirmed_task_win_recommends_only_an_opt_in_pilot(self):
        self.index["contract"] = {
            "behavior": "Fix builds",
            "routing": "manual",
            "min_effect": 0.1,
            "max_cost_ratio": 1,
            "pilot": "Stop on a broken build",
        }
        self.save("runs/build/baseline-1/result.json", result("baseline", passed=False))
        data = self.build()
        self.assertEqual(data["quality"], "uncertain")
        self.assertEqual(data["recommendation"], "provisional")
        self.index["contract"]["min_effect"] = 0.25
        self.assertEqual(self.build()["recommendation"], "keep baseline")
        self.index["contract"]["min_effect"] = 0.1
        del self.index["contract"]["pilot"]
        self.index["split"] = "confirm"
        self.assertEqual(self.build()["recommendation"], "keep baseline")

    def test_cost_overrun_blocks_even_when_quality_is_met(self):
        self.index["contract"]["max_cost_ratio"] = 0.79
        data = self.build()
        self.assertEqual(data["quality"], "met")
        self.assertEqual(data["cost"], "exceeded")
        self.assertEqual(data["recommendation"], "revise")

    def test_report_distinguishes_opportunities_from_call_counts(self):
        self.index["cases"]["build"]["capability"] = "recover build"
        self.index["cases"]["build"]["incident"] = {
            "intervention": "user corrected the command",
        }
        value = result("candidate", cost="0.08")
        value["metrics"]["tool_calls"] = {"ask": 2, "read": 3}
        self.save("runs/build/candidate-1/result.json", value)
        data = self.build()
        self.assertEqual(data["resources"]["candidate"]["asks"], 2)
        self.assertEqual(data["pairs"][0]["capability"], "recover build")
        markdown = self.markdown()
        self.assertIn("recover build", markdown)
        self.assertIn("user corrected the command", markdown)
        self.assertIn("read: 3", markdown)

    def add_routing(self):
        self.index["contract"]["routing"] = {
            "max_miss_rate": 0,
            "max_false_load_rate": 0,
        }
        self.index["routing"] = [
            {"id": "yes", "query": "Repair builds", "should_load": True},
            {"id": "near", "query": "Explain builds", "should_load": False},
        ]
        for name in ("yes", "near"):
            for arm in ("baseline", "candidate"):
                self.save(
                    f"probes/{name}/{arm}-1/result.json", result(arm) | {"case": name}
                )

    def test_false_activation_vetoes_adoption_without_changing_task_scores(self):
        self.add_routing()
        self.index["split"] = "confirm"
        del self.index["contract"]["pilot"]
        data = self.build()
        self.assertEqual(data["quality"], "met")
        self.assertEqual(data["selection"], "blocked")
        self.assertEqual(data["recommendation"], "revise")
        self.assertIn("revise", self.markdown().splitlines()[0])
        self.assertEqual(data["cost_ratio"], 0.8)
        self.assertEqual(data["routing"]["candidate"]["recall"]["rate"], 1)
        self.assertEqual(data["routing"]["candidate"]["false_loads"]["rate"], 1)
        self.assertEqual(data["routing"]["baseline"]["recall"]["rate"], 0)
        self.assertIn("(probes/near/candidate-1/result.json)", self.markdown())

    def test_routing_limits_apply_to_misses_and_worker_exposure(self):
        self.add_routing()
        value = result("candidate")
        metrics = value["metrics"]
        metrics.update(loads=[], delivery={"timing": "never"})
        near = "probes/near/candidate-1/result.json"
        self.save(near, value | {"case": "near"})
        self.assertEqual(self.build()["selection"], "passed")
        self.save("probes/yes/candidate-1/result.json", value | {"case": "yes"})
        self.assertEqual(self.build()["selection"], "blocked")
        self.index["contract"]["routing"]["max_miss_rate"] = 1
        self.assertEqual(self.build()["selection"], "passed")
        metrics["workers"]["deliveries"] = {"child": "read"}
        self.save(near, value | {"case": "near"})
        self.assertEqual(self.build()["selection"], "blocked")

    def test_missing_positive_does_not_erase_a_known_false_load(self):
        self.add_routing()
        (self.out / "probes/yes/candidate-1/result.json").unlink()
        data = self.build()
        self.assertEqual(data["selection"], "blocked")
        self.assertEqual(data["recommendation"], "revise")
        self.assertIsNone(data["routing"]["candidate"]["recall"]["rate"])

    def test_missing_baseline_cannot_hide_a_candidate_violation(self):
        self.add_routing()
        (self.out / "probes/yes/baseline-1/result.json").unlink()
        data = self.build()
        self.assertEqual(data["selection"], "blocked")
        self.assertEqual(data["recommendation"], "revise")
        self.assertIn("incomplete", self.markdown())

    def test_invoked_delivery_cannot_establish_automatic_selection(self):
        self.add_routing()
        near = result("candidate") | {"case": "near"}
        near["metrics"].update(loads=[], delivery={"timing": "never"})
        self.save("probes/near/candidate-1/result.json", near)
        value = result("candidate")
        value["metrics"]["delivery"]["via"] = "invoked"
        self.save("probes/yes/candidate-1/result.json", value | {"case": "yes"})
        data = self.build()
        self.assertIsNone(data["routing"]["candidate"]["recall"]["rate"])
        self.assertEqual(data["selection"], "incomplete")
        self.assertEqual(data["recommendation"], "keep baseline")

    def test_invalid_probes_block_adoption_without_counting_a_miss(self):
        self.add_routing()
        value = result("candidate")
        value["metrics"].update(loads=[], delivery={"timing": "never"})
        self.save("probes/near/candidate-1/result.json", value | {"case": "near"})
        path = "probes/yes/baseline-1/result.json"
        (self.out / path).unlink()
        self.assertEqual(self.build()["selection"], "incomplete")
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
                self.assertEqual(data["selection"], "incomplete")
                self.assertEqual(data["recommendation"], "keep baseline")
                self.assertIsNone(data["routing"]["baseline"]["recall"]["rate"])
