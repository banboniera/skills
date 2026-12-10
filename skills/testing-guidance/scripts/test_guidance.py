import argparse
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import guidance
import trial
from test_support import write


class TargetKind(unittest.TestCase):
    def test_kinds(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            skill = write(root / "skills/pdf/SKILL.md", "---\nname: pdf\n---\n")
            for target in (skill.parent, skill):
                with self.subTest(target=target):
                    self.assertEqual(
                        guidance.target_kind(guidance.target_path(str(target))),
                        ("skill", "pdf"),
                    )
            self.assertEqual(
                guidance.target_kind(write(root / "omp/rules/no-any.md", "x")),
                ("rule", "no-any"),
            )
            self.assertEqual(
                guidance.target_kind(write(root / ".omp/commands/verify.md", "x")),
                ("command", "verify"),
            )
            self.assertEqual(
                guidance.target_kind(
                    write(root / "dir/SKILL.md", "---\nname: real-name\n---\n").parent
                ),
                ("skill", "real-name"),
            )
            with self.assertRaises(SystemExit):
                guidance.target_kind(write(root / "notes/x.md", "x"))

    def test_project_context_names_do_not_change_rule_or_command_targets(self) -> None:
        for path in ("AGENTS.md", ".claude/CLAUDE.md", ".omp/RULES.md", "WATCHDOG.md"):
            with self.subTest(path=path):
                target = Path(path)
                self.assertEqual(guidance.target_kind(target), ("context", target.name))
        self.assertEqual(
            guidance.target_kind(Path(".omp/rules/AGENTS.md")), ("rule", "AGENTS")
        )
        self.assertEqual(
            guidance.target_kind(Path(".omp/commands/RULES.md")), ("command", "RULES")
        )

    def test_triggered_rule(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            for name, text, expected in (
                ("condition", "---\ncondition:\n  - 'x'\n---\nbody", True),
                ("question", "---\nquestion: Is it?\n---\nbody", True),
                ("body", "---\ndescription: d\n---\ncondition: in body", False),
            ):
                with self.subTest(name=name):
                    rule = write(Path(d) / f"{name}.md", text)
                    self.assertIs(guidance.is_triggered_rule(rule), expected)


class ArmSource(unittest.TestCase):
    def test_with_arm_is_frozen_when_the_invocation_starts(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            target = write(Path(d) / "skills/pdf/SKILL.md", "v1").parent
            frozen = guidance.arm_source("with", target, Path(d) / "arms")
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
            frozen = guidance.arm_source(arm, target, arms)
            self.assertEqual(frozen.read_text() if frozen else None, "old cleanup")
            self.assertEqual(guidance.frozen_arm_source(arms, target, arm), frozen)

    def test_predecessor_arms_with_colliding_paths_stay_apart(self) -> None:
        a, b = "old=HEAD:commands/foo_bar.md", "old=HEAD:commands/foo/bar.md"
        arms = Path("/arms")
        self.assertNotEqual(
            guidance.old_arm_dir(arms, a[4:]), guidance.old_arm_dir(arms, b[4:])
        )
        for sep in ("-", "_"):
            with self.subTest(sep=sep):
                literal = guidance.arm_key(f"old=HEAD:commands/foo{sep}bar.md", sep)
                slash = guidance.arm_key(b, sep)
                colon = guidance.arm_key("old=HEAD:commands/foo:bar.md", sep)
                self.assertNotEqual(literal, slash)
                self.assertNotEqual(literal, colon)
                self.assertNotEqual(slash, colon)
        self.assertEqual(guidance.arm_key("old=HEAD", "-"), "old-HEAD")
        self.assertEqual(guidance.arm_key("old=v1.2-rc_1", "_"), "old_v1.2-rc_1")


class Install(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.work = self.root / "work"
        self.work.mkdir()
        self.arm_dir = self.root / "arm"
        self.user_skills = self.root / "user-skills"
        for skill in ("pdf", "other", "linker"):
            write(self.user_skills / skill / "SKILL.md", skill)
        self.source = write(self.root / "source/SKILL.md", "arm copy").parent
        self.base = {
            "customDirectories": ["/existing"],
            "disabledExtensions": ["skill:old"],
            "disabledRules": ["r0"],
        }

    def install(
        self, kind: str, name: str, source: Path | None, **hide: tuple[str, ...]
    ) -> dict:
        return guidance.install(
            guidance.Arm(kind, name, source, **hide),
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
        self.assertEqual(
            overlay["disabledExtensions"], ["skill:old", "skill:pdf", "skill:linker"]
        )
        self.assertEqual(overlay["ttsr"], {"disabledRules": ["r0", "points-at-pdf"]})

    def test_rule_arms(self) -> None:
        rule = write(self.root / "r.md", "---\ndescription: d\n---\nbody")
        self.assertNotIn("ttsr", self.install("rule", "no-any", rule))
        self.assertEqual(
            (self.work / ".omp/rules/no-any.md").read_text(), rule.read_text()
        )
        overlay = self.install("rule", "no-any", None)
        self.assertFalse(
            (self.work / ".omp/rules/no-any.md").exists(), "no file an agent could read"
        )
        self.assertEqual(overlay["ttsr"], {"disabledRules": ["r0", "no-any"]})

    def test_command_arms(self) -> None:
        command = write(self.root / "c.md", "Run $1")
        self.assertNotIn(
            "disabledExtensions", self.install("command", "verify", command)
        )
        self.assertEqual((self.work / ".omp/commands/verify.md").read_text(), "Run $1")
        overlay = self.install("command", "verify", None)
        self.assertFalse((self.work / ".omp/commands/verify.md").exists())
        self.assertEqual(
            overlay["disabledExtensions"], ["skill:old", "slash-command:verify"]
        )

    def test_context_install_replaces_and_removes_a_link_not_its_referent(self) -> None:
        rel = Path(".omp/AGENTS.md")
        dest = self.work / rel
        dest.parent.mkdir()
        original = write(self.work / "shared.md", "keep this")
        dest.symlink_to(original)
        source = self.root / "candidate.md"
        source.write_bytes(b"candidate\r\n")
        for version in (source, None):
            with self.subTest(version=version):
                arm = guidance.Arm("context", rel.name, version, project=rel)
                guidance.install(
                    arm, self.work, self.arm_dir, self.user_skills, self.base
                )
                self.assertFalse(dest.is_symlink())
                if version is None:
                    self.assertFalse(dest.exists())
                else:
                    self.assertEqual(dest.read_bytes(), b"candidate\r\n")
                self.assertEqual(original.read_text(), "keep this")

    def test_context_install_refuses_a_parent_symlink(self) -> None:
        shared = self.root / "shared"
        original = write(shared / "AGENTS.md", "keep this")
        (self.work / ".omp").symlink_to(shared, target_is_directory=True)
        arm = guidance.Arm("context", "AGENTS.md", None, project=Path(".omp/AGENTS.md"))
        with self.assertRaisesRegex(ValueError, "symlink"):
            guidance.install(arm, self.work, self.arm_dir, self.user_skills, self.base)
        self.assertEqual(original.read_text(), "keep this")

    def test_every_arm_turns_the_users_mcp_servers_off(self) -> None:
        write(
            self.work / ".omp/mcp.json",
            json.dumps({"mcpServers": {"fixture-db": {"command": "db"}}}),
        )
        guidance.install(
            guidance.Arm("command", "verify", None),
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
        overlay = guidance.trial_overlay({})
        self.assertEqual(overlay["memory"], {"backend": "off"})
        self.assertEqual(
            overlay["retry"], {"modelFallback": False, "usageAwareFallback": False}
        )
        self.assertEqual(overlay["computer"], {"enabled": False})
        self.assertEqual(overlay.get("lsp"), {"enabled": False})
        self.assertEqual(
            overlay["archive"],
            {"enabled": False},
            "past sessions would show a without arm the target's work",
        )
        self.assertEqual(overlay["advisor"], {"enabled": False})

    def test_read_only_probe_drops_context_management_tools(self) -> None:
        overlay = guidance.trial_overlay(
            {"compaction": {"keepRecentTokens": 1}}, read_only=True
        )
        self.assertEqual(
            overlay["compaction"],
            {"keepRecentTokens": 1, "experimentalContextManagement": False},
            "omp adds context_notes and new_context to read and grep when it is on",
        )


class Hint(unittest.TestCase):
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
                self.assertEqual(guidance.parse_description(front), wanted)

    def test_hint_prints_the_whole_normalized_description(self) -> None:
        tail = "migrations, rollbacks and seed data."
        with tempfile.TemporaryDirectory() as d:
            skill = write(
                Path(d) / "hint/SKILL.md",
                "---\nname: hint\ndescription: Use   for database schema changes in "
                "this repo, including\n  " + "x " * 30 + tail + "\n---\n",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                trial.cmd_hint(argparse.Namespace(target=skill.parent))
            printed = output.getvalue()
            self.assertIn("Use for database schema changes", printed)
            self.assertIn(tail, printed)
            self.assertIn("[listed in full;", printed)


class Frontmatter(unittest.TestCase):
    def test_ends_where_omp_ends_it(self) -> None:
        # pi-utils src/frontmatter.ts parseFrontmatter ends the block at indexOf("\n---", 3),
        # so a line that merely starts with --- closes it too; unclosed means none (l. 164-167).
        self.assertEqual(
            guidance.frontmatter("---\nname: a\n---bad delimiter\ndescription: b\n"),
            "---\nname: a",
        )
        self.assertEqual(guidance.frontmatter("---\nname: x\ndescription: y\n"), "")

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
                    guidance.parse_description(guidance.frontmatter(text)), wanted
                )

    def test_a_skill_md_in_the_working_directory_names_that_directory(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            skill = write(Path(d) / "pdf/SKILL.md", "---\ndescription: d\n---\n")
            with contextlib.chdir(skill.parent):
                self.assertEqual(
                    guidance.target_kind(guidance.target_path("SKILL.md")),
                    ("skill", "pdf"),
                )

    def test_values_and_keys_read_as_omp_reads_them(self) -> None:
        # omp parses frontmatter as YAML 1.2 (only true/false are booleans) and normalizes
        # kebab-case keys (pi-utils frontmatter.ts); trigger fields follow capability/rule.ts.
        def fields(*lines: str) -> dict:
            return guidance.frontmatter_fields("---\n" + "\n".join(lines))

        self.assertFalse(guidance.hidden_skill(fields("hide: yes")))
        self.assertTrue(guidance.hidden_skill(fields("hide: true # private")))
        self.assertTrue(guidance.hidden_skill(fields("disable-model-invocation: True")))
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
                self.assertIs(guidance.triggered(fields(*front)), wanted)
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
        nan = fields("k: .NaN")["k"]
        self.assertNotEqual(nan, nan)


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
            found = guidance.references("pdf", target, agent)
            self.assertEqual(
                sorted(guidance.owner(p, agent) for p in found),
                [("rule", "r"), ("skill", "linker")],
            )


if __name__ == "__main__":
    unittest.main()
