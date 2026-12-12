import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import profiles

import bench

CLI = Path(bench.__file__)
MODEL = "amazon-bedrock/anthropic.claude-haiku-5-5"


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.spec = self.root / "suite" / "suite.json"
        self.spec.parent.mkdir()
        for name in ("good", "bad"):
            folder = self.spec.parent / name
            folder.mkdir()
            (folder / "answer").write_text(name, encoding="utf-8")
        case = {
            "id": "fix",
            "kind": "target",
            "family": "fix",
            "prompt": "Write the answer",
            "checks": [{"name": "correct", "run": "grep -qx good answer"}],
            "reference": {"overlay": "good"},
            "wrong": [{"overlay": "bad"}],
        }
        self.data = {
            "contract": {
                "behavior": "write the right answer",
                "min_effect": 0.1,
                "max_cost_ratio": 1.5,
            },
            "cases": [
                case,
                {**case, "id": "other", "kind": "control", "family": "other"},
            ],
        }
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.a = self.root / "a.json"
        self.b = self.root / "b.json"
        self.a.write_text('{"tools":["read"]}', encoding="utf-8")
        self.b.write_text('{"tools":["read","grep"]}', encoding="utf-8")
        self.args = [
            "--suite",
            str(self.spec),
            "--baseline",
            str(self.a),
            "--candidate",
            str(self.b),
        ]

    def cli(self, mode, *args):
        return subprocess.run(
            [sys.executable, str(CLI), mode, *self.args, *args],
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )

    def test_isolated_profile_and_delta(self):
        source = self.root / "skill"
        source.mkdir()
        (source / "SKILL.md").write_text(
            "---\nname: demo\ndescription: Check demo.\n---\n", encoding="utf-8"
        )
        self.b.write_text(
            '{"files":{"agent/skills/demo":"skill"},"tools":["read"]}', encoding="utf-8"
        )
        before = profiles.build(self.a, self.root / "old", "demo")
        after = profiles.build(self.b, self.root / "new", "demo")
        self.assertFalse(before.installed)
        self.assertTrue(after.installed)
        self.assertEqual(
            profiles.difference(before, after), ["+ agent/skills/demo/SKILL.md"]
        )
        (source / "SKILL.md").write_text("changed", encoding="utf-8")
        self.assertIn(
            "Check demo", (after.agent_dir / "skills/demo/SKILL.md").read_text()
        )

    def test_session_reader_is_code_but_a_session_store_is_private(self):
        source = self.root / "audit"
        source.mkdir()
        (source / "sessions.py").write_text("print('usage')", encoding="utf-8")
        self.a.write_text('{"files":{"agent/skills/audit":"audit"}}', encoding="utf-8")
        profile = profiles.build(self.a, self.root / "reader", "audit")
        self.assertIn("agent/skills/audit/sessions.py", profile.files)
        (source / "sessions").mkdir()
        with self.assertRaisesRegex(ValueError, "private"):
            profiles.build(self.a, self.root / "private", "audit")

    def test_no_traversal_overlap_or_secret_copy(self):
        (self.root / "auth.json").write_text("secret", encoding="utf-8")
        for n, files in enumerate(
            (
                {"agent/../../escape": "a.json"},
                {"agent/skills": "a.json", "agent/skills/x": "b.json"},
                {"agent/config.yml": "auth.json"},
            )
        ):
            self.a.write_text(json.dumps({"files": files}), encoding="utf-8")
            with self.subTest(files=files), self.assertRaises(ValueError):
                profiles.build(self.a, self.root / str(n), None)
        self.assertFalse((self.root / "escape").exists())

    def test_order_does_not_count_as_tool_change(self):
        self.a.write_text('{"tools":["grep","read"]}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "identical"):
            profiles.pair(self.a, self.b, self.root / "pair", None)

    @unittest.skipUnless(shutil.which("bwrap"), "requires bubblewrap")
    def test_offline_smoke_catches_vacuous_checks(self):
        result = self.cli("smoke")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("grep", result.stdout)
        (self.spec.parent / "bad/answer").write_text("good", encoding="utf-8")
        result = self.cli("smoke")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("wrong[1]", result.stderr + result.stdout)

    @unittest.skipUnless(shutil.which("bwrap") and shutil.which("omp"), "requires OMP")
    def test_free_plan_rejects_profile_drift_before_launch(self):
        out = self.root / "run"
        args = [
            "--model",
            MODEL,
            "--reps",
            "1",
            "--cap",
            "1",
            "--budget",
            "4",
            "--out",
            str(out),
        ]
        result = self.cli("compare", *args)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        receipt = result.stdout.split("Receipt: ")[1].strip()
        self.assertFalse(out.exists())
        self.b.write_text('{"tools":["read","glob"]}', encoding="utf-8")
        result = self.cli("compare", *args, "--approve", receipt)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("receipt", result.stderr.lower())
        self.assertFalse(out.exists())

    def test_unfunded_plan_cannot_start(self):
        result = self.cli(
            "compare",
            "--model",
            MODEL,
            "--cap",
            "1",
            "--budget",
            "3",
            "--reps",
            "1",
            "--out",
            str(self.root / "run"),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("budget", result.stderr.lower())
