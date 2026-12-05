"""Tests for evalfile.py."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import common
import evalfile
import workspace
from common import git
from test_support import write


class CaseSpec(unittest.TestCase):
    def spec(self, case: dict, eval_set: Path) -> dict:
        """A new invocation's spec: the hashes are cached per invocation."""
        for cached in (
            evalfile.fixture_id,
            evalfile.eval_set_id,
            evalfile.trial_scripts_id,
        ):
            cached.cache_clear()
            self.addCleanup(cached.cache_clear)
        return evalfile.case_spec(case, eval_set)

    def test_the_spec_follows_everything_the_trial_copy_starts_from(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            seed = write(root / "fixture/seed", "one")
            script = write(root / "prepare.sh", "true\n")
            case = {
                "fixture": "fixture",
                "setup": 'sh "$EVAL_SET_DIR/prepare.sh"',
                "env": {},
            }
            before = self.spec(case, root)
            write(root / "fixture/.git/HEAD", "prepare_work leaves .git out")
            self.assertEqual(self.spec(case, root), before)
            for change in (
                lambda: seed.write_text("two"),
                lambda: seed.chmod(0o755),
                (root / "fixture/empty").mkdir,
                lambda: write(root / "fixture/__pycache__/seed.pyc", "copied too"),
                lambda: script.write_text("false\n"),
            ):
                change()
                after = self.spec(case, root)
                self.assertNotEqual(after, before)
                before = after
            repo = write(root / "repo/file", "v1").parent
            git(repo, "init", "-q")
            first = workspace.commit_all(repo, "one")
            write(repo / "file", "v2")
            workspace.commit_all(repo, "two")
            self.assertEqual(
                evalfile.case_spec(
                    {"repo": str(repo), "rev": "HEAD~1", "env": {}}, root
                )["source"],
                first,
            )

    def test_setup_scripts_count_as_the_shell_names_them(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            spaced = write(root / "set up.sh", "true\n")
            braced = write(root / "prep.sh", "true\n")
            for setup, script in (
                ('sh "$EVAL_SET_DIR/set up.sh"', spaced),
                ('sh "${EVAL_SET_DIR}"/prep.sh && true', braced),
            ):
                with self.subTest(setup=setup):
                    case = {"setup": setup, "env": {}}
                    before = self.spec(case, root)
                    script.write_text("false\n")
                    self.assertNotEqual(self.spec(case, root), before)

    def test_a_setup_that_uses_the_eval_set_depends_on_all_of_it(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for directory in ("checks", "heldout-1"):
                (root / directory).mkdir()  # the directories exist; only files change
            for setup in (
                'cd "$EVAL_SET_DIR" && sh prep.sh',
                'cp -r "$EVAL_SET_DIR/data" .',
                'cp "$EVAL_SET_DIR/evals.json" plan.json',
            ):
                with self.subTest(setup=setup):
                    case = {"setup": setup, "fixture": "fixture", "env": {}}
                    before = self.spec(case, root)["setup_scripts"]
                    for unrelated in (
                        "fixture/seed",  # the spec's source
                        "checks/__pycache__/x.pyc",
                        "approval.json",  # the user's approval and a batch's decision
                        "heldout-1/decision.json",
                    ):
                        write(root / unrelated, setup)
                        self.assertEqual(
                            self.spec(case, root)["setup_scripts"], before, unrelated
                        )
                    for read in (  # called by prep.sh, copied
                        "helper.sh",
                        "data/rows.csv",
                        "evals.json",
                        "holdout-1.json",
                    ):
                        write(root / read, setup)
                        after = self.spec(case, root)["setup_scripts"]
                        self.assertNotEqual(after, before, read)
                        before = after

    def test_scripts_that_reach_the_trial_scripts_count_them(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            scripts = write(Path(d) / "scripts/trial.py", "v1").parent
            write(scripts / "test_trial.py", "tests")
            root = Path(d) / "set"
            write(root / "fixture/.make.py", "import os; os.environ['TRIAL_SCRIPTS']")
            write(root / "prep.py", "import os; os.environ['TRIAL_SCRIPTS']")
            case = {
                "fixture": "fixture",
                "setup": 'python3 "$EVAL_SET_DIR/prep.py"',
                "env": {},
            }
            with patch.object(common, "SCRIPTS", scripts):
                before = self.spec(case, root)
                write(scripts / "test_trial.py", "tests changed")
                self.assertEqual(self.spec(case, root), before)
                write(scripts / "trial.py", "v2")
                after = self.spec(case, root)
            self.assertNotEqual(after["source"], before["source"])
            self.assertNotEqual(after["setup_scripts"], before["setup_scripts"])


if __name__ == "__main__":
    unittest.main()
