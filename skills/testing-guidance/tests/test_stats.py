import unittest

import stats


def verdict(deltas, **changes):
    settings = {
        "deltas": dict(enumerate(deltas)),
        "gates": {"ordinary": "pass"},
        "base_gates": {"ordinary": "pass"},
        "cost_ratio": 1.0,
        "contract": {"min_effect": 0.2, "max_cost_ratio": 1.5},
        "base_kind": "without",
        "complete": True,
    }
    return stats.verdict(stats.Evidence(**(settings | changes)))


class StatsTests(unittest.TestCase):
    def test_family_deltas_weight_cases_equally_and_omit_gates(self):
        cases = {
            "short": {"kind": "target", "family": "main"},
            "long": {"kind": "target", "family": "main"},
            "gate": {"kind": "control", "family": "other"},
        }
        outcomes = {
            ("short", "with"): ["pass"],
            ("short", "without"): ["fail"],
            ("long", "with"): ["pass", "pass", "fail", "fail"],
            ("long", "without"): ["pass", "pass", "pass", "fail"],
        }
        self.assertEqual(
            stats.family_deltas(cases, outcomes, "with", "without"), {"main": 0.375}
        )

    def test_mathematically_tied_family_does_not_become_a_loss(self):
        cases = {
            case: {"kind": "target", "family": "tied"}
            for case in ("third", "sixth", "half")
        }
        outcomes = {
            ("third", "with"): ["pass"] + ["fail"] * 2,
            ("third", "without"): ["fail"] * 3,
            ("sixth", "with"): ["pass"] + ["fail"] * 5,
            ("sixth", "without"): ["fail"] * 6,
            ("half", "with"): ["fail"] * 2,
            ("half", "without"): ["pass", "fail"],
        }
        self.assertEqual(
            stats.family_deltas(cases, outcomes, "with", "without"), {"tied": 0.0}
        )

    def test_incomplete_family_makes_verdict_incomplete(self):
        cases = {"target": {"kind": "target", "family": "fragile"}}
        for base in ([], ["incomplete", "fail"], ["fail"]):
            with self.subTest(base=base):
                outcomes = {
                    ("target", "with"): ["pass", "pass"],
                    ("target", "without"): base,
                }
                deltas = stats.family_deltas(cases, outcomes, "with", "without")
                self.assertEqual(deltas, {"fragile": None})
                result = verdict([1.0] * 5 + list(deltas.values()))
                self.assertEqual(result["verdict"], "incomplete")
                self.assertIsNone(result["mean"])
                self.assertIsNone(result["lower"])

    def test_gate_failure_is_worse_even_with_gains(self):
        result = verdict(
            [1.0] * 5, gates={"ordinary": "fail"}, base_gates={"ordinary": "fail"}
        )
        self.assertEqual(result["verdict"], "worse")
        self.assertTrue(any("pre-existing" in reason for reason in result["reasons"]))

    def test_incomplete_base_gate_blocks_verdict(self):
        result = verdict([1.0] * 5, base_gates={"ordinary": "incomplete"})
        self.assertEqual(result["verdict"], "incomplete")

    def test_regression_needs_evidence_for_material_mean_loss(self):
        self.assertEqual(verdict([-0.25] * 5)["verdict"], "inconclusive")
        self.assertEqual(verdict([-1.0] * 8)["verdict"], "worse")

    def test_better_needs_min_effect_and_cost(self):
        scenarios = (
            ([1.0] * 8, 1.5, "better"),
            ([0.125] * 8, 1.0, "inconclusive"),
            ([1.0] * 8, 1.51, "inconclusive"),
            ([1.0] * 8, None, "inconclusive"),
        )
        for deltas, ratio, expected in scenarios:
            with self.subTest(deltas=deltas, ratio=ratio):
                self.assertEqual(verdict(deltas, cost_ratio=ratio)["verdict"], expected)

    def test_rare_hidden_loss_scenario_is_not_better(self):
        result = verdict([0.21] * 8)
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertLess(result["lower"], 0.2)

    def test_many_small_gains_and_ties_do_not_clear_the_margin(self):
        result = verdict([0.4] * 82 + [0.0] * 62)
        self.assertGreater(result["mean"], 0.2)
        self.assertEqual(result["verdict"], "inconclusive")

    def test_eight_full_wins_are_better(self):
        result = verdict([1.0] * 8)
        self.assertEqual(result["verdict"], "better")
        self.assertGreater(result["lower"], 0.2)

    def test_one_family_does_not_certify_an_improvement(self):
        result = verdict([1.0])
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertLess(result["lower"], 0.2)

    def test_not_needed_only_against_without(self):
        self.assertEqual(verdict([0.0] * 150)["verdict"], "not needed")
        self.assertEqual(
            verdict([0.0] * 150, base_kind="old")["verdict"], "inconclusive"
        )
        self.assertEqual(
            verdict([0.0] * 150, base_gates={"ordinary": "fail"})["verdict"],
            "inconclusive",
        )

    def test_small_all_tie_sample_is_inconclusive(self):
        result = verdict([0.0] * 3)
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertEqual(result["ties"], 3)
        self.assertGreater(result["upper"], 0.2)
