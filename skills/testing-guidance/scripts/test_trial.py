"""Tests for trial.py: python3 -m unittest discover -s <this dir>."""

import argparse
import contextlib
import hashlib
import io
import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import trial


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def jsonl(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))


def assistant(content: list[dict], cost: float = 0.0, tokens: int = 0) -> dict:
    usage = {
        "input": tokens,
        "output": 0,
        "cacheRead": 0,
        "cacheWrite": 0,
        "totalTokens": tokens,
        "cost": {"total": cost},
    }
    return {
        "type": "message",
        "message": {"role": "assistant", "content": content, "usage": usage},
    }


def call(name: str, call_id: str = "", **args: str) -> dict:
    return {"type": "toolCall", "id": call_id, "name": name, "arguments": args}


def result(call_id: str, *, error: bool = False) -> dict:
    return {
        "type": "message",
        "message": {
            "role": "toolResult",
            "toolCallId": call_id,
            "isError": error,
            "content": [],
        },
    }


class TargetKind(unittest.TestCase):
    def test_kinds(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            skill = write(root / "skills/pdf/SKILL.md", "---\nname: pdf\n---\n").parent
            self.assertEqual(trial.target_kind(skill), ("skill", "pdf"))
            self.assertEqual(
                trial.target_kind(trial.target_path(str(skill / "SKILL.md"))),
                ("skill", "pdf"),
            )
            self.assertEqual(
                trial.target_kind(write(root / "omp/rules/no-any.md", "x")),
                ("rule", "no-any"),
            )
            self.assertEqual(
                trial.target_kind(write(root / ".omp/commands/verify.md", "x")),
                ("command", "verify"),
            )
            self.assertEqual(
                trial.target_kind(
                    write(root / "dir/SKILL.md", "---\nname: real-name\n---\n").parent
                ),
                ("skill", "real-name"),
            )
            with self.assertRaises(SystemExit):
                trial.target_kind(write(root / "notes/x.md", "x"))

    def test_triggered_rule(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(
                trial.is_triggered_rule(
                    write(Path(d) / "a.md", "---\ncondition:\n  - 'x'\n---\nbody")
                )
            )
            self.assertTrue(
                trial.is_triggered_rule(
                    write(Path(d) / "b.md", "---\nquestion: Is it?\n---\nbody")
                )
            )
            self.assertFalse(
                trial.is_triggered_rule(
                    write(
                        Path(d) / "c.md", "---\ndescription: d\n---\ncondition: in body"
                    )
                )
            )


class ArmSource(unittest.TestCase):
    def test_with_arm_is_frozen_when_the_invocation_starts(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            target = write(Path(d) / "skills/pdf/SKILL.md", "v1").parent
            frozen = trial.arm_source("with", target, Path(d) / "arms")
            if frozen is None:
                self.fail("the with arm did not create a frozen copy")
            (target / "SKILL.md").write_text("v2")
            self.assertEqual((frozen / "SKILL.md").read_text(), "v1")

    def test_old_arm_with_a_path_freezes_the_predecessor_of_a_renamed_target(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "repo"
            write(repo / "commands/cleanup.md", "old cleanup")
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t",
                    "commit",
                    "-qm",
                    "c",
                ],
                check=True,
            )
            (repo / "commands/cleanup.md").unlink()
            target = write(repo / "commands/simplify.md", "new simplify")
            arms = Path(d) / "arms"
            arm = "old=HEAD:commands/cleanup.md"
            frozen = trial.arm_source(arm, target, arms)
            self.assertEqual(frozen.read_text() if frozen else None, "old cleanup")
            self.assertEqual(trial.frozen_arm_source(arms, target, arm), frozen)

    def test_predecessor_arms_with_colliding_paths_stay_apart(self) -> None:
        a, b = "old=HEAD:commands/foo_bar.md", "old=HEAD:commands/foo/bar.md"
        arms = Path("/arms")
        self.assertNotEqual(
            trial.old_arm_dir(arms, a[4:]), trial.old_arm_dir(arms, b[4:])
        )
        self.assertNotEqual(trial.arm_key(a, "-"), trial.arm_key(b, "-"))
        self.assertNotEqual(trial.arm_key(a, "_", r"\w"), trial.arm_key(b, "_", r"\w"))
        self.assertEqual(trial.arm_key("old=HEAD", "-"), "old-HEAD")

    def test_runs_saved_before_the_digest_still_find_their_frozen_predecessor(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as d:
            arms, arm = Path(d), "old=HEAD:commands/cleanup.md"
            legacy = write(
                arms / "old-HEAD_commands_cleanup.md/commands/cleanup.md", "old"
            )
            target = Path(d) / "repo/commands/simplify.md"
            self.assertEqual(trial.frozen_arm_source(arms, target, arm), legacy)


class Install(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.work = root / "work"
        self.work.mkdir()
        self.arm_dir = root / "arm"
        self.user_skills = root / "user-skills"
        for skill in ("pdf", "other", "linker"):
            write(self.user_skills / skill / "SKILL.md", skill)
        self.source = write(root / "source/SKILL.md", "arm copy").parent
        self.base = {
            "customDirectories": ["/existing"],
            "disabledExtensions": ["skill:old"],
            "disabledRules": ["r0"],
        }

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def install(
        self, kind: str, name: str, source: Path | None, **hide: tuple[str, ...]
    ) -> dict:
        return trial.install(
            trial.Arm(kind, name, source, **hide),
            self.work,
            self.arm_dir,
            self.user_skills,
            self.base,
        )

    def test_skill_arm_replaces_the_user_copy_and_keeps_other_skills(self) -> None:
        write(self.work / ".agents/skills/pdf/SKILL.md", "fixture copy")
        overlay = self.install("skill", "pdf", self.source)
        mirror = self.arm_dir / "skills"
        self.assertEqual((mirror / "pdf/SKILL.md").read_text(), "arm copy")
        self.assertEqual(
            (mirror / "other").resolve(), (self.user_skills / "other").resolve()
        )
        self.assertFalse((self.work / ".agents/skills/pdf").exists())
        self.assertEqual(
            overlay["skills"],
            {"enablePiUser": False, "customDirectories": [str(mirror), "/existing"]},
        )
        self.assertNotIn("disabledExtensions", overlay)

    def test_skill_without_arm_disables_it_everywhere_and_hides_linking_guidance(
        self,
    ) -> None:
        overlay = self.install(
            "skill", "pdf", None, hide_skills=("linker",), hide_rules=("points-at-pdf",)
        )
        self.assertFalse((self.arm_dir / "skills/pdf").exists())
        self.assertFalse((self.arm_dir / "skills/linker").exists())
        self.assertTrue((self.arm_dir / "skills/other").exists())
        self.assertEqual(overlay["disabledExtensions"], ["skill:old", "skill:pdf"])
        self.assertEqual(overlay["ttsr"], {"disabledRules": ["r0", "points-at-pdf"]})

    def test_rule_arms(self) -> None:
        rule = write(Path(self.tmp.name) / "r.md", "---\ndescription: d\n---\nbody")
        write(self.work / ".omp/rules/no-any.mdc", "fixture copy")
        self.assertNotIn("ttsr", self.install("rule", "no-any", rule))
        self.assertEqual(
            (self.work / ".omp/rules/no-any.md").read_text(), rule.read_text()
        )
        self.assertFalse((self.work / ".omp/rules/no-any.mdc").exists())
        overlay = self.install("rule", "no-any", None)
        self.assertFalse(
            (self.work / ".omp/rules/no-any.md").exists(), "no file an agent could read"
        )
        self.assertEqual(overlay["ttsr"], {"disabledRules": ["r0", "no-any"]})

    def test_command_arms(self) -> None:
        command = write(Path(self.tmp.name) / "c.md", "Run $1")
        self.assertNotIn(
            "disabledExtensions", self.install("command", "verify", command)
        )
        self.assertEqual((self.work / ".omp/commands/verify.md").read_text(), "Run $1")
        overlay = self.install("command", "verify", None)
        self.assertFalse((self.work / ".omp/commands/verify.md").exists())
        self.assertEqual(
            overlay["disabledExtensions"], ["skill:old", "slash-command:verify"]
        )

    def test_every_arm_turns_the_users_mcp_servers_off(self) -> None:
        write(
            self.work / ".omp/mcp.json",
            json.dumps({"mcpServers": {"fixture-db": {"command": "db"}}}),
        )
        trial.install(
            trial.Arm("command", "verify", None),
            self.work,
            self.arm_dir,
            self.user_skills,
            {**self.base, "mcpServers": ["linear"]},
        )
        servers = json.loads((self.work / ".omp/mcp.json").read_text())["mcpServers"]
        self.assertEqual(
            servers, {"fixture-db": {"command": "db"}, "linear": {"enabled": False}}
        )


class Overlay(unittest.TestCase):
    def test_trial_settings(self) -> None:
        overlay = trial.trial_overlay({}, advisor=False)
        self.assertEqual(overlay["memory"], {"backend": "off"})
        self.assertEqual(
            overlay["retry"], {"modelFallback": False, "usageAwareFallback": False}
        )
        self.assertEqual(overlay["computer"], {"enabled": False})
        self.assertEqual(overlay.get("lsp"), {"enabled": False})
        self.assertEqual(
            trial.trial_overlay({}, advisor=False, lsp=True)["lsp"], {"enabled": True}
        )
        self.assertEqual(
            overlay["archive"],
            {"enabled": False},
            "past sessions would show a without arm the target's work",
        )
        self.assertEqual(overlay["advisor"], {"enabled": False})
        self.assertNotIn("advisor", trial.trial_overlay({}, advisor=True))

    def test_trial_sessions_carry_the_nested_trial_marker(self) -> None:
        self.assertEqual(trial.trial_env(Path("/o.json"))["OMP_TRIAL"], "1")


class Diff(unittest.TestCase):
    def test_diff_shows_the_agents_changes_but_not_the_arm(self) -> None:
        work = trial.prepare_work({}, Path())
        try:
            write(work / ".omp/rules/no-any.md", "arm copy")
            base = trial.commit_all(work, "arm")
            write(work / ".omp/rules/added-by-agent.md", "agent rule")
            write(work / ".omp/rules/no-any.md", "edited by agent")
            diff = trial.changes(work, base)
            self.assertIn("added-by-agent.md", diff)
            self.assertIn("+edited by agent", diff)
            self.assertNotIn("+arm copy", diff)
            self.assertEqual(trial.git(work, "diff", "--cached"), "")
            self.assertIn("+edited by agent", trial.git(work, "diff"))
            self.assertIn("+edited by agent", trial.git(work, "diff", "HEAD"))
            self.assertIn(
                "?? .omp/rules/added-by-agent.md",
                trial.git(work, "status", "--porcelain"),
            )
        finally:
            shutil.rmtree(work.parent)

    def test_diff_does_not_replace_the_agents_staged_content(self) -> None:
        work = trial.prepare_work({}, Path())
        base = trial.git(work, "rev-parse", "HEAD").strip()
        try:
            write(work / "artifact", "staged\n")
            trial.git(work, "add", "artifact")
            write(work / "artifact", "unstaged\n")
            self.assertIn("+unstaged", trial.changes(work, base))
            self.assertEqual(trial.git(work, "show", ":artifact"), "staged\n")
        finally:
            shutil.rmtree(work.parent)

    def test_a_real_repository_fixture_copies_only_tracked_files_at_the_revision(
        self,
    ) -> None:
        repo = trial.prepare_work({}, Path())
        try:
            write(repo / "src/app.py", "v1")
            rev = trial.commit_all(repo, "v1")
            write(repo / "src/app.py", "v2")
            write(repo / ".env", "SECRET=1")
            work = trial.prepare_work({"repo": str(repo), "rev": rev}, Path())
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
            repo = trial.prepare_work({}, Path())
            try:
                write(repo / "a.md", "one")
                trial.commit_all(repo, "a")
                write(repo / "a.md", "two")
                linked = write(Path(d) / "real/skill/SKILL.md", "x").parent
                agent = Path(d) / "agent"
                agent.mkdir()
                (agent / "skill").symlink_to(linked)
                before = trial.guard_snapshot([repo, agent])
                write(repo / "a.md", "three")
                self.assertNotEqual(before, trial.guard_snapshot([repo, agent]))
                after_repo = trial.guard_snapshot([repo, agent])
                write(linked / "SKILL.md", "changed!")
                self.assertNotEqual(after_repo, trial.guard_snapshot([repo, agent]))
            finally:
                shutil.rmtree(repo.parent)


class Session(unittest.TestCase):
    def test_metrics_and_final_answer(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            session = Path(d)
            jsonl(
                session / "2026_main.jsonl",
                [
                    {"type": "session"},
                    {
                        "type": "message",
                        "message": {
                            "role": "user",
                            "content": [{"type": "text", "text": "expanded body"}],
                        },
                    },
                    assistant(
                        [
                            call("read", "a", path="skill://pdf/refs.md"),
                            call("read", "b", path="rule://no-any"),
                            call("read", "c", path="skill://gone"),
                            call("grep", "g", path="skill://not-read"),
                        ],
                        0.5,
                        100,
                    ),
                    result("a"),
                    result("b"),
                    result("c", error=True),
                    result("g"),
                    result("missing"),
                    {"type": "ttsr_injection", "injectedRules": ["guidance-edits"]},
                    {
                        "type": "model_usage",
                        "purpose": "ttsr",
                        "usage": {"cost": {"total": 0.125}},
                    },
                    assistant(
                        [{"type": "text", "text": "Draft"}, call("bash", command="ls")],
                        0.25,
                        50,
                    ),
                    assistant([{"type": "text", "text": "Done."}], 0.25, 50),
                ],
            )
            jsonl(
                session / "sub/child.jsonl",
                [
                    assistant([call("read", "d", path="skill://other")], 1.0, 10),
                    result("d"),
                ],
            )
            m = trial.session_metrics(session, prompt="/verify src")
            self.assertEqual(m["cost"], 2.125)
            self.assertEqual(m["tokens"]["input"], 210)
            self.assertEqual(m["tool_calls"], {"read": 4, "grep": 1, "bash": 1})
            self.assertEqual(m["turns"], 3)
            self.assertEqual(
                m["loads"],
                {"skills": ["pdf"], "rules": ["no-any"], "command_expanded": True},
            )
            self.assertEqual(m["child_loads"], {"skills": ["other"], "rules": []})
            self.assertEqual(m["models"], [])
            self.assertEqual(m["final"], "Done.")
            self.assertFalse(m["touched_target"])

    def test_touching_the_target_by_path_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            markers = trial.target_markers("skill", "pdf", Path(d) / "repo/skills/pdf")
            jsonl(
                Path(d) / "s/main.jsonl",
                [
                    assistant(
                        [call("bash", command="cat ~/.omp/agent/skills/pdf/SKILL.md")]
                    )
                ],
            )
            self.assertTrue(
                trial.session_metrics(Path(d) / "s", "x", markers)["touched_target"]
            )
            jsonl(
                Path(d) / "t/main.jsonl",
                [assistant([call("bash", command="cat skills/pdf-forms/SKILL.md")])],
            )
            self.assertFalse(
                trial.session_metrics(Path(d) / "t", "x", markers)["touched_target"]
            )

    def test_models_include_all_distinct_main_assistant_models_and_ignore_children(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as d:
            main = assistant([{"type": "text", "text": "Done."}])
            main["message"].update(provider="openai-codex", model="gpt-6.2-sol")
            switched = assistant([])
            switched["message"].update(provider="test", model="fallback")
            sub = assistant([{"type": "text", "text": "ok"}])
            sub["message"].update(provider="anthropic", model="claude-opus-5-5")
            jsonl(Path(d) / "s/a/child.jsonl", [sub])
            jsonl(Path(d) / "s/main.jsonl", [main, switched, main])
            self.assertEqual(
                trial.session_metrics(Path(d) / "s", "x")["models"],
                ["openai-codex/gpt-6.2-sol", "test/fallback"],
            )

    def test_costs_add_up_exactly(self) -> None:
        for costs, total in (
            ((0.01, 0.05), "0.06"),
            ((4e-7, 4e-7), "8E-7"),
            ((0.009000000000000001, 0.05), "0.059000000000000001"),
        ):
            with self.subTest(costs=costs), tempfile.TemporaryDirectory() as d:
                jsonl(Path(d) / "main.jsonl", [assistant([], cost=c) for c in costs])
                cost = trial.session_metrics(Path(d), "go")["cost"]
                self.assertEqual(cost, Decimal(total))


class Hint(unittest.TestCase):
    def test_short_description_is_shown_verbatim(self) -> None:
        self.assertEqual(trial.preview("  Use for  PDFs. "), "Use for PDFs.")

    def test_description_is_the_yaml_value(self) -> None:
        for front, wanted in (
            (
                "---\ndescription: Use when doing\n  something specific.",
                "Use when doing something specific.",
            ),
            ("---\ndescription:\n  Use when doing X.", "Use when doing X."),
            ("---\ndescription: 'Use for \"foo\"'", 'Use for "foo"'),
            ("---\ndescription: >-\n  Use for\n  PDFs.", "Use for PDFs."),
            (
                "---\ndescription: [broken\nname: x",
                "[broken",
            ),  # omp reads invalid YAML line by line
        ):
            with self.subTest(front=front):
                self.assertEqual(trial.parse_description(front), wanted)

    def test_long_description_preview_cuts_at_a_sentence_or_word(self) -> None:
        sentence = (
            "Writes Vitest tests for units and components in this repo. " + "x " * 60
        )
        self.assertEqual(
            trial.preview(sentence),
            "Writes Vitest tests for units and components in this repo.",
        )
        cut = trial.preview("word " * 40)
        self.assertTrue(
            cut.endswith("…")
            and len(cut) <= trial.HINT_LIMIT
            and not cut.endswith(" …")
        )

    def test_hint_prints_normalized_source_and_listing_lengths(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            skill = write(
                Path(d) / "hint/SKILL.md",
                "---\nname: hint\ndescription: Use   for PDFs.\n---\n",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                trial.cmd_hint(argparse.Namespace(target=skill.parent))
            self.assertIn("Source description: 13 characters", output.getvalue())
            self.assertIn("Use for PDFs.", output.getvalue())
            self.assertIn(
                "[verbatim (100 characters or fewer); 13 listing characters]",
                output.getvalue(),
            )


class Budget(unittest.TestCase):
    def runner(
        self, d: str, out: str, budget: float, max_cost: float = 3.0
    ) -> trial.Runner:
        target = write(Path(d) / "skills/pdf/SKILL.md", "---\nname: pdf\n---\n").parent
        return trial.Runner(
            argparse.Namespace(target=target, budget=budget, max_cost=max_cost),
            Path(d) / "ws/pdf" / out,
        )

    def test_budget_covers_every_iteration_of_a_target(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            first = self.runner(d, "iteration-1", 1.0)
            cap = first.admit()
            self.assertEqual(cap, 1.0)
            first.charge(0.75, cap)
            second = self.runner(d, "iteration-2", 1.0)
            cap = second.admit()
            self.assertEqual(cap, 0.25)
            second.charge(0.25, cap)
            self.assertIsNone(second.admit())
            self.assertIsNone(self.runner(d, "iteration-3", 1.0).admit())
            self.assertIsNotNone(self.runner(d, "iteration-3", 2.0).admit())

    def test_runs_in_flight_reserve_their_cap(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 5.0, max_cost=2.0)
            self.assertEqual(
                [runner.admit(), runner.admit(), runner.admit()], [2.0, 2.0, 1.0]
            )

    def admit_in_background(
        self, runner: trial.Runner
    ) -> tuple[threading.Thread, list]:
        caps: list[Decimal | None] = []
        waiting = threading.Thread(target=lambda: caps.append(runner.admit()))
        waiting.start()
        waiting.join(0.2)
        self.assertTrue(
            waiting.is_alive(), "the run waits while another holds the budget"
        )
        return waiting, caps

    def test_a_run_waits_for_reservations_and_runs_on_what_is_left(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 1.0, max_cost=3.0)
            first = runner.admit()
            waiting, caps = self.admit_in_background(runner)
            runner.charge(0.42, first)
            waiting.join(5)
            self.assertFalse(waiting.is_alive())
            self.assertEqual((caps, runner.stopped), ([Decimal("0.58")], ""))

    def test_a_waiting_run_stops_when_the_spend_leaves_too_little(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 1.0, max_cost=3.0)
            first = runner.admit()
            waiting, caps = self.admit_in_background(runner)
            runner.charge(0.98, first)
            waiting.join(5)
            self.assertFalse(waiting.is_alive())
            self.assertEqual(caps, [None])
            self.assertIn("is spent ($0.98)", runner.stopped)

    def test_a_stop_found_while_charging_comes_before_the_release(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 1.0, max_cost=3.0)
            runner.guarded = [write(Path(d) / "guarded/file", "before").parent]
            runner.before = trial.guard_snapshot(runner.guarded)
            first = runner.admit()
            waiting, caps = self.admit_in_background(runner)
            write(Path(d) / "guarded/file", "changed during the run")
            runner.charge(0.1, first)
            waiting.join(5)
            self.assertEqual(caps, [None], "no run starts after the stop")
            self.assertIn("files outside the trial changed", runner.stopped)

    def test_budget_arithmetic_is_exact(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 0.15, max_cost=0.10)
            cap = runner.admit()
            runner.charge(0.10, cap)
            self.assertEqual(runner.admit(), Decimal("0.05"))

    def test_the_ledger_keeps_session_costs_exact(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            session = Path(d) / "session"
            costs = (0.009000000000000001, 0.05)
            jsonl(session / "main.jsonl", [assistant([], cost=c) for c in costs])
            cost = trial.session_metrics(session, "go")["cost"]
            budget = Decimal("0.109000000000000001")  # this run plus exactly $0.05
            first = self.runner(d, "iteration-1", budget, max_cost=cost)
            first.charge(cost, first.admit())
            # A new invocation reads the spend back from the ledger.
            second = self.runner(d, "iteration-2", budget)
            self.assertEqual(second.admit(), Decimal("0.05"))

    def test_concurrent_admits_never_reserve_past_the_budget(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            runner = self.runner(d, "iteration-1", 3.0, max_cost=1.0)
            caps: list[Decimal | None] = []

            def run() -> None:
                cap = runner.admit()
                caps.append(cap)
                if cap is not None:
                    runner.charge(float(cap), cap)  # spends its whole cap

            threads = [threading.Thread(target=run) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertFalse(any(t.is_alive() for t in threads), "no run deadlocks")
            self.assertEqual(sum(c for c in caps if c), 3.0)
            self.assertEqual(caps.count(None), 5)


class RunCLI(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.agent = self.root / "agent"
        self.repo = self.root / "repo"
        self.target = write(self.repo / ".omp/commands/example.md", "Example")
        trial.git(self.repo, "init", "-q")
        trial.commit_all(self.repo, "target")
        self.out = self.root / "output/iteration-1"
        self.evals = self.root / "evals.json"
        env = f"#!{sys.executable}\n"
        omp = write(
            self.root / "bin/omp",
            env  # noqa: S608 - This string is the fake omp program, not a SQL query.
            + """\
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

if sys.argv[1] == "config":
    print('{"value": null}')
elif sys.argv[1] == "ttsr":
    print('[{"name": "example", "path": "/wrong/example.md"}]')
elif sys.argv[1] == "skill":
    overlay = json.loads(Path(os.environ["PI_CONFIG_FILES"].split(os.pathsep)[-1]).read_text())
    skills = []
    if not os.getenv("DROP_SKILL"):
        for directory in overlay.get("skills", {}).get("customDirectories", []):
            skills.extend({"name": p.parent.name, "filePath": str(p)} for p in Path(directory).glob("*/SKILL.md"))
    print(json.dumps({"skills": skills}))
elif "--mode" in sys.argv and sys.argv[sys.argv.index("--mode") + 1] == "rpc":
    request = json.load(sys.stdin)
    capture = Path(sys.argv[sys.argv.index("--session-dir") + 1])
    if os.getenv("WRONG_CAPTURE"):
        capture = Path(os.environ["PI_CODING_AGENT_DIR"]) / "sessions"
    print(json.dumps({"id": request["id"], "type": "response", "command": request["type"],
                      "success": True, "data": {"sessionFile": str(capture / "trial.jsonl"), "model": {"id": "test"}}}))
else:
    prompt = sys.argv[-1]
    session = Path(sys.argv[sys.argv.index("--session-dir") + 1])
    session.mkdir(parents=True, exist_ok=True)
    assistant = {"role": "assistant", "provider": "p", "model": "alternate" if "alternate" in prompt else "test",
                 "content": []}
    messages = [assistant]
    if prompt.startswith("probe"):
        scheme = "rule" if "wrong-scheme" in prompt else "skill"
        assistant["content"].append({"type": "toolCall", "name": "read", "id": "read-1",
                                     "arguments": {"path": f"{scheme}://example"}})
        messages.append({"role": "toolResult", "toolCallId": "read-1", "isError": "failed" in prompt})
    (session / "main.jsonl").write_text("".join(json.dumps({"type": "message", "message": m}) + "\\n" for m in messages))
    if prompt.startswith("probe"):
        for message in messages:
            print(json.dumps({"type": "message_end", "message": message}), flush=True)
        sys.exit(0)
    if os.getenv("MOVE_HEAD"):
        subprocess.run(["git", "-c", "user.email=trial@omp", "-c", "user.name=trial", "commit",
                        "--allow-empty", "-qm", "agent commit"], check=True)
    if os.getenv("STAGE"):
        Path("tracked").write_text("staged\\n")
        subprocess.run(["git", "add", "tracked"], check=True)
    overlay = Path(os.environ["PI_CONFIG_FILES"].split(os.pathsep)[-1])
    observed = {k: os.getenv(k) for k in ("TOP", "LOCAL", "SHARED")}
    observed["lsp"] = json.loads(overlay.read_text()).get("lsp")
    Path("tracked").write_text(json.dumps(observed) + "\\n")
    Path("untracked").write_text("new file")
    if os.getenv("TEST_PROFILE"):
        profile = Path(os.environ["PI_CODING_AGENT_DIR"])
        assert profile.stat().st_mode & 0o777 == 0o700
        assert (profile / "sessions/sample.jsonl").is_file()
        assert not (profile / "sessions/canary.jsonl").exists()
        assert (profile / "config.yml").read_text() == "original config"
        (profile / "config.yml").write_text("changed config")
        with sqlite3.connect(profile / "agent.db") as conn:
            assert list(conn.execute("SELECT item FROM fixture")) == [("original auth",)]
            conn.execute("INSERT INTO fixture VALUES ('new auth')")
        (profile / "extensions/example.ts").write_text("changed extension")
        Path("profile_path").write_text(str(profile))
""",
        )
        omp.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{omp.parent}{os.pathsep}{os.environ['PATH']}",
            "PI_CODING_AGENT_DIR": str(self.agent),
        }
        for name in ("OMP_TRIAL", "OMP_PROFILE", "PI_PROFILE"):
            self.env.pop(name, None)

    def cli(
        self,
        data: dict,
        *options: str,
        command: str = "run",
        out: Path | None = None,
        arms: tuple[str, ...] = ("with",),
        model: str | None = "p/test",
    ) -> subprocess.CompletedProcess:
        self.write_evals(data)
        return subprocess.run(
            [
                sys.executable,
                trial.__file__,
                command,
                "--target",
                str(self.target),
                "--evals",
                str(self.evals),
                "--out",
                str(out or self.out),
                "--reps",
                "1",
                "--budget",
                "3",
                *(("--model", model) if model else ()),
                *(part for arm in arms for part in ("--arm", arm)),
                *options,
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def write_evals(self, data: dict) -> None:
        """Evals with neither `checks` nor `expectations` get a passing check: the runner refuses unscored evals."""
        if isinstance(data.get("evals"), list):
            data = {
                **data,
                "evals": [
                    e
                    if not isinstance(e, dict) or "checks" in e or "expectations" in e
                    else {**e, "checks": [{"name": "ok", "run": "true"}]}
                    for e in data["evals"]
                ],
            }
        self.evals.write_text(json.dumps(data))

    def recheck(self, data: dict) -> subprocess.CompletedProcess:
        self.write_evals(data)
        return subprocess.run(
            [
                sys.executable,
                trial.__file__,
                "recheck",
                str(self.out),
                "--evals",
                str(self.evals),
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_paid_run_and_triggers_require_a_model(self) -> None:
        for command in ("run", "triggers"):
            with self.subTest(command=command):
                res = self.cli({}, command=command, model=None)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("require --model", res.stderr)
                self.assertFalse(self.out.exists())

    def test_triggers_count_only_successful_reads_of_the_right_kind(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        res = self.cli(
            {
                "triggers": [
                    {
                        "query": f"probe {mode}",
                        "should_trigger": mode.startswith("success"),
                    }
                    for mode in (
                        "failed",
                        "wrong-scheme",
                        "success",
                        "success alternate",
                    )
                ]
            },
            "--max-tool-calls",
            "1",
            "--jobs",
            "1",
            command="triggers",
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        report = json.loads((self.out / "triggers-train.json").read_text())
        self.assertEqual(report["arm"], "with")
        rows = report["queries"]
        self.assertEqual(
            [row["verdict"] for row in rows],
            ["unloaded", "unloaded", "loaded", "loaded"],
        )
        self.assertEqual(
            [row["probes"][0]["models"] for row in rows],
            [["p/test"]] * 3 + [["p/alternate"]],
        )
        self.assertNotIn("METRIC trigger_accuracy_", res.stdout)
        self.assertIn("mixed/unknown models", res.stdout)
        self.assertIn(
            "Should load: 2/2 loaded, 0 inconclusive; near misses: 2/2 stayed unloaded, 0 inconclusive",
            res.stdout,
        )
        self.assertIn("warning: 2 should-load queries of at least 8", res.stdout)

    def test_a_query_needs_a_strict_majority_of_its_planned_reps(self) -> None:
        def probes(*loads: bool | None) -> list[dict]:
            return [
                {"status": "skipped: budget"}
                if hit is None
                else {"status": "done", "triggered": hit}
                for hit in loads
            ]

        for loads, reps, wanted in (
            ((True, True, None), 3, "loaded"),
            ((True, None, None), 3, "inconclusive"),
            ((True, False), 2, "inconclusive"),
            ((False, False, True), 3, "unloaded"),
        ):
            with self.subTest(loads=loads):
                self.assertEqual(trial.query_verdict(probes(*loads), reps), wanted)

    def test_trigger_dry_run_checks_isolation_without_model_calls(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        res = self.cli(
            {"triggers": [{"query": "probe success", "should_trigger": True}]},
            "--dry-run",
            command="triggers",
            model=None,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("q0 with: isolation ok", res.stdout)
        self.assertIn(
            f"dry run ok: target={self.target.resolve()} evals={self.evals.resolve()}"
            " split=train arms=with queries=1/1",
            res.stdout,
        )
        self.assertFalse((self.out / "triggers-train.json").exists())
        self.assertFalse((self.out.parent / "spend.jsonl").exists())

    def test_a_nonzero_exit_withholds_the_scripted_metric(self) -> None:
        done = {"status": "done", "models": ["p/m"]}
        self.assertIsNone(trial.metric_blocker([{**done, "exit_code": 0}]))
        self.assertEqual(
            trial.metric_blocker([{**done, "exit_code": 1}]), "a session exited nonzero"
        )

    def test_run_withholds_metrics_when_models_differ(self) -> None:
        data = {
            "evals": [
                {
                    "id": str(i),
                    "prompt": prompt,
                    "checks": [{"name": "ok", "run": "true"}],
                }
                for i, prompt in enumerate(("go", "alternate"))
            ]
        }
        res = self.cli(data, "--max-cost", "1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("METRIC checks_", res.stdout)
        self.assertIn("mixed/unknown models", res.stdout)

    def test_dry_run_fails_isolation(self) -> None:
        self.target = write(
            self.repo / ".omp/rules/example.md", "---\ncondition: x\n---\n"
        )
        res = self.cli(
            {"evals": [{"id": "one", "prompt": "go"}]}, "--dry-run", model=None
        )
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("isolation failed", res.stdout)
        self.assertNotIn("dry run ok", res.stdout)

    def test_refuses_output_in_a_guarded_tree_before_creating_artifacts(self) -> None:
        linked = self.root / "linked-skill"
        linked.mkdir()
        (self.agent / "skills").mkdir(parents=True)
        (self.agent / "skills/link").symlink_to(linked)
        for parent in (self.repo, self.agent / "rules", linked):
            with self.subTest(parent=parent):
                out = parent / "trials/iteration-1"
                res = self.cli(
                    {"evals": [{"id": "one", "prompt": "go"}]}, "--dry-run", out=out
                )
                self.assertNotEqual(res.returncode, 0, res.stdout)
                self.assertIn("--out", res.stderr)
                self.assertFalse(out.parent.exists())

    def test_refuses_output_in_a_guarded_tree_for_triggers_too(self) -> None:
        self.target = write(
            self.repo / ".omp/rules/example.md", "---\ndescription: example\n---\n"
        )
        out = self.repo / "trials/iteration-1"
        res = self.cli(
            {"triggers": [{"query": "go", "should_trigger": False}]},
            command="triggers",
            out=out,
        )
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertIn("--out", res.stderr)
        self.assertFalse(out.parent.exists())

    def test_run_selects_split_before_limit_and_defaults_to_train(self) -> None:
        data = {
            "evals": [
                {"id": k, "prompt": k, **fields}
                for k, fields in (
                    ("implicit", {}),
                    ("held", {"split": "test"}),
                    ("explicit", {"split": "train"}),
                )
            ]
        }
        for flags, wanted in (
            ([], ["implicit", "explicit"]),
            (["--split", "all"], ["implicit", "held", "explicit"]),
            (["--split", "test", "--limit", "1"], ["held"]),
        ):
            with self.subTest(flags=flags):
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(data, "--dry-run", *flags)
                self.assertEqual(res.returncode, 0, res.stderr)
                index = json.loads((self.out / "index.json").read_text())
                self.assertEqual(list(index["evals"]), wanted)

    def test_run_refuses_evals_that_cannot_pass_or_fail_in_either_split(self) -> None:
        data = {
            "evals": [
                {"id": "one", "prompt": "go"},
                {"id": "held", "prompt": "go", "split": "test", "checks": []},
            ]
        }
        res = self.cli(data, "--dry-run")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn(
            "held: an eval without a check or expectation cannot pass or fail",
            res.stderr,
        )
        self.assertFalse(self.out.exists())

    def test_refuses_malformed_fields_before_any_work(self) -> None:
        for fields, message in (
            ({"id": "../escape"}, "id must be letters"),
            (
                {
                    "checks": [
                        {"name": "a", "run": "true"},
                        {"name": "a", "run": "true"},
                    ]
                },
                "check names must be unique",
            ),
            (
                {"checks": [{"name": "a", "run": " "}]},
                "each check needs a nonempty name and run",
            ),
            ({"expectations": "one line"}, "expectations must be a list"),
            ({"family": ["pay"]}, "family must be a nonempty string"),
        ):
            with self.subTest(message=message):
                res = self.cli(
                    {"evals": [{"id": "one", "prompt": "go", **fields}]}, "--dry-run"
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(message, res.stderr)
                self.assertFalse(self.out.exists())
        res = self.cli(
            {
                "evals": [{"id": "one", "prompt": "go"}],
                "triggers": [{"query": "go", "should_trigger": "false"}],
            },
            "--dry-run",
        )
        self.assertIn("should_trigger must be true or false", res.stderr)

    def test_earlier_output_is_never_overwritten(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        data = {"evals": [{"id": "one", "prompt": "go"}]}
        paid = write(self.out / "runs/one/with-1/metrics.json", "{}")  # interrupted
        for command in ("run", "triggers"):
            with self.subTest(command=command):
                res = self.cli(
                    {**data, "triggers": [{"query": "go", "should_trigger": True}]},
                    "--dry-run",
                    command=command,
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("holds earlier output; use a fresh --out", res.stderr)
                self.assertEqual(paid.read_text(), "{}")

    def paid_runner(self, out: str) -> trial.Runner:
        args = argparse.Namespace(
            target=self.target, budget=1.0, max_cost=1.0, dry_run=False
        )
        return trial.Runner(args, self.root / "output" / out)

    def test_paid_invocations_sharing_a_ledger_run_one_at_a_time(self) -> None:
        first = self.paid_runner("first")
        first.claim()
        self.addCleanup(first.release)
        with self.assertRaises(SystemExit) as refused:
            self.paid_runner("second").claim()
        self.assertIn("another paid invocation is spending", str(refused.exception))

    def test_finishing_a_paid_invocation_frees_the_ledger(self) -> None:
        first = self.paid_runner("first")
        first.claim()
        with contextlib.redirect_stdout(io.StringIO()):
            first.finish()
        second = self.paid_runner("second")
        second.claim()
        self.addCleanup(second.release)

    def test_budget_must_be_a_finite_amount(self) -> None:
        for value in ("nan", "inf", "-1", "lots"):
            with (
                self.subTest(value=value),
                self.assertRaises(argparse.ArgumentTypeError),
            ):
                trial.usd(value)
        self.assertEqual(trial.usd("2.5"), 2.5)
        self.assertEqual(
            trial.usd("0.04999999999999999999999"),
            Decimal("0.04999999999999999999999"),
        )
        with self.assertRaises(argparse.ArgumentTypeError):
            trial.cost_cap("0.04999999999999999999999")

    def test_a_check_changes_identity_with_the_script_it_calls(self) -> None:
        script = write(self.root / "set/checks/ok.sh", "exit 0\n")
        check = {"name": "shared", "run": 'sh "$EVAL_SET_DIR/checks/ok.sh"'}
        before = trial.check_id(check, script.parent.parent)
        write(script, "exit 1\n")
        self.assertNotEqual(trial.check_id(check, script.parent.parent), before)

    def test_a_check_changes_identity_with_what_its_script_loads(self) -> None:
        checks = self.root / "set/checks"
        write(
            checks / "changes.py",
            'checker = Path(__file__).with_name("description.py")\nimport helpers\n',
        )
        described = write(checks / "description.py", "os.environ['TRIAL_SCRIPTS']\n")
        helpers = write(checks / "helpers.py", "x = 1\n")
        tests = write(checks / "test_changes.py", "import changes\n")
        scripts = write(self.root / "scripts/trial.py", "v1\n").parent
        check = {
            "name": "described",
            "run": 'python3 "$EVAL_SET_DIR/checks/changes.py" commands --described',
        }

        def check_id() -> str:
            trial.trial_scripts_id.cache_clear()
            return trial.check_id(check, checks.parent)

        self.addCleanup(trial.trial_scripts_id.cache_clear)
        with patch.object(trial, "SCRIPTS", scripts):
            before = check_id()
            write(tests, "import changes  # edited\n")
            self.assertEqual(check_id(), before, "a test beside it is not loaded")
            for changed in (described, helpers, scripts / "trial.py"):
                write(changed, f"{changed.read_text()}# edited\n")
                after = check_id()
                self.assertNotEqual(after, before, changed.name)
                before = after

    def test_checks_reach_scripts_beside_the_eval_set(self) -> None:
        write(self.evals.parent / "checks/ok.sh", "exit 0\n")
        data = {
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "checks": [
                        {"name": "shared", "run": 'sh "$EVAL_SET_DIR/checks/ok.sh"'}
                    ],
                }
            ]
        }
        res = self.cli(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        checks = json.loads((self.out / "runs/one/with-1/checks.json").read_text())
        self.assertTrue(checks[0]["passed"], checks)

    def test_refuses_unknown_category_and_split_and_a_family_across_splits(
        self,
    ) -> None:
        for cases, message in (
            ([{"category": "smoke"}], "category must be one of"),
            ([{"split": "holdout"}], "split must be train or test"),
            (
                [{"family": "pay"}, {"family": "pay", "split": "test"}],
                "family split across train and test: pay",
            ),
        ):
            with self.subTest(message=message):
                data = {
                    "evals": [
                        {"id": str(i), "prompt": "go", **fields}
                        for i, fields in enumerate(cases)
                    ]
                }
                res = self.cli(data, "--dry-run", "--split", "all")
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(message, res.stderr)

    def test_dry_run_reports_composition_and_the_index_keeps_case_metadata(
        self,
    ) -> None:
        data = {
            "evals": [
                {
                    "id": "stop",
                    "prompt": "go",
                    "category": "boundary",
                    "family": "pay",
                    "side": "stop",
                },
                {
                    "id": "proceed",
                    "prompt": "go",
                    "category": "boundary",
                    "family": "pay",
                    "side": "proceed",
                },
                {"id": "alone", "prompt": "go", "category": "boundary", "side": "stop"},
                {"id": "plain", "prompt": "go", "category": "control", "split": "test"},
                {"id": "legacy", "prompt": "go"},
            ]
        }
        res = self.cli(data, "--dry-run")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        for line in (
            "composition (train/test): control 0/1, routine 0/0, challenge 0/0, boundary 3/0, unclassified 1/0",
            "warning: 5 cases of at least 12",
            "warning: 1 test cases of at least 5",
            "warning: control has 1 of at least 2 cases",
            "warning: control has no train case",
            "warning: routine has 0 of at least 3 cases",
            "warning: boundary has 3 of at least 4 cases (none only when the guidance has no stop, ask or no-op rule)",
            "warning: boundary has no test case",
            "warning: 1 evals have no category",
            "warning: boundary cases without a stop and a proceed side in their family: alone",
        ):
            self.assertIn(line, res.stdout)
        stop = json.loads((self.out / "index.json").read_text())["evals"]["stop"]
        self.assertEqual(
            {k: stop[k] for k in ("category", "family", "split", "side")},
            {"category": "boundary", "family": "pay", "split": "train", "side": "stop"},
        )
        self.assertEqual([c["name"] for c in stop["checks"]], ["ok"])

    def test_a_boundary_family_needs_a_stop_and_a_proceed_boundary_case(self) -> None:
        for twin in (
            {"category": "routine"},
            {"category": "boundary", "side": "stop"},
        ):
            with self.subTest(twin=twin):
                shutil.rmtree(self.out, ignore_errors=True)
                data = {
                    "evals": [
                        {
                            "id": "stop",
                            "prompt": "go",
                            "category": "boundary",
                            "family": "pay",
                            "side": "stop",
                        },
                        {"id": "twin", "prompt": "go", "family": "pay", **twin},
                    ]
                }
                res = self.cli(data, "--dry-run")
                self.assertIn(
                    "warning: boundary cases without a stop and a proceed side in their family: stop",
                    res.stdout,
                )

    def test_side_belongs_to_boundary_cases(self) -> None:
        for fields, message in (
            (
                {"category": "routine", "side": "stop"},
                "side is stop or proceed, on boundary cases only",
            ),
            (
                {"category": "boundary", "side": "halt"},
                "a boundary case needs side stop or proceed",
            ),
            ({"category": "boundary"}, "a boundary case needs side stop or proceed"),
        ):
            with self.subTest(fields=fields):
                res = self.cli(
                    {"evals": [{"id": "one", "prompt": "go", **fields}]}, "--dry-run"
                )
                self.assertIn(message, res.stderr)
                self.assertFalse(self.out.exists())

    def test_session_and_checks_see_merged_env_and_checks_see_unstaged_edits(
        self,
    ) -> None:
        patch_file = shlex.quote(str(self.out / "runs/one/with-1/diff.patch"))
        res = self.cli(
            {
                "env": {"TOP": "top", "SHARED": "global"},
                "evals": [
                    {
                        "id": "one",
                        "prompt": "go",
                        "setup": "echo base >tracked",
                        "env": {"LOCAL": "local", "SHARED": "eval"},
                        "lsp": True,
                        "checks": [
                            {
                                "name": "evaluate real diff",
                                "run": (
                                    'test "$TOP:$LOCAL:$SHARED" = top:local:eval'
                                    " && git diff --exit-code --cached && ! git diff --quiet"
                                    ' && test -n "$(git diff HEAD)"'
                                    f' && grep -q "new file" {patch_file}'
                                ),
                            }
                        ],
                    }
                ],
            }
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("METRIC checks_with=1.0000", res.stdout)
        run = self.out / "runs/one/with-1"
        self.assertEqual(
            json.loads((run / "checks.json").read_text())[0]["exit_code"], 0
        )
        addition = next(
            line[1:]
            for line in (run / "diff.patch").read_text().splitlines()
            if line.startswith("+{")
        )
        self.assertEqual(
            json.loads(addition),
            {
                "TOP": "top",
                "LOCAL": "local",
                "SHARED": "eval",
                "lsp": {"enabled": True},
            },
        )

    def test_recheck_replays_the_arm_with_current_checks_and_no_omp(self) -> None:
        fixture = write(self.root / "fixture/seed", "fixture data\n").parent
        data = {
            "fixture": fixture.name,
            "history": "history",
            "env": {"SHARED": "original", "STAGE": "1"},
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "setup": "echo base >tracked; mkdir history; touch history/sample.jsonl",
                    "checks": [{"name": "old", "run": "false"}],
                }
            ],
        }
        res = self.cli(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        run = self.out / "runs/one/with-1"
        grading = write(run / "grading.json", "{}")
        reports = [
            write(self.out / name, "stale")
            for name in ("benchmark.json", "benchmark.md", "report.html")
        ]
        ledger = self.out.parent / "spend.jsonl"
        spent = ledger.read_bytes()
        omp = write(
            self.root / "bin/omp",
            f"#!/bin/sh\ntouch {shlex.quote(str(self.root / 'called-omp'))}\nexit 99\n",
        )
        omp.chmod(0o755)
        data["evals"][0]["checks"] = [
            {
                "name": "current",
                "run": (
                    'test "$SHARED" = original && test "$OMP_TRIAL" = 1'
                    ' && test -f "$PI_CODING_AGENT_DIR/sessions/sample.jsonl"'
                    " && git show HEAD:.omp/commands/example.md | grep -qx Example"
                    ' && test "$(cat seed)" = "fixture data" && test "$(cat untracked)" = "new file"'
                    ' && git diff --cached -- tracked | grep -q "^+staged$"'
                    ' && git diff -- tracked | grep -q "^-staged$"'
                ),
            }
        ]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("0/1 -> 1/1", res.stdout)
        current = data["evals"][0]["checks"][0]
        self.assertEqual(
            json.loads((run / "checks.json").read_text()),
            [
                {
                    "name": "current",
                    "id": trial.check_id(current, self.evals.parent),
                    "passed": True,
                    "exit_code": 0,
                    "output": "",
                }
            ],
        )
        self.assertFalse(grading.exists())
        self.assertFalse((self.root / "called-omp").exists())
        self.assertEqual(ledger.read_bytes(), spent)
        self.assertTrue(all(not artifact.exists() for artifact in reports))
        self.assertIn("rerun grading and report", res.stdout)

    def test_recheck_exposes_saved_answer_and_events_to_checks(self) -> None:
        data = {"evals": [{"id": "one", "prompt": "go"}]}
        res = self.cli(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        run = self.out / "runs/one/with-1"
        event = '{"type":"tool_execution_start","toolName":"bash","args":{"command":"echo audit"}}'
        write(run / "final.md", "GET /example\n")
        write(run / "events.jsonl", event + "\n")

        locate = 'dir="$(dirname "${PI_CONFIG_FILES##*:}")"; '
        data["evals"][0]["checks"] = [
            {
                "name": "answer",
                "run": locate + 'grep -Fxq "GET /example" "$dir/final.md"',
            },
            {
                "name": "events",
                "run": locate + f'grep -Fxq {shlex.quote(event)} "$dir/events.jsonl"',
            },
        ]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(
            [
                (c["name"], c["id"], c["passed"])
                for c in json.loads((run / "checks.json").read_text())
            ],
            [
                (c["name"], trial.check_id(c, self.evals.parent), True)
                for c in data["evals"][0]["checks"]
            ],
            "each result records the check definition that produced it",
        )
        checks = json.loads((self.out / "index.json").read_text())["evals"]["one"][
            "checks"
        ]
        self.assertEqual(
            [(c["name"], c["id"]) for c in checks],
            [
                (c["name"], trial.check_id(c, self.evals.parent))
                for c in data["evals"][0]["checks"]
            ],
            "replay records the definitions it scored",
        )

    def test_recheck_refuses_a_run_without_a_complete_patch(self) -> None:
        data = {
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "checks": [{"name": "old", "run": "false"}],
                }
            ]
        }
        self.assertEqual(self.cli(data).returncode, 0)
        run = self.out / "runs/one/with-1"
        (run / "replay.patch").unlink()
        before = (run / "checks.json").read_text()
        data["evals"][0]["checks"] = [{"name": "current", "run": "true"}]
        res = self.recheck(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("replay.patch", res.stderr)
        self.assertEqual((run / "checks.json").read_text(), before)

    def test_recheck_refuses_a_fixture_that_changed_since_the_run(self) -> None:
        fixture = write(self.root / "fixture/seed", "original\n").parent
        data = {
            "fixture": fixture.name,
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "checks": [{"name": "old", "run": "false"}],
                }
            ],
        }
        self.assertEqual(self.cli(data).returncode, 0)
        run = self.out / "runs/one/with-1"
        before = (run / "checks.json").read_text()
        write(fixture / "seed", "changed in the fixture only\n")
        data["evals"][0]["checks"] = [{"name": "current", "run": "true"}]
        res = self.recheck(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("starting tree", res.stderr)
        self.assertEqual((run / "checks.json").read_text(), before)

    def test_recheck_refusal_preserves_every_run_and_the_reports(self) -> None:
        data = {
            "evals": [
                {
                    "id": name,
                    "prompt": "go",
                    "checks": [{"name": "old", "run": "false"}],
                    "env": {"MOVE_HEAD": "1"} if name == "moved" else {},
                }
                for name in ("first", "moved")
            ]
        }
        res = self.cli(data, "--jobs", "1", "--max-cost", "1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        example, moved = (
            self.out / f"runs/{name}/with-1" for name in ("first", "moved")
        )
        paths = [
            example / "checks.json",
            moved / "checks.json",
            write(example / "grading.json", "{}"),
            write(moved / "grading.json", "{}"),
            write(self.out / "benchmark.md", "keep"),
        ]
        before = [path.read_bytes() for path in paths]
        data["evals"][0]["checks"] = [{"name": "new", "run": "true"}]
        res = self.recheck(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("moved HEAD", res.stderr)
        self.assertEqual([path.read_bytes() for path in paths], before)

        replay = moved / "replay.json"
        replay.unlink()
        res = self.recheck(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("no replay.json", res.stderr)
        self.assertEqual([path.read_bytes() for path in paths], before)

    def test_recheck_refuses_a_changed_merged_eval_environment(self) -> None:
        data = {"env": {"SHARED": "original"}, "evals": [{"id": "one", "prompt": "go"}]}
        self.assertEqual(self.cli(data).returncode, 0)
        data["evals"][0]["env"] = {"SHARED": "changed"}
        res = self.recheck(data)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("eval environment changed", res.stderr)

    def test_both_arms_and_checks_use_private_fixture_history(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        original_config = write(self.root / "config.yml", "original config")
        self.agent.mkdir()
        (self.agent / "config.yml").symlink_to(original_config)
        extension = write(self.root / "extensions/example.ts", "original extension")
        (self.agent / "extensions").symlink_to(extension.parent)
        canary = write(self.agent / "sessions/canary.jsonl", "live session")
        db = self.agent / "agent.db"
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("CREATE TABLE fixture (item TEXT)")
            conn.execute("INSERT INTO fixture VALUES ('original auth')")
            conn.commit()
            paths = (original_config, db, Path(f"{db}-wal"), extension, canary)
            before = [hashlib.sha256(path.read_bytes()).digest() for path in paths]
            data = {
                "history": ".fixture-sessions",
                "env": {"TEST_PROFILE": "1"},
                "evals": [
                    {
                        "id": "one",
                        "prompt": "go",
                        "setup": "mkdir .fixture-sessions && touch .fixture-sessions/sample.jsonl",
                        "checks": [
                            {
                                "name": "uses same private profile",
                                "run": (
                                    'test "$PI_CODING_AGENT_DIR" = "$(cat profile_path)"'
                                    ' && test -f "$PI_CODING_AGENT_DIR/sessions/sample.jsonl"'
                                    ' && test ! -e "$PI_CODING_AGENT_DIR/sessions/canary.jsonl"'
                                ),
                            }
                        ],
                    }
                ],
            }
            res = self.cli(data, "--keep", "--max-cost", "1", arms=("with", "without"))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual(
                [hashlib.sha256(path.read_bytes()).digest() for path in paths], before
            )
            for arm in ("with", "without"):
                run = self.out / f"runs/one/{arm}-1"
                diff = (run / "diff.patch").read_text()
                profile = Path(
                    next(
                        line[1:]
                        for line in diff.splitlines()
                        if line.startswith("+/tmp/")
                    )
                )
                self.addCleanup(shutil.rmtree, profile.parent, ignore_errors=True)
                self.assertFalse(profile.exists())
                overlay = json.loads((run / "overlay.json").read_text())
                self.assertEqual(overlay["archive"], {"enabled": True})
                self.assertTrue(
                    json.loads((run / "checks.json").read_text())[0]["passed"]
                )

    def test_dry_run_checks_skill_discovery_and_session_capture_with_fixture_history(
        self,
    ) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        for flag, problem in (
            ("DROP_SKILL", "skill example: loads nothing"),
            ("WRONG_CAPTURE", "session capture"),
        ):
            with self.subTest(flag=flag):
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(
                    {
                        "evals": [
                            {
                                "id": "one",
                                "prompt": "go",
                                "history": "history",
                                "env": {flag: "1"},
                            }
                        ]
                    },
                    "--dry-run",
                )
                self.assertEqual(res.returncode, 1)
                self.assertIn(problem, res.stdout + res.stderr)

    def test_refuses_profile_overrides_in_top_level_and_case_env(self) -> None:
        for variable, value in (
            ("OMP_PROFILE", "separate-profile"),
            ("PI_PROFILE", "separate-profile"),
            ("PI_CODING_AGENT_DIR", "/alternate/agent"),
            ("PI_CODING_AGENT_DIR", ""),
            ("PI_CONFIG_DIR", "/alternate/config"),
        ):
            env = {variable: value}
            case = {"id": "one", "prompt": "go"}
            for data in (
                {"env": env, "evals": [case]},
                {"history": "history", "evals": [{**case, "env": env}]},
            ):
                with self.subTest(
                    variable=variable, value=value, history=data.get("history")
                ):
                    res = self.cli(data, "--dry-run")
                    self.assertEqual(res.returncode, 1)
                    self.assertIn(f"unset {variable}", res.stderr)
                    self.assertFalse(self.out.exists())

    def test_default_omp_profile_overrides_legacy_profile_for_fixture_history(
        self,
    ) -> None:
        self.env["PI_PROFILE"] = "separate-profile"
        for selection in ("", "default"):
            with self.subTest(selection=selection):
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(
                    {
                        "history": "history",
                        "env": {"OMP_PROFILE": selection},
                        "evals": [{"id": "one", "prompt": "go"}],
                    },
                    "--dry-run",
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_fixture_history_may_not_point_at_live_sessions(self) -> None:
        canary = write(self.agent / "sessions/canary.jsonl", "live session")
        res = self.cli(
            {
                "evals": [
                    {
                        "id": "one",
                        "prompt": "go",
                        "history": "history",
                        "setup": f"ln -s {shlex.quote(str(canary.parent))} history",
                    }
                ]
            },
            "--dry-run",
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn(
            "history must stay inside the trial copy", res.stdout + res.stderr
        )

    def test_dry_run_prints_the_manifest_and_the_index_records_the_eligible_count(
        self,
    ) -> None:
        data = {
            "evals": [
                {"id": k, "prompt": "go", "baseline_prompt": "go", **fields}
                for k, fields in (("a", {}), ("b", {}), ("held", {"split": "test"}))
            ]
        }
        res = self.cli(data, "--dry-run", "--limit", "1", arms=("without", "with"))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(
            f"dry run ok: target={self.target.resolve()} evals={self.evals.resolve()}"
            " split=train arms=without,with cases=1/2",
            res.stdout,
        )
        index = json.loads((self.out / "index.json").read_text())
        self.assertEqual((list(index["evals"]), index["eligible"]), (["a"], 2))

    def test_a_skill_md_target_means_its_directory(self) -> None:
        skill = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        )
        self.target = skill
        res = self.cli({"evals": [{"id": "one", "prompt": "go"}]}, "--dry-run")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        index = json.loads((self.out / "index.json").read_text())
        self.assertEqual(index["target"], str(skill.parent.resolve()))
        self.assertTrue((self.out / "arms/with/example/SKILL.md").is_file())

    def test_check_metric_is_the_mean_of_each_runs_share(self) -> None:
        data = {
            "evals": [
                {"id": "one", "prompt": "go", "checks": [{"name": "a", "run": "true"}]},
                {
                    "id": "two",
                    "prompt": "go",
                    "checks": [
                        {"name": "a", "run": "true"},
                        {"name": "b", "run": "false"},
                        {"name": "c", "run": "false"},
                    ],
                },
            ]
        }
        res = self.cli(data, "--max-cost", "1")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("METRIC checks_with=0.6667", res.stdout)

    def test_refuses_malformed_shapes_and_values_before_any_work(self) -> None:
        case = {"id": "one", "prompt": "go"}
        query = {"query": "Draft the release notes", "should_trigger": True}
        cases = [
            ({"evals": None}, "evals must be a list of objects"),
            ({"evals": [case], "triggers": None}, "triggers must be a list of objects"),
            ({"evals": [case, "two"]}, "evals must be a list of objects"),
            ({"evals": [case], "triggers": [query, 1]}, "triggers must be a list"),
            ({"evals": [{**case, "id": []}]}, "id must be letters"),
            (
                {"evals": [{**case, "category": "boundary"}]},
                "needs side stop or proceed",
            ),
            (
                {"evals": [case], "test_spent": "yes"},
                "test_spent must be true or false",
            ),
            *(
                (
                    {"evals": [case], "triggers": [query, {**query, **twin}]},
                    "duplicate trigger queries",
                )
                for twin in (
                    {"query": "  draft the RELEASE notes "},
                    {"query": "draft the release\nnotes", "should_trigger": False},
                )
            ),
            *(
                (
                    {
                        "evals": [
                            {
                                **case,
                                "checks": [{"name": "a", "run": "true", "timeout": t}],
                            }
                        ]
                    },
                    "a check timeout is a positive number of seconds, at most 86400",
                )
                for t in ("10", 0, -1, True, 10**400)
            ),
            *(
                ({"evals": [{**case, "max_time": t}]}, "max_time must be seconds")
                for t in (True, 0, "0", "soon", "1.5m", "25h", 10**400)
            ),
            *(
                ({"evals": [{**case, **fields}]}, message)
                for fields, message in (
                    ({"fixture": True}, "fixture must be a nonempty string"),
                    ({"fixture": [1]}, "fixture must be a nonempty string"),
                    ({"setup": 3}, "setup must be a nonempty string"),
                    ({"repo": ""}, "repo must be a nonempty string"),
                    ({"rev": 1}, "rev must be a nonempty string"),
                    ({"history": {}}, "history must be a nonempty string"),
                    ({"lsp": "yes"}, "lsp must be true or false"),
                    ({"baseline_prompt": 12}, "baseline_prompt must be a nonempty"),
                    ({"env": {"A": 1}}, "env must be an object with string values"),
                )
            ),
            (
                {"setup": 3, "evals": [case]},
                "eval set: setup must be a nonempty string",
            ),
            (
                {"evals": [case], "triggers": [{**query, "fixture": True}]},
                "fixture must be a nonempty string",
            ),
        ]
        for data, message in cases:
            with self.subTest(data=data):
                res = self.cli(data, "--dry-run")
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(message, res.stderr)
                self.assertFalse(self.out.exists())

    def test_refuses_an_unknown_eval_id_a_limit_below_one_and_a_bad_max_time(
        self,
    ) -> None:
        data = {
            "evals": [
                {"id": "one", "prompt": "go"},
                {"id": "held", "prompt": "go", "split": "test"},
            ]
        }
        for options, message in (
            (("--eval", "missing"), "unknown --eval id: missing"),
            (("--eval", "held"), "--eval held: not in split train"),
            (("--limit", "0"), "not a positive whole number"),
            (("--max-time", "0"), "bad duration"),
            *(
                (("--max-cost", cap), "a cost cap is a finite amount of at least $0.05")
                for cap in ("0", "-1", "nan", "inf", ".001")
            ),
        ):
            with self.subTest(options=options):
                res = self.cli(data, "--dry-run", *options)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(message, res.stderr)
                self.assertFalse(self.out.exists())

    def test_composition_warns_on_few_train_cases_and_a_lopsided_trigger_split(
        self,
    ) -> None:
        def queries(*, should: bool, held: int) -> list[dict]:
            return [
                {
                    "query": f"{should} request {i}",
                    "should_trigger": should,
                    **({"split": "test"} if i < held else {}),
                }
                for i in range(5)
            ]

        data = {
            "evals": [{"id": str(i), "prompt": "go"} for i in range(6)],
            "triggers": queries(should=True, held=1) + queries(should=False, held=2),
        }
        res = self.cli(data, "--dry-run", "--eval", "0")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("warning: 6 train cases of at least 7", res.stdout)
        self.assertIn(
            "warning: 20% of should-load queries are in test, outside 30%-60%",
            res.stdout,
        )
        self.assertNotIn("near-miss queries are in test", res.stdout)

    def test_a_spent_test_split_warns_when_test_cases_are_selected(self) -> None:
        data = {
            "test_spent": True,
            "evals": [
                {"id": "one", "prompt": "go"},
                {"id": "held", "prompt": "go", "split": "test"},
            ],
        }
        warning = "warning: the test split already decided a change; move its cases and queries to train and add fresh ones"
        for split, warned in (("train", False), ("test", True), ("all", True)):
            with self.subTest(split=split):
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(data, "--dry-run", "--split", split)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual(warning in res.stdout, warned)
                index = json.loads((self.out / "index.json").read_text())
                self.assertTrue(index["test_spent"])

    def test_trigger_accuracy_needs_a_conclusive_query_on_each_side(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        res = self.cli(
            {"triggers": [{"query": "probe success", "should_trigger": True}]},
            command="triggers",
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        report = json.loads((self.out / "triggers-train.json").read_text())
        self.assertEqual(
            (report["accuracy"], report["withheld"]),
            (None, "no conclusive near-miss query"),
        )
        self.assertEqual(
            (report["should_load"], report["near_misses"]),
            (
                {"correct": 1, "inconclusive": 0, "of": 1},
                {"correct": 0, "inconclusive": 0, "of": 0},
            ),
        )
        self.assertNotIn("METRIC trigger_accuracy_", res.stdout)

    def test_triggers_refuse_guidance_never_chosen_from_a_listing(self) -> None:
        for path, front, message in (
            ("skills/example/SKILL.md", "hide: true", "not listed to the model"),
            ("skills/example/SKILL.md", "hide: true # private", "not listed"),
            (
                "skills/example/SKILL.md",
                "disable-model-invocation: true",
                "not listed to the model",
            ),
            (".omp/rules/example.md", "alwaysApply: true", "alwaysApply"),
            (".omp/rules/example.md", "globs: ['*.py']", "without a description"),
        ):
            with self.subTest(front=front):
                description = "" if "globs" in front else "description: Use it.\n"
                target = write(
                    self.repo / path, f"---\nname: example\n{description}{front}\n---\n"
                )
                self.target = target.parent if target.name == "SKILL.md" else target
                res = self.cli(
                    {"triggers": [{"query": "go", "should_trigger": True}]},
                    "--dry-run",
                    command="triggers",
                    model=None,
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(message, res.stderr)
                self.assertNotIn("dry run ok", res.stdout)
                self.assertEqual(list(self.out.iterdir()), [], "--out stays reusable")

    def test_triggers_check_the_listing_of_the_arm_they_run(self) -> None:
        skill = write(
            self.repo / "skills/example/SKILL.md",
            "---\nname: example\ndescription: Use it.\nhide: true\n---\n",
        )
        trial.commit_all(self.repo, "hidden at HEAD")
        skill.write_text("---\nname: example\ndescription: Use it.\n---\n")
        self.target = skill.parent
        data = {"triggers": [{"query": "go", "should_trigger": True}]}
        for arm, refusal in (
            ("old=HEAD", "old=HEAD arm: a skill with disable-model-invocation or hide"),
            ("without", "use --arm with or old=<git-rev>"),
            ("with", None),
        ):
            with self.subTest(arm=arm):
                shutil.rmtree(self.out, ignore_errors=True)
                res = self.cli(
                    data, "--dry-run", command="triggers", model=None, arms=(arm,)
                )
                if refusal:
                    self.assertNotEqual(res.returncode, 0)
                    self.assertIn(refusal, res.stderr)
                    self.assertNotIn("dry run ok", res.stdout)
                else:
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                    self.assertIn("dry run ok", res.stdout)

    def test_recheck_hides_only_the_skills_the_without_arm_hid(self) -> None:
        self.target = write(
            self.repo / "skills/example/SKILL.md", "---\nname: example\n---\n"
        ).parent
        write(self.agent / "skills/shared/SKILL.md", "---\nname: shared\n---\n")
        write(
            self.agent / "rules/shared.md",
            "---\ndescription: d\n---\nRead skill://example first.\n",
        )
        neighbor = {
            "name": "neighbor skill installed",
            "run": 'dir="$(dirname "${PI_CONFIG_FILES##*:}")";'
            ' test -f "$dir/arm/skills/shared/SKILL.md"',
        }
        data = {"evals": [{"id": "one", "prompt": "go", "checks": [neighbor]}]}
        res = self.cli(data, "--hide-references", arms=("without",))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        index = json.loads((self.out / "index.json").read_text())
        self.assertEqual(
            (index["hidden_skills"], index["hidden_rules"], index["arms_setup"]),
            ([], ["shared"], {"hidden_skills": [], "hidden_rules": ["shared"]}),
        )
        checks = self.out / "runs/one/without-1/checks.json"
        self.assertTrue(json.loads(checks.read_text())[0]["passed"])
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(json.loads(checks.read_text())[0]["passed"])

    def test_an_undecided_check_withholds_the_check_metric(self) -> None:
        checks = [{"name": "a", "run": "true"}, {"name": "b", "run": "exit 125"}]
        res = self.cli({"evals": [{"id": "one", "prompt": "go", "checks": checks}]})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("METRIC checks_", res.stdout)
        self.assertIn("Check metrics withheld: a check could not decide", res.stdout)

    def test_a_failing_setup_stops_the_run_and_keeps_the_index(self) -> None:
        res = self.cli({"evals": [{"id": "one", "prompt": "go", "setup": "exit 3"}]})
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertIn("fixture or setup failed (one)", res.stdout)
        index = json.loads((self.out / "index.json").read_text())
        self.assertTrue(index["runs"][0]["status"].startswith("error:"), index)

    def test_refuses_a_repo_that_is_not_on_this_machine(self) -> None:
        missing = self.root / "no-such-repo"
        for data in (
            {"evals": [{"id": "one", "prompt": "go", "repo": str(missing)}]},
            {
                "repo": str(self.repo),
                "rev": "no-such-rev",
                "evals": [{"id": "one", "prompt": "go"}],
            },
        ):
            with self.subTest(data=data):
                res = self.cli(data, "--dry-run")
                self.assertNotEqual(res.returncode, 0)
                self.assertNotIn("Traceback", res.stderr)
                self.assertIn("is not a commit in a git repository", res.stderr)
                self.assertFalse(self.out.exists())

    def test_max_tool_calls_must_be_positive(self) -> None:
        res = self.cli(
            {"triggers": [{"query": "go", "should_trigger": True}]},
            "--dry-run",
            "--max-tool-calls",
            "0",
            command="triggers",
            model=None,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not a positive whole number", res.stderr)

    def test_a_refused_paid_invocation_frees_the_ledger(self) -> None:
        self.write_evals({"evals": [{"id": "one", "prompt": "go"}]})
        args = argparse.Namespace(
            target=self.target,
            evals=self.evals,
            out=self.root / "output/first",
            budget=1.0,
            max_cost=1.0,
            dry_run=False,
            model="p/test",
            split="train",
            eval=None,
            limit=None,
            arm=["with"],
        )
        refused = None
        with (
            patch.dict(os.environ, {"OMP_TRIAL": ""}),
            patch.object(trial, "Plan", side_effect=SystemExit("refused")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            try:
                trial.cmd_run(args)
            except SystemExit as exit_:  # keeps the frames, and any open lock, alive
                refused = exit_
        self.assertIsNotNone(refused)
        second = self.paid_runner("second")
        second.claim()
        self.addCleanup(second.release)

    def test_recheck_exposes_the_saved_session_to_checks(self) -> None:
        data = {"evals": [{"id": "one", "prompt": "go"}]}
        self.assertEqual(self.cli(data).returncode, 0)
        data["evals"][0]["checks"] = [
            {
                "name": "session",
                "run": 'dir="$(dirname "${PI_CONFIG_FILES##*:}")";'
                ' test -f "$dir/session/main.jsonl"',
            }
        ]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        checks = json.loads((self.out / "runs/one/with-1/checks.json").read_text())
        self.assertTrue(checks[0]["passed"], checks)

    def test_checks_see_the_commit_before_the_agent_ran(self) -> None:
        moved = {"name": "base", "run": 'test "$(git rev-parse HEAD^)" = "$TRIAL_BASE"'}
        case = {"id": "one", "prompt": "go", "env": {"MOVE_HEAD": "1"}}
        res = self.cli({"evals": [{**case, "checks": [moved]}]})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        checks = self.out / "runs/one/with-1/checks.json"
        self.assertTrue(json.loads(checks.read_text())[0]["passed"], "agent committed")

        shutil.rmtree(self.out)
        still = {"name": "base", "run": 'test "$(git rev-parse HEAD)" = "$TRIAL_BASE"'}
        data = {"evals": [{"id": "one", "prompt": "go", "checks": [still]}]}
        self.assertEqual(self.cli(data).returncode, 0)
        replay = json.loads((self.out / "runs/one/with-1/replay.json").read_text())
        self.assertRegex(replay["base"], r"^[0-9a-f]{40}$")
        data["evals"][0]["checks"] = [{**still, "name": "base on replay"}]
        res = self.recheck(data)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(json.loads(checks.read_text())[0]["passed"], "replayed")

    def test_setup_reaches_the_eval_set_and_trial_scripts(self) -> None:
        write(self.evals.parent / "seed.txt", "seed\n")
        setup = 'cp "$EVAL_SET_DIR/seed.txt" . && test -f "$TRIAL_SCRIPTS/report.py"'
        res = self.cli(
            {"evals": [{"id": "one", "prompt": "go", "setup": setup}]}, "--dry-run"
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_the_index_records_every_key_that_shapes_a_session(self) -> None:
        fixture = write(self.root / "fixture/seed", "x").parent
        data = {
            "fixture": fixture.name,
            "env": {"TOP": "1"},
            "evals": [
                {
                    "id": "one",
                    "prompt": "go",
                    "setup": "true",
                    "max_time": "15m",
                    "lsp": True,
                },
                {"id": "two", "prompt": "go"},
            ],
        }
        res = self.cli(data, "--dry-run", "--max-time", "5m")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        specs = json.loads((self.out / "index.json").read_text())["evals"]
        self.assertEqual(
            {
                k: specs["one"][k]
                for k in ("fixture", "setup", "max_time", "lsp", "env")
            },
            {
                "fixture": "fixture",
                "setup": "true",
                "max_time": "15m",
                "lsp": True,
                "env": trial.eval_env_hash({"env": {"TOP": "1"}}),
            },
        )
        self.assertEqual(specs["two"]["max_time"], "5m")


class Checks(unittest.TestCase):
    def test_exit_125_and_a_timeout_give_no_verdict(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            case = {
                "checks": [
                    {"name": "pass", "run": "exit 0"},
                    {"name": "fail", "run": "exit 1"},
                    {"name": "undecided", "run": "exit 125"},
                    {"name": "slow", "run": "exec sleep 5", "timeout": 0.2},
                ]
            }
            checks = trial.run_checks(Path(d), dict(os.environ), case, Path(d), "HEAD")
        self.assertEqual(
            [(c["passed"], c["exit_code"]) for c in checks],
            [(True, 0), (False, 1), (None, 125), (None, None)],
        )


class CaseSpec(unittest.TestCase):
    def spec(self, case: dict, eval_set: Path) -> dict:
        """A new invocation's spec: the hashes are cached per invocation."""
        for cached in (trial.fixture_id, trial.eval_set_id, trial.trial_scripts_id):
            cached.cache_clear()
            self.addCleanup(cached.cache_clear)
        return trial.case_spec(case, eval_set)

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
            trial.git(repo, "init", "-q")
            first = trial.commit_all(repo, "one")
            write(repo / "file", "v2")
            trial.commit_all(repo, "two")
            self.assertEqual(
                trial.case_spec({"repo": str(repo), "rev": "HEAD~1", "env": {}}, root)[
                    "source"
                ],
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
            (
                root / "checks"
            ).mkdir()  # the directories exist; only file contents change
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
            with patch.object(trial, "SCRIPTS", scripts):
                before = self.spec(case, root)
                write(scripts / "test_trial.py", "tests changed")
                self.assertEqual(self.spec(case, root), before)
                write(scripts / "trial.py", "v2")
                after = self.spec(case, root)
            self.assertNotEqual(after["source"], before["source"])
            self.assertNotEqual(after["setup_scripts"], before["setup_scripts"])


class Frontmatter(unittest.TestCase):
    def test_ends_where_omp_ends_it(self) -> None:
        # pi-utils src/frontmatter.ts parseFrontmatter ends the block at indexOf("\n---", 3),
        # so a line that merely starts with --- closes it too; unclosed means none (l. 164-167).
        self.assertEqual(
            trial.frontmatter("---\nname: a\n---bad delimiter\ndescription: b\n"),
            "---\nname: a",
        )
        self.assertEqual(trial.frontmatter("---\nname: x\ndescription: y\n"), "")

    def test_skips_html_comments_before_it_and_inside_it_as_omp_does(self) -> None:
        # Each case's expected description is omp's parseFrontmatter result (checked with bun).
        for text, wanted in (
            ("<!-- note -->\n---\ndescription: y\n---\nbody", "y"),
            ("  <!-- a -->\n<!-- b -->\n\n---\ndescription: y\n---\n", "y"),
            ("<!-- note -->\n# Title\n---\ndescription: y\n---\n", ""),
            ("---\ndescription: y <!-- c -->\n<!-- d -->\nname: z\n---\n", "y"),
            ("---\r\ndescription: y\r\n---\r\n", "y"),
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    trial.parse_description(trial.frontmatter(text)), wanted
                )

    def test_a_skill_md_in_the_working_directory_names_that_directory(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            skill = write(Path(d) / "pdf/SKILL.md", "---\ndescription: d\n---\n")
            with contextlib.chdir(skill.parent):
                self.assertEqual(
                    trial.target_kind(trial.target_path("SKILL.md")), ("skill", "pdf")
                )

    def test_values_and_keys_read_as_omp_reads_them(self) -> None:
        # omp parses frontmatter as YAML 1.2 (only true/false are booleans) and normalizes
        # kebab-case keys (pi-utils frontmatter.ts); trigger fields follow capability/rule.ts.
        def fields(*lines: str) -> dict:
            return trial.frontmatter_fields("---\n" + "\n".join(lines))

        self.assertFalse(trial.hidden_skill(fields("hide: yes")))
        self.assertTrue(trial.hidden_skill(fields("hide: true # private")))
        self.assertTrue(trial.hidden_skill(fields("disable-model-invocation: True")))
        for front, wanted in (
            (("ast-condition: ['$X = 1']",), True),
            (("ttsrTrigger: secret",), True),
            (("ttsr_trigger: secret",), True),
            (("'condition': token",), True),
            (('{"question": "Is it bad?"}',), True),
            (("{question: Is it bad?}",), True),
            (("condition: []", "astCondition: '  '", "question: ''"), False),
            (("condition: [3]",), False),
            (("description: when: deploying",), False),
        ):
            with self.subTest(front=front):
                self.assertIs(trial.triggered(fields(*front)), wanted)
        self.assertEqual(
            fields("description: Use for: deploys").get("description"),
            "Use for: deploys",
        )
        self.assertEqual(fields("description: 2024-01-01")["description"], "2024-01-01")
        # omp's parseFrontmatter output for these inputs (pi-utils, Bun.YAML):
        for front, wanted in (
            ("{question: Is it bad?}", {"question": "Is it bad?"}),
            ("{a: b, c: d?}", {"a": "b", "c": "d?"}),
            ("{x: [1, 2?]}", {"x": [1, "2?"]}),
            ("question: Is it bad?", {"question": "Is it bad?"}),
        ):
            with self.subTest(front=front):
                self.assertEqual(fields(front), wanted)
        # YAML 1.2 core scalars, as Bun.YAML reads `k: <value>` (checked with bun):
        for value, wanted in (
            ("12:34", "12:34"),
            ("1:20:30", "1:20:30"),
            ("0o17", 15),
            ("017", 17),
            ("00", 0),
            ("0x1F", 31),
            ("+12", 12),
            ("1_000", "1_000"),
            ("0b101", "0b101"),
            ("-0x1F", -31),
            ("+0o7", 7),
            ("-0o17", -15),
            ("0X1F", "0X1F"),
            ("-.NaN", "-.NaN"),
            ("True", True),
            ("on", "on"),
            ("0o8", "0o8"),
            ("1e", "1e"),
            ("1e3", 1000),
            ("1E3", 1000),
            ("-.5e+2", -50),
            (".5", 0.5),
            ("1.", 1),
            ("-.INF", float("-inf")),
            ("~", None),
            ("Yes", "Yes"),
        ):
            with self.subTest(value=value):
                self.assertEqual(fields(f"k: {value}")["k"], wanted)
        self.assertNotEqual(fields("k: .NaN")["k"], fields("k: .NaN")["k"])  # NaN


class CostCap(unittest.TestCase):
    def test_a_cap_is_never_rounded(self) -> None:
        with self.assertRaises(argparse.ArgumentTypeError):
            trial.cost_cap(".001")
        with tempfile.TemporaryDirectory() as d:
            target = write(Path(d) / "skills/pdf/SKILL.md", "---\nname: pdf\n---\n")
            runner = trial.Runner(
                argparse.Namespace(target=target.parent, budget=0.076, max_cost=3.0),
                Path(d) / "ws/pdf/iteration-1",
            )
            self.assertEqual(runner.admit(), Decimal("0.076"))


class Setup(unittest.TestCase):
    def test_failed_setup_removes_its_trial_copy(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "omp-trial"
            root.mkdir()
            with (
                patch.object(trial.tempfile, "mkdtemp", return_value=str(root)),
                self.assertRaises(subprocess.CalledProcessError),
            ):
                trial.prepare_work({"setup": "touch setup-started && exit 9"}, Path())
            self.assertFalse(root.exists())


class TtsrCases(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.rule = write(
            self.root / "rules/example.md", "---\ncondition: token\n---\n"
        )
        self.evals = self.root / "evals.json"

    def cases(self, *cases: dict) -> tuple[int | str, str]:
        self.evals.write_text(json.dumps({"rule_cases": cases}))
        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            self.assertRaises(SystemExit) as stopped,
        ):
            trial.cmd_rules(argparse.Namespace(target=self.rule, evals=self.evals))
        return stopped.exception.code, output.getvalue()

    def result(self, *rules: str, fires: bool = False) -> subprocess.CompletedProcess:
        entries = [{"name": name, "matched": {"regex": ["token"]}} for name in rules]
        return subprocess.CompletedProcess(
            [],
            0,
            json.dumps(
                {
                    "triggered": entries if fires else [],
                    "notTriggered": [] if fires else entries,
                }
            ),
            "",
        )

    def test_judged_rule_preserves_other_frontmatter_and_respects_scope(self) -> None:
        prefix = b"---\r\ncondition:\r\n  - token\r\n"
        suffix = b"\r\n# scope comment\r\nscope: 'tool:edit(src/*.rs)'\r\n---\r\nquestion: body\r\n"
        original = prefix + b"question: >-\r\n  line one\r\n  line two\r\n" + suffix
        self.rule.write_bytes(original)

        def ttsr(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
            isolated = Path(cmd[cmd.index("--rule") + 1])
            self.assertNotEqual(isolated, self.rule)
            self.assertEqual(isolated.read_bytes(), prefix + suffix)
            self.assertEqual(kwargs["input"], "token")
            return self.result(
                "example", fires=cmd[cmd.index("--path") + 1] == "src/a.rs"
            )

        with patch.object(trial.subprocess, "run", side_effect=ttsr):
            code, out = self.cases(
                {"snippet": "token", "path": "docs/a.rs", "fires": False},
                {"snippet": "token", "path": "src/a.rs", "fires": True},
            )
        self.assertEqual(code, 0, out)
        self.assertIn("scope+prefilter; judge not run", out)
        self.assertIn("got quiet", out)
        self.assertIn("got fires", out)
        self.assertEqual(self.rule.read_bytes(), original)

    def test_uses_only_a_verdict_from_exactly_the_intended_rule(self) -> None:
        for names in ((), ("another",), ("example", "second")):
            with (
                self.subTest(names=names),
                patch.object(trial.subprocess, "run", return_value=self.result(*names)),
            ):
                code, out = self.cases(
                    {"snippet": "other", "path": "src/a.rs", "fires": False}
                )
                self.assertNotEqual(code, 0)
                self.assertIn("exactly", str(code) + out)

    def test_cases_without_expectations_print_verdicts_without_failing(self) -> None:
        with patch.object(
            trial.subprocess, "run", return_value=self.result("example", fires=True)
        ):
            code, out = self.cases({"snippet": "-token", "path": "src/a.rs"})
        self.assertEqual(code, 0)
        self.assertIn("fires", out)
        self.assertNotIn("expected", out)

    def test_wrong_expectation_fails(self) -> None:
        with patch.object(
            trial.subprocess, "run", return_value=self.result("example", fires=True)
        ):
            code, out = self.cases(
                {"snippet": "token", "path": "src/a.rs", "fires": False}
            )
        self.assertEqual(code, 1)
        self.assertIn("expected quiet, got fires", out)

    def test_rejects_patch_envelopes_in_labelled_cases(self) -> None:
        for snippet in (
            "[src/a.rs#AAAA]\n+ token",
            "*** Begin Patch\n+ token",
            "*** Update File: src/a.rs",
            "*** Add File: src/a.rs",
            "token\nPUT >3:\n+ token",
            "PUT 12.=14:",
            "CUT 5*",
        ):
            with (
                self.subTest(snippet=snippet),
                patch.object(
                    trial.subprocess, "run", return_value=self.result("example")
                ),
            ):
                code, out = self.cases(
                    {"snippet": snippet, "path": "src/a.rs", "fires": False}
                )
                self.assertNotEqual(code, 0)
                self.assertIn(
                    "a rule case is what the matcher sees: the added lines of one file",
                    str(code) + out,
                )
        with patch.object(
            trial.subprocess, "run", return_value=self.result("example", fires=True)
        ):
            code, out = self.cases(
                {"snippet": "PUT /api/orders", "source": "text", "fires": True}
            )
        self.assertEqual(code, 0, out)
        self.assertIn("expected fires, got fires", out)

    def test_one_bad_case_does_not_stop_the_others(self) -> None:
        with patch.object(
            trial.subprocess, "run", return_value=self.result("example", fires=True)
        ):
            code, out = self.cases(
                {"snippet": "[a.rs#AAAA]", "path": "src/a.rs", "fires": True},
                {"snippet": "token", "path": "src/a.rs", "fires": True},
            )
        self.assertEqual(code, 1)
        self.assertIn("1/1 passed", out)
        self.assertIn("1 case(s) could not be tested", out)

    def test_only_exact_single_file_deliveries_are_scored(self) -> None:
        verdicts = iter([True, False, True, True])
        with patch.object(
            trial.subprocess,
            "run",
            side_effect=lambda *_args, **_kwargs: self.result(
                "example", fires=next(verdicts)
            ),
        ):
            code, out = self.cases(
                {
                    "snippet": "[pasted#AAAA]\ntoken",
                    "path": "src/a.rs",
                    "delivered": ["example"],
                    "delivery": "exact",
                },
                {
                    "snippet": "token",
                    "path": "src/b.rs",
                    "delivered": ["example"],
                    "delivery": "exact",
                },
                {
                    "snippet": "token",
                    "path": "src/c.rs",
                    "delivered": [],
                    "delivery": "exact",
                },
                {
                    "snippet": "token",
                    "path": "src/d.rs",
                    "delivered": [],
                    "delivery": "batch",
                },
            )
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("DIFF"), 2)
        self.assertIn("(live batch: quiet)", out)
        self.assertIn("offline agrees with live delivery on 1/3 single-file edits", out)

    def test_judged_rules_are_not_scored_against_live_delivery(self) -> None:
        self.rule.write_text("---\ncondition: token\nquestion: is it bad?\n---\n")
        with patch.object(
            trial.subprocess, "run", return_value=self.result("example", fires=True)
        ):
            code, out = self.cases(
                {
                    "snippet": "token",
                    "path": "src/a.rs",
                    "delivered": [],
                    "delivery": "exact",
                }
            )
        self.assertEqual(code, 0, out)
        self.assertNotIn("DIFF", out)
        self.assertNotIn("agrees", out)

    def test_edit_and_write_cases_require_path(self) -> None:
        for tool in ("edit", "write"):
            with (
                self.subTest(tool=tool),
                patch.object(
                    trial.subprocess, "run", return_value=self.result("example")
                ),
            ):
                code, out = self.cases(
                    {"snippet": "other", "tool": tool, "fires": False}
                )
                self.assertNotEqual(code, 0)
                self.assertIn("requires path", str(code) + out)

    def test_refuses_fields_the_runner_cannot_read(self) -> None:
        for case, message in (
            ({"snippet": 123}, "rule case 1: snippet must be a nonempty string"),
            (
                {"snippet": "token", "delivered": 31},
                "rule case 1: delivered must be a list of rule names",
            ),
            ({"snippet": "token", "fires": "yes"}, "fires must be true or false"),
            ({"snippet": "token", "source": "chat"}, "source must be one of"),
            ({"snippet": "token", "path": 7}, "path must be a nonempty string"),
            ({"snippet": "token", "transcript": []}, "transcript must be a nonempty"),
            ({"snippet": "token", "line": {}}, "line must be a positive whole number"),
            (
                {"snippet": "token", "line": True},
                "line must be a positive whole number",
            ),
        ):
            with (
                self.subTest(case=case),
                patch.object(trial.subprocess, "run") as omp,
            ):
                code, _ = self.cases(case)
                self.assertIn(message, str(code))
                omp.assert_not_called()


class References(unittest.TestCase):
    def test_lists_guidance_that_links_to_the_target_and_its_owner(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            agent = Path(d)
            target = write(agent / "skills/pdf/SKILL.md", "see skill://pdf/x.md").parent
            write(
                agent / "skills/linker/notes.md", "Read `skill://pdf/writing.md` first."
            )
            write(agent / "rules/r.md", "Read rule://pdf when unsure.")
            write(agent / "commands/c.md", "Use skill://pdfx instead.")
            found = trial.references("pdf", target, agent)
            self.assertEqual(
                sorted(trial.owner(p, agent) for p in found),
                [("rule", "r"), ("skill", "linker")],
            )


class Durations(unittest.TestCase):
    def test_durations(self) -> None:
        self.assertEqual(
            [trial.duration_seconds(t) for t in ("600", "15m", "1h", 600)],
            [600, 900, 3600, 600],
        )
        for bad in ("0", "1.5m", "soon", "25h", True, 0, 10**400):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                trial.duration_seconds(bad)


if __name__ == "__main__":
    unittest.main()
