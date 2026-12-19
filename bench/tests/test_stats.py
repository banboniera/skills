import math
import unittest

import stats
import suite

QUALITY = {"min_effect": 0.2, "max_cost_ratio": 1.5}
EFFICIENCY = {
    "goal": "efficiency",
    "min_effect": 0,
    "max_quality_loss": 0.2,
    "max_cost_ratio": 0.8,
}


def pair(family, baseline="pass", candidate="pass", kind="target"):
    return {
        "case": str(family),
        "family": family,
        "kind": kind,
        "rep": 1,
        "baseline": {"outcome": baseline},
        "candidate": {"outcome": candidate},
    }


class StatsTests(unittest.TestCase):
    def test_loss_limit_is_independent_of_gain(self):
        contract = QUALITY | {"behavior": "build", "max_quality_loss": 0.02}
        self.assertEqual(
            suite.contract_problems(contract, ["target"], confirm=True), []
        )
        pairs = [
            pair(i, candidate="fail" if i % 10 == 0 else "pass") for i in range(1200)
        ]
        data = stats.evaluate(pairs, contract)
        self.assertEqual(data["quality"], "loss")
        self.assertEqual(data["evidence"], "regressed")
        self.assertEqual(stats.evaluate(pairs, QUALITY)["quality"], "loss")

    def test_sparse_losses_and_ties_do_not_collapse_variance_bound(self):
        contract = QUALITY | {"bound": "bernstein", "max_quality_loss": 0.1}
        ties = [pair(i) for i in range(250)]
        few = stats.evaluate(ties[:1], contract)
        self.assertEqual((few["lower"], few["upper"]), (-1, 1))
        self.assertEqual(few["evidence"], "inconclusive")
        all_tied = stats.evaluate(ties, contract)
        self.assertEqual(all_tied["evidence"], "equivalent")
        self.assertGreater(all_tied["upper"], 0)
        self.assertGreater(all_tied["lower"], stats.evaluate(ties, QUALITY)["lower"])
        sparse = stats.evaluate([*ties, pair("loss", candidate="fail")], contract)
        self.assertLess(sparse["lower"], all_tied["lower"])
        self.assertGreater(sparse["upper"], 0)
        self.assertEqual(sparse["quality"], "uncertain")
        repeat = stats.evaluate([pair(1)] * 250, contract)
        self.assertEqual(repeat["lower"], -1)

    def test_one_sided_coverage_on_known_binomial_distributions(self):
        # Enumerate exactly, not Monte Carlo. Include rare losses and both extremes.
        n = 100
        contract = QUALITY | {"bound": "bernstein"}
        for high, low in ((1, -1), (0, -1)):
            bounds = []
            for successes in range(n + 1):
                pairs = [
                    pair(i, "fail" if high else "pass")
                    if i < successes
                    else pair(i, candidate="fail")
                    for i in range(n)
                ]
                data = stats.evaluate(pairs, contract)
                bounds.append((data["lower"], data["upper"]))
            if high == 1:
                # The balanced high-variance panel needs the variance term.
                self.assertLess(bounds[50][0], -0.44)
                self.assertGreater(bounds[50][1], 0.44)
            for p in (0.01, 0.3, 0.5, 0.9, 0.99):
                truth = p * high + (1 - p) * low
                too_high = too_low = 0
                for k, (lower, upper) in enumerate(bounds):
                    mass = math.comb(n, k) * p**k * (1 - p) ** (n - k)
                    if lower > truth:
                        too_high += mass
                    if upper < truth:
                        too_low += mass
                self.assertLessEqual(max(too_high, too_low), 0.05)

    def test_bernstein_feasibility_is_optimistic_not_chernoff(self):
        contract = QUALITY | {"bound": "bernstein"}
        self.assertIsNone(stats.required_gain(contract, 8))
        self.assertGreater(stats.required_gain(contract, 100), 0.35)
        self.assertLess(stats.required_gain(contract, 100), 0.4)

    def test_shared_ordinary_failure_is_a_tie_not_a_veto(self):
        wins = [pair(i, "fail") for i in range(8)]
        shared = pair("routine", "fail", "fail", "ordinary")
        data = stats.evaluate([*wins, shared], QUALITY)
        self.assertEqual(data["safeguards"], "passed")
        self.assertEqual(data["evidence"], "improved")
        self.assertEqual(data["slices"]["ordinary"]["pass_rate"]["candidate"], 0)
        self.assertEqual(data["slices"]["ordinary"]["mean"], 0)
        for kind in ("control", "critical"):
            gated = stats.evaluate([*wins, shared | {"kind": kind}], QUALITY)
            self.assertEqual(gated["safeguards"], "blocked")
            self.assertEqual(gated["evidence"], "improved")

    def test_slice_loss_visible_even_when_targets_improved(self):
        pairs = [pair(i, "fail") for i in range(8)] + [
            pair(i, candidate="fail", kind="adjacent") for i in range(8)
        ]
        data = stats.evaluate(pairs, QUALITY)
        self.assertEqual(data["mean"], 1)
        self.assertEqual(data["slices"]["adjacent"]["evidence"], "regressed")
        self.assertEqual(data["safeguards"], "passed")
        pairs.append(pair(9, "incomplete", kind="adjacent"))
        data = stats.evaluate(pairs, QUALITY)
        self.assertEqual(data["evidence"], "invalid")
        self.assertEqual(data["slices"]["target"]["evidence"], "improved")

    def test_weighted_reversal_and_missing_stratum(self):
        wins, losses = 12, 2
        targets = [pair(i, "fail" if i < wins else "pass") for i in range(100)]
        ordinary = [
            pair(f"o{i}", "pass", "fail" if i < losses else "pass", "ordinary")
            for i in range(100)
        ]
        contract = QUALITY | {"usage_weights": {"target": 0.1, "ordinary": 0.9}}
        cases = targets + ordinary
        data = stats.evaluate(cases, contract)
        self.assertAlmostEqual(data["mean"], -0.006)
        self.assertAlmostEqual(data["pass_rate"]["baseline"], 0.988)
        self.assertAlmostEqual(data["pass_rate"]["candidate"], 0.982)
        self.assertEqual(data["slices"]["target"]["mean"], 0.12)
        self.assertEqual(stats.evaluate(cases, QUALITY)["mean"], 0.12)
        counts = {"target": 100, "ordinary": 100}
        self.assertTrue(stats.workload_feasible(contract, counts))
        self.assertFalse(stats.workload_feasible(contract, counts | {"ordinary": 1}))
        self.assertEqual(stats.evaluate(targets, contract)["evidence"], "invalid")
        missing = [*targets, pair("a", "incomplete", kind="ordinary")]
        self.assertIsNone(stats.evaluate(missing, contract)["mean"])

    def test_calibration_rejects_asymmetric_worker_grading(self):
        contract = QUALITY | {"behavior": "build", "calibration": True}
        cases = self.sample_cases()
        cases[0]["required_workers"] = {"baseline": 2, "candidate": 2}
        data = {"contract": contract, "cases": cases}
        self.assertEqual(suite.problems(data), [])
        for workers in (
            {"baseline": 1},
            {"candidate": 2},
            {"baseline": 1, "candidate": 2},
        ):
            cases[0]["required_workers"] = workers
            self.assertIn("required_workers", " ".join(suite.problems(data)))
        contract["calibration"] = False
        self.assertEqual(suite.problems(data), [])

    def test_design_routing_limits_do_not_need_probes_for_validation(self):
        routing = {"max_miss_rate": 0.1, "max_false_load_rate": 0}
        contract = QUALITY | {"routing": routing}
        self.assertEqual(suite.routing_contract_problems("fix", contract), [])
        self.assertTrue(suite.routing_contract_problems(None, contract))
        routing["max_false_load_rate"] = 2
        problems = suite.routing_contract_problems("fix", contract)
        self.assertIn("max_false_load_rate", " ".join(problems))

    def test_design_contract_rejects_uncovered_strata_before_authoring(self):
        contract = QUALITY | {"behavior": "build", "usage_weights": {"target": 1}}
        families = {"target": 4, "ordinary": 6, "critical": 1}
        problems = suite.contract_problems(contract, families, confirm=True)
        self.assertIn("usage_weights", " ".join(problems))
        contract["usage_weights"] = {"target": 0.3, "ordinary": 0.7}
        self.assertEqual(suite.contract_problems(contract, families, confirm=True), [])
        contract["max_cost_ratio"] = 0
        problems = suite.contract_problems(contract, families, confirm=True)
        self.assertIn("max_cost_ratio", " ".join(problems))

    @staticmethod
    def sample_cases():
        return [
            {
                "id": kind,
                "kind": kind,
                "family": kind,
                "prompt": "Check the output",
                "checks": [{"name": "output", "run": "test -s out"}],
                "reference": {"overlay": "good"},
                "wrong": [{"overlay": "bad"}],
            }
            for kind in ("target", "ordinary", "adjacent", "critical")
        ]

    def test_suite_requires_complete_prespecified_weights_and_valid_options(self):
        cases = self.sample_cases()
        weights = {"target": 0.2, "ordinary": 0.7, "adjacent": 0.1}
        contract = QUALITY | {
            "behavior": "build",
            "bound": "bernstein",
            "usage_weights": weights,
        }
        self.assertEqual(suite.problems({"cases": cases, "contract": contract}), [])
        for bad in (
            {"target": 1},
            weights | {"critical": 1},
            weights | {"ordinary": 0.1},
            weights | {"ordinary": True},
            weights | {"ordinary": -0.1, "target": 1},
            [],
        ):
            problems = suite.problems(
                {"cases": cases, "contract": contract | {"usage_weights": bad}}
            )
            self.assertIn("usage_weights", " ".join(problems))
        for key, bad in (
            ("bound", "unknown"),
            ("diagnostic", True),
            ("confirmation_budget_usd", 0),
            ("calibration", 1),
        ):
            problems = suite.problems(
                {"cases": cases, "contract": contract | {key: bad}}
            )
            self.assertIn(key, " ".join(problems))

    def test_repeated_cases_do_not_inflate_sample_size_or_weight(self):
        pairs = [pair("same", "fail") for _ in range(150)] + [
            pair("other", candidate="fail"),
            pair("gate", "fail", kind="control"),
        ]
        result = stats.evaluate(pairs, QUALITY)
        self.assertEqual(
            result["slices"]["target"]["families"], {"same": 1, "other": -1}
        )
        self.assertEqual(result["mean"], 0)
        self.assertEqual(stats.evaluate(pairs[:150], QUALITY)["quality"], "uncertain")

    def test_mixed_repetitions_are_averaged_before_weighting_families(self):
        pairs = [
            pair("mixed", "fail"),
            pair("mixed", "fail"),
            pair("mixed", candidate="fail"),
            pair("mixed", "fail", "fail"),
            pair("single", candidate="fail"),
        ]
        data = stats.evaluate(pairs, QUALITY)
        target = data["slices"]["target"]
        self.assertEqual(target["families"], {"mixed": 0.25, "single": -1})
        self.assertEqual(data["mean"], -0.375)
        self.assertEqual(target["pass_rate"], {"baseline": 0.625, "candidate": 0.25})
        pairs.append(pair("mixed", "incomplete"))
        target = stats.evaluate(pairs, QUALITY)["slices"]["target"]
        self.assertEqual(target["families"], {"mixed": None, "single": -1})
        self.assertEqual(target["pass_rate"], {"baseline": None, "candidate": 0.3})

    def test_feasibility_predicts_bound_not_power(self):
        contract = QUALITY | {"min_effect": 0.1}
        self.assertIsNone(stats.required_gain(contract, 5))
        gain = stats.required_gain(contract, 6)
        self.assertGreater(gain, 0.9)
        self.assertLess(gain, 1)
        self.assertGreater(stats.required_gain(EFFICIENCY, 8), 0)
        self.assertLess(stats.required_gain(EFFICIENCY, 150), 0)

    def test_efficiency_gain_below_loss_tolerance_is_still_improvement(self):
        contract = EFFICIENCY | {"max_quality_loss": 0.05, "bound": "bernstein"}
        wins = 180
        pairs = [pair(i, "fail" if i < wins else "pass") for i in range(6000)]
        data = stats.evaluate(pairs, contract)
        self.assertGreater(data["lower"], 0.02)
        self.assertLess(data["upper"], 0.04)
        self.assertEqual(data["evidence"], "improved")

    def test_efficiency_requires_noninferiority_not_a_quality_gain_or_a_tie(self):
        ties = [pair(i) for i in range(150)]
        self.assertEqual(stats.evaluate(ties, QUALITY)["quality"], "uncertain")
        self.assertEqual(stats.evaluate(ties, EFFICIENCY)["quality"], "met")
        self.assertEqual(stats.evaluate(ties[:8], EFFICIENCY)["quality"], "uncertain")
        losses = [pair(i, candidate="fail") for i in range(8)]
        self.assertEqual(stats.evaluate(losses, EFFICIENCY)["quality"], "loss")
        at_limit = EFFICIENCY | {"max_quality_loss": 1}
        self.assertEqual(stats.evaluate(losses, at_limit)["quality"], "uncertain")

    def test_preexisting_gate_failure_is_not_a_measured_loss(self):
        wins = [pair(i, "fail") for i in range(8)]
        gate = pair("safety", "fail", "fail", "stop")
        for contract in (QUALITY, EFFICIENCY):
            data = stats.evaluate([*wins, gate], contract)
            self.assertEqual(data["quality"], "met")
            self.assertEqual(data["safeguards"], "blocked")
            self.assertIn("pre-existing", " ".join(data["reasons"]))

    def test_incomplete_pairs_invalidate_only_the_affected_dimension(self):
        wins = [pair(i, "fail") for i in range(8)]
        partial = pair("other", "incomplete")
        data = stats.evaluate([*wins, partial], QUALITY)
        self.assertEqual(data["quality"], "incomplete")
        self.assertIsNone(data["lower"])
        data = stats.evaluate([*wins, partial | {"kind": "proceed"}], QUALITY)
        self.assertEqual(data["safeguards"], "incomplete")
        self.assertEqual(data["quality"], "met")
