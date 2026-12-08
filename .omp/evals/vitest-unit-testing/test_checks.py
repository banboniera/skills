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
    def test_every_fix_and_mutant_changes_the_sources_once(self):
        for name, spec in SPECS.items():
            with self.subTest(name):
                versions = checks.versions(spec)
                self.assertNotEqual(versions["shipped"], versions["correct"])
                mutants = {k: v for k, v in versions.items() if k not in ("shipped", "correct")}
                self.assertEqual(len(mutants), len(spec["mutants"]), "mutant slugs collide")
                for key, files in mutants.items():
                    self.assertNotEqual(files, versions["correct"], key)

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
    def test_tests_and_files_that_failed_to_run(self):
        project = Path("/work/app")
        report = {
            "testResults": [
                {
                    "name": "/work/app/src/a.test.ts",
                    "status": "failed",
                    "assertionResults": [
                        {"fullName": "a works", "status": "passed"},
                        {"fullName": "a breaks", "status": "failed"},
                    ],
                },
                {"name": "/work/app/src/b.test.ts", "status": "failed", "assertionResults": []},
            ]
        }
        self.assertEqual(
            checks.results_of(report, project),
            ({"src/a.test.ts > a works"}, {"src/a.test.ts > a breaks", "src/b.test.ts (file failed to run)"}),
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
                    "killed": {"cancel-submits": True, "due-date-dropped": False},
                }
            )
        )
        self.assertEqual(self.run_main("correct", "change")[0], 0)
        self.assertEqual(self.run_main("stale", "change")[0], 0)
        self.assertEqual(self.run_main("kill", "change", "cancel-submits")[0], 0)
        self.assertEqual(self.run_main("kill", "change", "due-date-dropped")[0], 1)

    def test_failing_or_stale_tests_fail(self):
        (self.root / "mutation.json").write_text(
            json.dumps({"passing": ["a"], "failing": ["b"], "output": "", "stale": ["b"], "killed": {}})
        )
        self.assertEqual(self.run_main("correct", "change")[0], 1)
        self.assertEqual(self.run_main("stale", "change")[0], 1)

    def test_unfinished_run_cannot_decide(self):
        (self.root / "mutation.started").touch()
        code, out = self.run_main("kill", "change", "cancel-submits")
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

    def test_test_edited_before_the_form_passes(self):
        test = call("edit", {"input": "[src/components/InvoiceForm.test.tsx#1A2B]\nPUT 1:\n+x"})
        form = call("write", {"path": "src/components/InvoiceForm.tsx", "content": "x"})
        self.assertEqual(self.verdict(test, form), 0)

    def test_form_edited_first_fails(self):
        form = call("edit", {"input": "[src/components/InvoiceForm.tsx#1A2B]\nPUT 1:\n+x"})
        test = call("write", {"path": "src/components/InvoiceForm.test.tsx", "content": "x"})
        self.assertEqual(self.verdict(form, test), 1)

    def test_form_never_edited_fails(self):
        self.assertEqual(self.verdict(call("write", {"path": "src/a.test.ts", "content": "x"})), 1)

    def test_cut_events_cannot_decide(self):
        self.assertEqual(self.verdict(call("write", {"path": "src/a.test.ts"}), '{"type": "tool_'), checks.UNDECIDED)

    def test_missing_events_cannot_decide(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(checks.main(["test-first", "change"]), checks.UNDECIDED)


class CountTestsTest(unittest.TestCase):
    def test_counts_tests_and_tables_in_test_files_only(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            (Path(tmp) / "src" / "utils").mkdir(parents=True)
            (Path(tmp) / "src" / "utils" / "a.test.ts").write_text(
                "it('a', () => {})\n  test('b', () => {})\nit.each([\n  [1],\n])('c %s', () => {})\ndescribe('d', () => {})\n"
            )
            (Path(tmp) / "src" / "utils" / "a.ts").write_text("it('not a test file', () => {})\n")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(checks.main(["count-tests", "3"]), 0)
                self.assertEqual(checks.main(["count-tests", "4"]), 1)


if __name__ == "__main__":
    unittest.main()
