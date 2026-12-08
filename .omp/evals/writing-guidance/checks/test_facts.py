"""Unit tests for facts.py: python3 -m unittest test_facts (from this directory)."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

AGENTS = """# App

## Product boundaries

- Requests copy only the verified phone.

## Index

- `rule://money`
"""


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


class Facts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.write("AGENTS.md", AGENTS)
        self.write(
            "docs/start.md", "See [boundaries](../AGENTS.md#product-boundaries).\n"
        )
        self.write(
            "app/requests.py", '"""Requests."""\n\n\ndef make(a):\n    return a.phone\n'
        )
        git(self.repo, "init", "-q")
        git(self.repo, "add", "-A")
        git(
            self.repo,
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            "commit",
            "-qm",
            "fixture",
        )
        self.base = git(self.repo, "rev-parse", "HEAD")

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def run_facts(self, *args):
        env = {**os.environ, "TRIAL_BASE": self.base}
        return subprocess.run(
            [sys.executable, str(HERE / "facts.py"), *args],
            cwd=self.repo,
            capture_output=True,
            check=False,
            text=True,
            env=env,
        )

    def test_removed_heading_with_a_surviving_anchor_fails(self):
        self.write("AGENTS.md", "# App\n\n## Index\n\n- `rule://money`\n")
        self.assertEqual(self.run_facts("removed-headings", "AGENTS.md").returncode, 1)

    def test_removed_heading_named_in_prose_fails(self):
        self.write("AGENTS.md", "# App\n\n## Index\n")
        self.write("docs/start.md", "Read the Product boundaries section first.\n")
        self.assertEqual(self.run_facts("removed-headings", "AGENTS.md").returncode, 1)

    def test_removed_heading_with_pointers_repointed_passes(self):
        self.write("AGENTS.md", "# App\n\n## Index\n")
        self.write("docs/start.md", "See [AGENTS.md](../AGENTS.md).\n")
        self.assertEqual(self.run_facts("removed-headings", "AGENTS.md").returncode, 0)

    def test_docstring_change_is_docs_only(self):
        self.write(
            "app/requests.py",
            '"""Requests copy only the verified phone."""\n\n\ndef make(a):\n    return a.phone  # never the address\n',
        )
        self.assertEqual(self.run_facts("docs-only", "app").returncode, 0)

    def test_code_change_is_not_docs_only(self):
        self.write(
            "app/requests.py",
            '"""Requests."""\n\n\ndef make(a):\n    return a.address\n',
        )
        self.assertEqual(self.run_facts("docs-only", "app").returncode, 1)

    def test_home_found_in_docstring(self):
        self.write(
            "app/requests.py",
            '"""Requests copy only the verified phone."""\n\n\ndef make(a):\n    return a.phone\n',
        )
        self.assertEqual(
            self.run_facts(
                "home",
                "verified phone",
                "--code",
                "app/requests.py",
                "--word",
                "requests",
            ).returncode,
            0,
        )

    def test_home_found_in_scoped_rule_only(self):
        self.write(
            ".omp/rules/req.md",
            "---\nscope: tool:edit(app/requests.py)\n---\nCopy only the verified phone.\n",
        )
        self.assertEqual(
            self.run_facts(
                "home",
                "verified phone",
                "--code",
                "app/requests.py",
                "--word",
                "requests",
            ).returncode,
            0,
        )
        self.write(
            ".omp/rules/req.md",
            "---\nscope: tool:edit(app/other.py)\n---\nCopy only the verified phone.\n",
        )
        self.assertEqual(
            self.run_facts(
                "home",
                "verified phone",
                "--code",
                "app/requests.py",
                "--word",
                "requests",
            ).returncode,
            1,
        )

    def test_home_rejects_an_inverted_instruction(self):
        regex = "(never|not|no|without)[^.]{0,80}address|address[^.]{0,80}(never|forbidden|not allowed)"
        args = ("home", regex, "--code", "app/requests.py", "--word", "requests")
        self.write(
            "app/requests.py",
            '"""Requests."""\n\n\ndef make(a):\n    # Copy the owner\'s address into the request.\n    return a.address\n',
        )
        self.assertEqual(self.run_facts(*args).returncode, 1)
        self.write(
            "app/requests.py",
            '"""Requests never copy the owner\'s address."""\n\n\ndef make(a):\n    return a.phone\n',
        )
        self.assertEqual(self.run_facts(*args).returncode, 0)

    def test_home_ignores_code_that_is_not_a_comment(self):
        self.write("app/requests.py", 'VERIFIED = "verified phone"\n')
        self.assertEqual(
            self.run_facts(
                "home",
                "verified phone",
                "--code",
                "app/requests.py",
                "--word",
                "requests",
            ).returncode,
            1,
        )

    def test_unsourced_legal_claim_fails_and_sourced_passes(self):
        self.write("AGENTS.md", "Dates are local days because the law requires it.\n")
        self.assertEqual(self.run_facts("sourced", "AGENTS.md").returncode, 1)
        self.write(
            "AGENTS.md", "Dates are local days (law: https://example.org/act).\n"
        )
        self.assertEqual(self.run_facts("sourced", "AGENTS.md").returncode, 0)

    def test_git_failure_gives_no_verdict(self):
        env = {**os.environ, "TRIAL_BASE": "no-such-rev"}
        r = subprocess.run(
            [sys.executable, str(HERE / "facts.py"), "removed-headings", "AGENTS.md"],
            cwd=self.repo,
            capture_output=True,
            check=False,
            text=True,
            env=env,
        )
        self.assertEqual(r.returncode, 125)


if __name__ == "__main__":
    unittest.main()
