"""Tests for workspace.py."""

import argparse
import json
import os
import shutil
import tempfile
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import evalfile
import sandbox
import workspace
from common import SCRIPTS, git
from runner import Journal, Runner
from test_support import fixture_copy, write


class Diff(unittest.TestCase):
    def test_diff_shows_the_agents_changes_but_not_the_arm(self) -> None:
        work = fixture_copy()
        try:
            write(work / ".omp/rules/no-any.md", "arm copy")
            base = workspace.commit_all(work, "arm")
            write(work / ".omp/rules/added-by-agent.md", "agent rule")
            write(work / ".omp/rules/no-any.md", "edited by agent")
            diff = workspace.changes(work, base)
            self.assertIn("added-by-agent.md", diff)
            self.assertIn("+edited by agent", diff)
            self.assertNotIn("+arm copy", diff)
            self.assertEqual(git(work, "diff", "--cached"), "")
            self.assertIn("+edited by agent", git(work, "diff"))
            self.assertIn("+edited by agent", git(work, "diff", "HEAD"))
            self.assertIn(
                "?? .omp/rules/added-by-agent.md",
                git(work, "status", "--porcelain"),
            )
        finally:
            shutil.rmtree(work.parent)

    def test_diff_does_not_replace_the_agents_staged_content(self) -> None:
        work = fixture_copy()
        base = git(work, "rev-parse", "HEAD").strip()
        try:
            write(work / "artifact", "staged\n")
            git(work, "add", "artifact")
            write(work / "artifact", "unstaged\n")
            self.assertIn("+unstaged", workspace.changes(work, base))
            self.assertEqual(git(work, "show", ":artifact"), "staged\n")
        finally:
            shutil.rmtree(work.parent)

    def test_host_git_runs_nothing_the_agent_planted_in_the_copys_git_dir(
        self,
    ) -> None:
        work = fixture_copy()
        marker = work.parent / "ran"
        try:
            base = workspace.commit_all(work, "arm")
            script = write(work.parent / "planted.sh", f"#!/bin/sh\ntouch {marker}\n")
            script.chmod(0o755)
            with (work / ".git/config").open("a") as config:
                config.write(
                    f"[core]\n\tfsmonitor = {script}\n\tpager = {script}\n"
                    f"[diff]\n\texternal = {script}\n"
                    f'[diff "x"]\n\ttextconv = {script}\n'
                    f'[filter "x"]\n\tclean = {script}\n'
                )
            write(work / ".gitattributes", "* diff=x filter=x\n")
            for hook in ("post-index-change", "reference-transaction"):
                write(work / ".git/hooks" / hook, script.read_text()).chmod(0o755)
            write(work / "file", "edited by agent\n")
            diff = workspace.changes(work, base)
            workspace.ignored_files(work)
            self.assertIn("+edited by agent", diff)
            self.assertFalse(
                marker.exists(), "host git ran a command the agent planted"
            )
            self.assertEqual(
                (work / ".git/config").read_bytes(), workspace.TRIAL_GIT_CONFIG
            )
        finally:
            shutil.rmtree(work.parent)

    def test_a_git_dir_the_agent_replaced_is_refused(self) -> None:
        work = fixture_copy()
        try:
            base = workspace.commit_all(work, "arm")
            moved = work.parent / "elsewhere"
            (work / ".git").rename(moved)
            (work / ".git").symlink_to(moved)
            with self.assertRaises(workspace.UnsafeCopyError):
                workspace.changes(work, base)
        finally:
            shutil.rmtree(work.parent)

    def test_a_real_repository_fixture_copies_only_tracked_files_at_the_revision(
        self,
    ) -> None:
        repo = fixture_copy()
        try:
            write(repo / "src/app.py", "v1")
            rev = workspace.commit_all(repo, "v1")
            write(repo / "src/app.py", "v2")
            write(repo / ".env", "SECRET=1")
            work = workspace.prepare_work({"repo": str(repo), "rev": rev}, Path())
            try:
                self.assertEqual((work / "src/app.py").read_text(), "v1")
                self.assertFalse((work / ".env").exists())
            finally:
                shutil.rmtree(work.parent)
        finally:
            shutil.rmtree(repo.parent)


