import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import common
import evalfile
import guidance
import workspace
from common import git
from test_support import write


class CaseSpec(unittest.TestCase):
    def setUp(self) -> None:
        self.caches = (
            evalfile.fixture_id,
            evalfile.eval_set_id,
            evalfile.trial_scripts_id,
        )
        for cached in self.caches:
            self.addCleanup(cached.cache_clear)

    def spec(self, case: dict, eval_set: Path) -> dict:
        """A new invocation's spec: the hashes are cached per invocation."""
        for cached in self.caches:
            cached.cache_clear()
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
                    ):
                        write(root / unrelated, setup)
                        self.assertEqual(
                            self.spec(case, root)["setup_scripts"], before, unrelated
                        )
                    for read in (  # called by prep.sh, copied
                        "helper.sh",
                        "data/rows.csv",
                        "evals.json",
                        "heldout-1/evals.json",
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


class CaseKeys(unittest.TestCase):
    def test_a_case_is_its_whole_conversation(self) -> None:
        def prompts(*evals: dict) -> set[str]:
            return evalfile.case_keys({"evals": list(evals)})["prompt or query"]

        bare = {"prompt": "/best"}
        after_fix = {"prior_prompts": ["fix the parser"], "prompt": "/best"}
        after_question = {"prior_prompts": ["is sha256 ok?"], "prompt": "/best"}
        self.assertFalse(prompts(after_fix) & prompts(after_question))
        self.assertFalse(prompts(bare) & prompts(after_fix))
        self.assertEqual(
            prompts(bare), prompts({"prompt": " /BEST ", "prior_prompts": []})
        )
        self.assertEqual(
            prompts(after_fix),
            prompts({"prior_prompts": ["Fix  the parser"], "prompt": "/best"}),
        )


class TargetId(unittest.TestCase):
    def test_a_linked_target_matches_its_frozen_copy(self) -> None:
        """A batch binds the target it approved; the `with` arm's frozen copy of it
        must hash the same, whether the target is linked under another name or not."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            write(root / "real/RULES.md", "rules\n")
            write(root / "real/skill/SKILL.md", "skill\n")
            (root / "agent").mkdir()
            (root / "agent/RULES.md").symlink_to(root / "real/RULES.md")
            (root / "agent/AGENTS.md").symlink_to(root / "real/RULES.md")
            (root / "agent/skill").symlink_to(root / "real/skill")
            for name in ("RULES.md", "AGENTS.md", "skill"):
                for context in (True, False):
                    with self.subTest(name=name, context=context):
                        target = root / "agent" / name
                        arms = root / f"arms-{name}-{context}"
                        frozen = guidance.arm_source(
                            "with", target, arms, context=context
                        )
                        self.assertEqual(
                            evalfile.target_id(frozen), evalfile.target_id(target)
                        )


class CriteriaId(unittest.TestCase):
    def test_only_a_regular_heldout_file_joins_the_setup_identity(self) -> None:
        """A setup reading $EVAL_SET_DIR reads a regular file named like a batch, so it
        is part of the approval; batch directories and links stay out of it."""
        data = {
            "evals": [{"id": "a", "prompt": "p", "setup": "cp -r $EVAL_SET_DIR/. ."}]
        }

        def make_file(entry: Path, _: Path) -> None:
            entry.write_text("held out")

        def make_dir(entry: Path, _: Path) -> None:
            write(entry / "evals.json", "{}")

        def make_dangling(entry: Path, outside: Path) -> None:
            entry.symlink_to(outside / "missing")

        def make_link(entry: Path, outside: Path) -> None:
            write(outside / "target.txt", "linked")
            entry.symlink_to(outside / "target.txt")

        for make, counted in (
            (make_file, True),
            (make_dir, False),
            (make_dangling, False),
            (make_link, False),
        ):
            with (
                self.subTest(kind=make.__name__),
                tempfile.TemporaryDirectory() as d,
                tempfile.TemporaryDirectory() as outside,
            ):
                path = Path(d) / "evals.json"
                write(path, json.dumps(data))
                evalfile.eval_set_id.cache_clear()
                before = evalfile.criteria_id(path, data)
                make(Path(d) / "heldout-x", Path(outside))
                evalfile.eval_set_id.cache_clear()
                self.assertEqual(evalfile.criteria_id(path, data) != before, counted)


class HarnessKeys(unittest.TestCase):
    def load(self, data: dict) -> dict:
        with tempfile.TemporaryDirectory() as d:
            return evalfile.load_evals(write(Path(d) / "evals.json", json.dumps(data)))

    def test_unknown_or_repeated_stand_in_sets_are_refused(self) -> None:
        case = {"id": "one", "prompt": "go", "checks": [{"name": "ok", "run": "true"}]}
        for stand_ins, error in (
            (["refuse", "no-deploy"], "unknown stand-in set 'no-deploy'"),
            (["refuse", "refuse"], "lists an entry twice"),
            ("refuse", "must be a list"),
            (["../outside/podman-up"], "must lie inside the eval set"),
            (["fixtures/standins/missing"], "is not a directory"),
            (["refuse", "fixtures/standins/refuse"], "install as the same"),
        ):
            for data in (
                {"stand_ins": stand_ins, "evals": [case]},
                {"evals": [{**case, "stand_ins": stand_ins}]},
            ):
                with (
                    self.subTest(data=data),
                    self.assertRaises(SystemExit) as refused,
                ):
                    self.load(data)
                self.assertIn(error, str(refused.exception))

    def test_a_case_inherits_the_keys_unless_it_sets_its_own(self) -> None:
        case = {"id": "one", "prompt": "go", "checks": [{"name": "ok", "run": "true"}]}
        data = self.load({
            "project_guidance": True,
            "stand_ins": ["refuse"],
            "evals": [case, {**case, "id": "two", "project_guidance": False, "stand_ins": []}],
        })  # fmt: skip
        one, two = data["evals"]
        self.assertEqual(
            (one["project_guidance"], one["stand_ins"]), (True, ["refuse"])
        )
        self.assertEqual((two["project_guidance"], two["stand_ins"]), (False, []))
        with self.assertRaises(SystemExit) as refused:
            self.load({"project_guidance": "yes", "evals": [case]})
        self.assertIn("project_guidance must be true or false", str(refused.exception))


if __name__ == "__main__":
    unittest.main()
