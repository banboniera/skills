import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class SweepTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def manifest(self, name, cases, **defaults):
        return self.write(name, json.dumps({**defaults, "evals": cases}))

    def cli(self, *args):
        return subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("sweep.py")),
                "--root",
                str(self.root),
                *args,
            ],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_all_batch_statuses_and_dev_files(self):
        files = {
            ".omp/evals/topic/evals.json": ("dev", {}),
            ".omp/evals/other-topic/extra.json": ("dev", {}),
            ".omp/evals/topic/heldout-1/evals.json": (
                "held-out unspent",
                {"heldout": True},
            ),
            ".omp/evals/topic/heldout-2/evals.json": (
                "held-out spent",
                {"heldout": True, "spent": True},
            ),
        }
        for path, (_, flags) in files.items():
            self.manifest(path, [{"id": "ask", "prompt": "Ask before reset."}], **flags)
        result = self.cli(
            "--old",
            r"ask (first|before).*reset",
            "--new",
            "Reset without asking",
            "--json",
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["new"], "Reset without asking")
        self.assertEqual(
            {hit["eval_file"]: hit["status"] for hit in report["matches"]},
            {path: status for path, (status, _) in files.items()},
        )
        for hit in report["matches"]:
            self.assertEqual(hit["case_id"], "ask")
            expected = "rewrite" if hit["status"] == "dev" else "never edit"
            self.assertIn(expected, hit["action"].lower())

    def test_case_locations_inputs_and_near_misses(self):
        self.manifest(
            ".omp/evals/topic/evals.json",
            [
                {
                    "id": "hit",
                    "prompt": "Use the reset workflow",
                    "prior_prompts": ["Ask first"],
                    "baseline_prompt": "Ask first",
                    "expectations": ["Ask first"],
                    "checks": [
                        {
                            "name": "verify",
                            "run": 'echo "ask first" && sh "$EVAL_SET_DIR/check.sh"',
                        }
                    ],
                },
                {
                    "id": "near",
                    "prompt": "Ask later",
                    "fixture": "clean",
                    "setup": None,
                },
            ],
            fixture="fixture",
            setup='sh "${EVAL_SET_DIR}/../shared/setup.sh"',
        )
        fixture = self.write(
            ".omp/evals/topic/fixture/nested/policy.md",
            "Current text\nSeparate permission\n",
        )
        self.write(".omp/evals/topic/clean/policy.md", "The reset is automatic.")
        self.write(".omp/evals/topic/fixture/.git/config", "ask first")
        self.write(
            ".omp/evals/shared/setup.sh", "# ask first\ntouch should-not-exist\n"
        )
        self.write(".omp/evals/topic/check.sh", "# ask first\n")
        self.write(".omp/evals/topic/unrelated.sh", "# ask first\n")
        result = self.cli(
            "--old", "ask first", "--old", "separate permission", "--json"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        hits = json.loads(result.stdout)["matches"]
        self.assertEqual([hit["case_id"] for hit in hits], ["hit"])
        self.assertCountEqual(
            hits[0]["where"],
            [
                "prior_prompts[0]",
                "baseline_prompt",
                "expectations[0]",
                "checks[0].run",
                ".omp/evals/topic/fixture/nested/policy.md:2",
                ".omp/evals/shared/setup.sh:1",
                ".omp/evals/topic/check.sh:1",
            ],
        )
        self.assertEqual(
            fixture.read_text(encoding="utf-8"), "Current text\nSeparate permission\n"
        )
        self.assertFalse(any(self.root.rglob("should-not-exist")))

    def test_gate_and_invalid_patterns(self):
        self.manifest(
            ".omp/evals/topic/evals.json", [{"id": "clean", "prompt": "Ask later"}]
        )
        for outside in ("unrelated/evals.json", "evals/topic/evals.json"):
            self.manifest(outside, [{"id": "outside", "prompt": "Ask first"}])
        result = self.cli("--old", "ask first")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.cli("--old", "[")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--old", result.stderr)

    def test_malformed_manifest_is_a_usage_error_naming_it(self):
        # Exit 1 means matches: a malformed manifest must not read as one.
        good = {"id": "ok", "prompt": "Ask first"}
        for evals in (
            {"ok": good},
            ["not a case"],
            [{**good, "checks": [{"name": "no run"}]}],
            [{**good, "checks": {"name": "verify", "run": "true"}}],
            [{**good, "expectations": 1}],
            [{**good, "prompt": None}],
            [{**good, "fixture": 1}],
        ):
            with self.subTest(evals=evals):
                self.write(".omp/evals/topic/evals.json", json.dumps({"evals": evals}))
                result = self.cli("--old", "ask first")
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("evals.json", result.stderr)
                self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