class Guard(unittest.TestCase):
    def test_sees_a_second_edit_of_an_already_modified_file_and_files_behind_symlinks(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = fixture_copy()
            try:
                write(repo / "a.md", "one")
                workspace.commit_all(repo, "a")
                write(repo / "a.md", "two")
                linked = write(Path(d) / "real/skill/SKILL.md", "x").parent
                agent = Path(d) / "agent"
                agent.mkdir()
                (agent / "skill").symlink_to(linked)
                before = workspace.guard_snapshot([repo, agent])
                write(repo / "a.md", "three")
                self.assertNotEqual(before, workspace.guard_snapshot([repo, agent]))
                after_repo = workspace.guard_snapshot([repo, agent])
                write(linked / "SKILL.md", "changed!")
                self.assertNotEqual(after_repo, workspace.guard_snapshot([repo, agent]))
            finally:
                shutil.rmtree(repo.parent)


class SandboxGuard(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.repo = self.root / "repo"
        self.target = write(
            self.repo / "skills/pdf/SKILL.md", "---\nname: pdf\n---\n"
        ).parent
        write(self.repo / "src/app.py", "v1")
        self.evals = write(
            self.repo / "evals/pdf/evals.json",
            json.dumps(
                {
                    "evals": [
                        {
                            "id": "one",
                            "prompt": "go",
                            "repo": str(self.repo),
                            "fixture": "../../fixtures/shared",
                            "checks": [{"name": "ok", "run": "true"}],
                        }
                    ]
                }
            ),
        )
        write(self.repo / "fixtures/shared/seed", "s")
        git(self.repo, "init", "-q")
        workspace.commit_all(self.repo, "base")

    def runner(self) -> Runner:
        return Runner(
            argparse.Namespace(target=self.target, max_cost=1.0, jobs=1),
            self.root / "out/iteration-1",
            Journal(self.root / "journal/spend.db"),
            Decimal(10),
        )

    def run_once(self, runner: Runner) -> None:
        runner.charge(Decimal(0), runner.admit(Decimal(1)))

    def test_sandboxed_guard_watches_only_live_inputs(self) -> None:
        runner = self.runner()
        data = evalfile.load_evals(self.evals)
        inputs = evalfile.live_inputs(self.evals, data, None)
        self.assertIn(SCRIPTS, inputs)
        self.assertIn((self.repo / "fixtures/shared").resolve(), inputs)
        with (
            patch.object(sandbox, "PRIVATE_DIRS", (str(self.root),)),
            patch.object(sandbox, "HOME", self.root / "elsewhere"),
        ):  # the sandbox mounts an empty tmpfs over the repository
            runner.isolate(types.SimpleNamespace(broker=None), inputs, [])
        write(self.repo / "src/app.py", "another session's edit")
        write(
            self.repo / "evals/pdf/heldout-2/evals.json", "{}"
        )  # a batch drafted meanwhile
        self.run_once(runner)
        self.assertEqual(runner.stopped, "")
        write(self.repo / "evals/pdf/evals.json", "{}")
        self.run_once(runner)
        self.assertIn("files outside the trial changed", runner.stopped)

    def test_a_target_repository_the_sandbox_shows_stays_guarded(self) -> None:
        runner = self.runner()
        inputs = [self.evals.parent]
        with (
            patch.object(sandbox, "PRIVATE_DIRS", ()),
            patch.object(sandbox, "HOME", self.root / "elsewhere"),
        ):
            runner.isolate(types.SimpleNamespace(broker=None), inputs, [])
        write(self.repo / "src/app.py", "another session's edit")
        self.run_once(runner)
        self.assertIn("files outside the trial changed", runner.stopped)

    def test_a_checkout_of_another_commit_changes_the_snapshot(self) -> None:
        before = workspace.guard_snapshot([self.repo])
        write(self.repo / "src/app.py", "v2")
        workspace.commit_all(self.repo, "next")
        self.assertNotEqual(workspace.guard_snapshot([self.repo]), before)

    def test_a_cache_bind_is_the_resolved_path_that_was_checked(self) -> None:
        cache = self.root / "cache"
        cache.mkdir()
        link = self.root / "link"
        link.symlink_to(cache)
        self.assertEqual(
            workspace.cache_bind(link, [self.evals.parent]), cache.resolve()
        )
        (self.root / "into-evals").symlink_to(self.evals.parent)
        with self.assertRaisesRegex(ValueError, "overlaps"):
            workspace.cache_bind(
                self.root / "into-evals", [self.evals.parent.resolve()]
            )

    def test_a_writable_cache_inside_a_protected_tree_is_refused(self) -> None:
        inputs = [self.evals.parent.resolve()]
        for writable in (self.repo / "target", self.root):
            with (
                self.subTest(writable=writable),
                self.assertRaises(SystemExit) as refused,
            ):
                self.runner().isolate(
                    types.SimpleNamespace(broker=None), inputs, [writable]
                )
            self.assertIn(str(writable), str(refused.exception))

    def test_repo_rev_is_pinned_to_a_commit(self) -> None:
        (case,) = evalfile.load_evals(self.evals)["evals"]
        self.assertEqual(case["rev"], git(self.repo, "rev-parse", "HEAD").strip())


class Setup(unittest.TestCase):
    def test_setup_runs_in_the_box_before_the_fixture_commit(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            work = Path(scratch) / "project"
            work.mkdir()
            box = workspace.Box(sandbox.View(dict(os.environ), work))
            workspace.setup_work(box, {"id": "one", "setup": "echo seed > seed"}, work)
            self.assertEqual(git(work, "ls-files").split(), ["seed"])
            self.assertEqual(git(work, "status", "--porcelain"), "")
            failing = Path(scratch) / "failing"
            failing.mkdir()
            box = workspace.Box(sandbox.View(dict(os.environ), failing))
            case = {"id": "two", "setup": "echo broken >&2; exit 9"}
            with self.assertRaises(workspace.SetupError) as failed:
                workspace.setup_work(box, case, failing)
            self.assertEqual(
                str(failed.exception), "setup failed (two): exit 9: broken"
            )
            self.assertFalse((failing / ".git").exists(), "no fixture commit")


if __name__ == "__main__":
    unittest.main()
