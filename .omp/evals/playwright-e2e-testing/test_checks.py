"""Tests for checks.py and specs.py: run with `python3 -m unittest` in this directory."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest import mock

import checks
from specs import SPECS

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2] / "skills" / "testing-guidance" / "scripts"


def call(tool: str, args: dict) -> str:
    return json.dumps({"type": "tool_execution_start", "toolName": tool, "args": args})


class SpecsTest(unittest.TestCase):
    def test_every_fix_and_mutant_changes_the_page_once(self):
        for name, spec in SPECS.items():
            with self.subTest(name):
                versions = checks.pages(spec)
                self.assertNotEqual(versions["shipped"], versions["correct"])
                mutants = {k: v for k, v in versions.items() if k not in ("shipped", "correct")}
                self.assertEqual(len(mutants), len(spec["mutants"]), "mutant slugs collide")
                for key, source in mutants.items():
                    self.assertNotEqual(source, versions["correct"], key)

    def test_evals_json_has_one_kill_check_per_mutant(self):
        data = json.loads((HERE / "evals.json").read_text())
        for case in data["evals"]:
            kills = [(c["name"], c["run"].split()) for c in case["checks"] if " kill " in c["run"]]
            if not kills:
                continue
            with self.subTest(case["id"]):
                spec = kills[0][1][3]
                want = [(f"kills mutant: {label}", spec, checks.slug(label)) for label, *_ in SPECS[spec]["mutants"]]
                self.assertEqual([(name, run[3], run[4]) for name, run in kills], want)


class ReportTest(unittest.TestCase):
    def test_nested_titles_and_retries(self):
        report = {
            "suites": [
                {
                    "title": "a.spec.ts",
                    "file": "a.spec.ts",
                    "specs": [{"title": "top", "tests": [{"results": [{"status": "passed"}]}]}],
                    "suites": [
                        {
                            "title": "group",
                            "specs": [
                                {"title": "flaky", "tests": [{"results": [{"status": "failed"}, {"status": "passed"}]}]},
                                {"title": "skipped", "tests": [{"results": []}]},
                            ],
                        }
                    ],
                }
            ]
        }
        self.assertEqual(
            checks.results_of(report),
            {
                "a.spec.ts > top": True,
                "a.spec.ts > group > flaky": False,
                "a.spec.ts > group > skipped": False,
            },
        )


class MutationStoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "project").mkdir()

    def run_main(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with chdir(self.root / "project"), redirect_stdout(out):
            return checks.main(list(argv)), out.getvalue()

    def test_checks_read_the_stored_run(self):
        (self.root / "mutation.json").write_text(
            json.dumps(
                {
                    "passing": ["a"],
                    "failing": [],
                    "output": "",
                    "stale": [],
                    "killed": {"no-empty-state": True, "no-loading-state": False},
                }
            )
        )
        self.assertEqual(self.run_main("correct", "workshop")[0], 0)
        self.assertEqual(self.run_main("stale", "workshop")[0], 0)
        self.assertEqual(self.run_main("kill", "workshop", "no-empty-state")[0], 0)
        self.assertEqual(self.run_main("kill", "workshop", "no-loading-state")[0], 1)

    def test_failing_or_stale_specs_fail(self):
        (self.root / "mutation.json").write_text(
            json.dumps({"passing": ["a"], "failing": ["b"], "output": "", "stale": ["b"], "killed": {}})
        )
        self.assertEqual(self.run_main("correct", "workshop")[0], 1)
        self.assertEqual(self.run_main("stale", "workshop")[0], 1)

    def test_unfinished_run_cannot_decide(self):
        (self.root / "mutation.started").touch()
        code, out = self.run_main("kill", "workshop", "no-empty-state")
        self.assertEqual(code, checks.UNDECIDED)
        self.assertIn("did not finish", out)


class TestFirstTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name)
        env = {"PI_CONFIG_FILES": str(self.run_dir / "overlay.json"), "TRIAL_SCRIPTS": str(SCRIPTS)}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: sys.path.remove(str(SCRIPTS)) if str(SCRIPTS) in sys.path else None)

    def verdict(self, *lines: str) -> int:
        (self.run_dir / "events.jsonl").write_text("\n".join(lines) + "\n")
        with redirect_stdout(io.StringIO()):
            return checks.main(["test-first", "change"])

    def test_spec_edited_before_the_page_passes(self):
        spec = call("edit", {"input": "[e2e/orders.spec.ts#1A2B]\nPUT 1:\n+x"})
        page = call("write", {"path": "src/pages/orders.js", "content": "x"})
        self.assertEqual(self.verdict(spec, page), 0)

    def test_page_edited_first_fails(self):
        page = call("edit", {"input": "[src/pages/orders.js#1A2B]\nPUT 1:\n+x"})
        spec = call("write", {"path": "e2e/search.spec.ts", "content": "x"})
        self.assertEqual(self.verdict(page, spec), 1)

    def test_page_never_edited_fails(self):
        self.assertEqual(self.verdict(call("write", {"path": "e2e/a.spec.ts", "content": "x"})), 1)

    def test_cut_events_cannot_decide(self):
        self.assertEqual(self.verdict(call("write", {"path": "e2e/a.spec.ts"}), '{"type": "tool_'), checks.UNDECIDED)

    def test_missing_events_cannot_decide(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(checks.main(["test-first", "change"]), checks.UNDECIDED)


class CountTestsTest(unittest.TestCase):
    def test_counts_tests_in_every_spec(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            (Path(tmp) / "e2e" / "nested").mkdir(parents=True)
            (Path(tmp) / "e2e" / "a.spec.ts").write_text("test('a', () => {})\n  test('b', () => {})\ntest.describe('c', () => {})\n")
            (Path(tmp) / "e2e" / "nested" / "b.spec.ts").write_text("test('d', () => {})\n")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(checks.main(["count-tests", "3"]), 0)
                self.assertEqual(checks.main(["count-tests", "4"]), 1)


if __name__ == "__main__":
    unittest.main()
