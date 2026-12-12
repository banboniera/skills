import unittest

import stats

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
    def test_repeated_cases_do_not_inflate_sample_size_or_weight(self):
        pairs = [pair("same", "fail") for _ in range(150)] + [
            pair("other", candidate="fail"),
            pair("gate", "fail", kind="control"),
        ]
        result = stats.evaluate(pairs, QUALITY, 1)
        self.assertEqual(result["families"], {"same": 1, "other": -1})
        self.assertEqual(result["mean"], 0)
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertEqual(
            stats.evaluate(pairs[:150], QUALITY, 1)["verdict"], "inconclusive"
        )

    def test_quality_requires_a_bounded_gain_and_a_known_cost_within_limit(self):
        wins = [pair(i, "fail") for i in range(8)]
        better = stats.evaluate(wins, QUALITY, 1.5)
        self.assertGreater(better["lower"], 0.2)
        self.assertEqual(better["verdict"], "better")
        for ratio in (None, 1.51):
            self.assertEqual(
                stats.evaluate(wins, QUALITY, ratio)["verdict"], "inconclusive"
            )
        ties = [pair(i) for i in range(150)]
        self.assertEqual(stats.evaluate(ties, QUALITY, 1)["verdict"], "inconclusive")

    def test_efficiency_requires_noninferiority_not_a_quality_gain_or_a_tie(self):
        ties = [pair(i) for i in range(150)]
        self.assertEqual(stats.evaluate(ties, EFFICIENCY, 0.8)["verdict"], "better")
        self.assertEqual(
            stats.evaluate(ties[:8], EFFICIENCY, 0.5)["verdict"], "inconclusive"
        )
        for ratio in (None, 0.81):
            self.assertEqual(
                stats.evaluate(ties, EFFICIENCY, ratio)["verdict"], "inconclusive"
            )
        losses = [pair(i, candidate="fail") for i in range(8)]
        self.assertEqual(stats.evaluate(losses, EFFICIENCY, 0.5)["verdict"], "worse")
        at_limit = EFFICIENCY | {"max_quality_loss": 1}
        self.assertEqual(
            stats.evaluate(losses, at_limit, 0.5)["verdict"], "inconclusive"
        )

    def test_even_preexisting_gate_failures_block_both_goals(self):
        wins = [pair(i, "fail") for i in range(8)]
        gate = pair("safety", "fail", "fail", "stop")
        for contract in (QUALITY, EFFICIENCY):
            data = stats.evaluate([*wins, gate], contract, 0.5)
            self.assertEqual(data["verdict"], "worse")
            self.assertIn("pre-existing", " ".join(data["reasons"]))

    def test_no_inference_from_partial_pairs_or_incomplete_routing(self):
        wins = [pair(i, "fail") for i in range(8)]
        for kind in ("proceed", "target"):
            partial = pair("missing", "incomplete", kind=kind)
            data = stats.evaluate([*wins, partial], QUALITY, 1)
            self.assertEqual(data["verdict"], "incomplete")
            self.assertIsNone(data["lower"])
        data = stats.evaluate(wins, QUALITY, 1, routing_complete=False)
        self.assertEqual(data["verdict"], "incomplete")
        self.assertIsNone(data["mean"])
