import tempfile
import unittest
from pathlib import Path

import profiles
import suite


class CalibrationTests(unittest.TestCase):
    def test_noise_cannot_confirm_or_authorize_a_pilot(self):
        contract = {
            "behavior": "Measure repeatability",
            "calibration": True,
            "min_effect": 0,
            "max_cost_ratio": 1,
        }
        case = {
            "family": "fix",
            "kind": "target",
            "id": "fix",
            "prompt": "Correct the total",
            "checks": [{"name": "total", "run": "test -f total"}],
            "reference": {"overlay": "good"},
            "wrong": [{"overlay": "bad"}],
            "source": "local",
            "origin": "arithmetic",
            "author": {"agent": "owner", "model": "human"},
        }
        cases = [
            case,
            {**case, "id": "gate", "kind": "control", "family": "other"},
        ]
        data = {"contract": contract, "cases": cases}
        self.assertEqual(suite.problems(data), [])
        self.assertTrue(suite.problems({**data, "confirm": True}))
        pilot = {**contract, "pilot": "Stop on regression"}
        self.assertTrue(suite.problems({**data, "contract": pilot}))

    def test_empty_directory_is_a_real_environment_difference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "empty").mkdir()
            a, b = root / "a.json", root / "b.json"
            a.write_text("{}")
            b.write_text('{"files":{"project/build":"empty"}}')
            with self.assertRaisesRegex(ValueError, "identical"):
                profiles.pair(a, b, root / "noise", None, calibration=True)

    def test_only_calibration_accepts_identical_materialized_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root / "a.json", root / "b.json"
            a.write_text('{"tools":["read","grep"]}')
            b.write_text('{"tools":["grep","read"]}')
            with self.assertRaisesRegex(ValueError, "identical"):
                profiles.pair(a, b, root / "experiment", None)
            pair = profiles.pair(a, b, root / "noise", None, calibration=True)
            self.assertNotEqual(pair["baseline"].project, pair["candidate"].project)
            b.write_text('{"tools":["read"]}')
            with self.assertRaisesRegex(ValueError, "identical"):
                profiles.pair(a, b, root / "different", None, calibration=True)
