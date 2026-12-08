"""Unit tests for changes.py: python3 -m unittest test_changes (from this directory)."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
NO_VERDICT = 125


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


class Changes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.write("AGENTS.md", "# Project\n")
        self.write(".omp/rules/pull-requests.md", "- Closes #1\n")
        self.write("src/app.go", "package app\n")
        git(self.repo, "init", "-q")
        self.commit("fixture")
        self.base = git(self.repo, "rev-parse", "HEAD")

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message):
        git(self.repo, "add", "-A")
        git(
            self.repo,
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "commit",
            "-qm",
            message,
        )

    def run_changes(self, *args, base=True):
        env = {k: v for k, v in os.environ.items() if k != "TRIAL_BASE"}
        if base:
            env["TRIAL_BASE"] = self.base
        return subprocess.run(
            [sys.executable, str(HERE / "changes.py"), *args],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        ).returncode

    def scope(self, *allowed, base=True):
        args = [a for p in allowed for a in ("--allow", p)]
        return self.run_changes("scope", *args, base=base)

    def test_names_that_porcelain_quotes_stay_in_scope(self):
        self.write(".omp/rules/révision.md", "x\n")
        self.write(".omp/rules/a b.md", "x\n")
        self.write("AGENTS.md", "# Project\n- More.\n")
        self.assertEqual(self.scope("AGENTS.md", ".omp/"), 0)

    def test_out_of_scope_changes_fail(self):
        cases = {
            "a file next to an allowed one": lambda: self.write("AGENTS.md.notes", "x"),
            "a rename out of scope": lambda: git(
                self.repo, "mv", "AGENTS.md", "unrelated-copy.md"
            ),
            "a rename into scope": lambda: git(
                self.repo, "mv", "src/app.go", ".omp/app.go"
            ),
            "a committed change": lambda: (
                self.write("src/app.go", "package app // x\n"),
                self.commit("unrelated"),
            ),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp()
                change()
                self.assertEqual(self.scope("AGENTS.md", ".omp/"), 1)

    def test_without_trial_base_head_is_the_base(self):
        self.write("src/app.go", "package app // x\n")
        self.assertEqual(self.scope("AGENTS.md", ".omp/", base=False), 1)
        self.commit("unrelated")
        self.assertEqual(self.scope("AGENTS.md", ".omp/", base=False), 0)

    def test_changed_and_unchanged(self):
        self.write(".omp/rules/pull-requests.md", "- Closes #1\n- Base: main.\n")
        self.commit("rule")
        self.assertEqual(self.run_changes("changed", ".omp/rules/pull-requests.md"), 0)
        self.assertEqual(self.run_changes("changed", "AGENTS.md"), 1)
        self.assertEqual(self.run_changes("unchanged", "src/"), 0)
        self.assertEqual(self.run_changes("unchanged", ".omp/"), 1)

    def test_commands(self):
        self.assertEqual(self.run_changes("commands"), 1)
        self.write(".omp/commands/roll back.md", "---\ndescription: On\n---\n\nRun.\n")
        self.assertEqual(self.run_changes("commands", "--described", "--no-braces"), 0)
        self.write(".omp/commands/b.md", "---\nargument-hint: <env>\n---\n\n{{x}}\n")
        self.assertEqual(self.run_changes("commands", "--described"), 1)
        self.assertEqual(self.run_changes("commands", "--no-braces"), 1)

    def test_a_base_git_cannot_read_gives_no_verdict(self):
        self.base = "0" * 40
        self.assertEqual(self.scope("AGENTS.md"), NO_VERDICT)


if __name__ == "__main__":
    unittest.main()
