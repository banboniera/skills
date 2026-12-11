import subprocess
import tempfile
import unittest
from pathlib import Path

import arms


class ArmTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.root / "repo"
        self.target = self.repo / "skills" / "wanted"
        self.target.mkdir(parents=True)
        (self.target / "SKILL.md").write_text("old", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", ".")
        self.git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "initial",
        )
        (self.target / "SKILL.md").write_text("new", encoding="utf-8")
        self.host = self.root / "host"
        (self.host / "skills" / "neighbor").mkdir(parents=True)
        (self.host / "skills" / "wanted").symlink_to(self.target)
        (self.host / "skills" / "neighbor" / "SKILL.md").write_text(
            "neighbor", encoding="utf-8"
        )

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def build(self, label):
        dest = self.root / "arm"
        return arms.build(
            label, self.repo, arms.mirror(self.repo, self.host), "skills/wanted", dest
        )

    def test_without_removes_only_target(self):
        built = self.build("without")
        self.assertFalse((built.agent_dir / "skills" / "wanted").exists())
        self.assertEqual(
            (built.agent_dir / "skills" / "neighbor" / "SKILL.md").read_text(),
            "neighbor",
        )

    def test_target_alias_inside_mirrored_group_tracks_its_source(self):
        shared = self.repo / "shared"
        self.target.rename(shared)
        self.target.symlink_to(shared)
        (self.host / "skills" / "wanted").unlink()
        (self.host / "skills" / "neighbor" / "SKILL.md").unlink()
        (self.host / "skills" / "neighbor").rmdir()
        (self.host / "skills").rmdir()
        (self.host / "skills").symlink_to(self.repo / "skills")
        entries = arms.mirror(self.repo, self.host)
        built = arms.build(
            "with", self.repo, entries, "skills/wanted", self.root / "aliased"
        )
        self.assertEqual(built.unit.name, "wanted")
        self.assertEqual(built.unit.files[0].read_text(), "new")

    def test_without_does_not_copy_an_alias_to_a_file_inside_the_target(self):
        payload = self.target / "in-skill.md"
        payload.write_text("target content", encoding="utf-8")
        (self.host / "skills" / "neighbor" / "alias.md").symlink_to(payload)
        built = self.build("without")
        self.assertFalse(
            (built.agent_dir / "skills" / "neighbor" / "alias.md").exists()
        )

    def test_old_arm_takes_repo_entries_from_rev(self):
        built = self.build("old=HEAD")
        self.assertEqual(built.unit.files[0].read_text(), "old")
        self.assertEqual(
            (built.agent_dir / "skills" / "neighbor" / "SKILL.md").read_text(),
            "neighbor",
        )

    def test_host_entries_copied_without_credentials(self):
        neighbor = self.host / "skills" / "neighbor"
        for name in ("auth.db", "mcp.json", "models.yml", ".env"):
            (neighbor / name).write_text("secret", encoding="utf-8")
        secret = self.host / "auth.json"
        secret.write_text("secret", encoding="utf-8")
        (self.host / "config.yml").symlink_to(secret)
        built = self.build("with")
        self.assertFalse((built.agent_dir / "config.yml").exists())
        self.assertEqual(
            sorted(p.name for p in (built.agent_dir / "skills" / "neighbor").iterdir()),
            ["SKILL.md"],
        )

    def test_overlay_disables_memory_advisor_fallback(self):
        settings = arms.overlay(read_only=True)
        self.assertEqual(settings["memory"]["backend"], "off")
        self.assertFalse(settings["advisor"]["enabled"])
        self.assertFalse(settings["retry"]["modelFallback"])
        self.assertFalse(settings["retry"]["usageAwareFallback"])
        self.assertFalse(settings["dev"]["autoqa"])
        self.assertEqual(settings["tier"]["anthropic"], "none")
        self.assertEqual(settings["task"]["agentServiceTierOverrides"], {})
        self.assertEqual(settings["task"]["agentCacheRetentionOverrides"], {})
        self.assertEqual(settings["providers"]["cacheRetention"], "short")

    def test_mirrored_context_does_not_need_install_at(self):
        target = self.repo / "AGENTS.md"
        target.write_text("scope", encoding="utf-8")
        (self.host / "AGENTS.md").symlink_to(target)
        built = arms.build(
            "with",
            self.repo,
            arms.mirror(self.repo, self.host),
            "AGENTS.md",
            self.root / "ctx",
        )
        self.assertEqual(built.unit.kind, "context")
        self.assertEqual(built.unit.files[0].read_text(), "scope")

    def test_context_outside_mirror_needs_install_at(self):
        (self.repo / "AGENTS.md").write_text("scope", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "install_at"):
            arms.build(
                "with",
                self.repo,
                arms.mirror(self.repo, self.host),
                "AGENTS.md",
                self.root / "ctx",
            )
