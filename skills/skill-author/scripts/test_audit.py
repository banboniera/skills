import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class AuditTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.home = self.root / "home"
        self.home.mkdir()
        self.script = Path(__file__).resolve().parent / "audit.py"

    def put(self, path, text):
        target = self.project / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode())

    def run_audit(self, *args, cwd=None, agent_dir=None):
        return subprocess.run(
            [sys.executable, str(self.script), *args],
            cwd=cwd or self.project,
            env={
                **os.environ,
                "HOME": str(self.home),
                "PI_CODING_AGENT_DIR": str(self.home / "agent")
                if agent_dir is None
                else agent_dir,
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def report(self, *args, agent_dir=None):
        result = self.run_audit("--json", *args, agent_dir=agent_dir)
        self.assertEqual(result.returncode, 0, result.stderr)
        return {entry["path"]: entry for entry in json.loads(result.stdout)["files"]}

    def leads(self, kind, filename="AGENTS.md"):
        return [
            lead for lead in self.report()[filename]["leads"] if lead["kind"] == kind
        ]

    def test_sizes_respect_context_depth_precedence_and_sticky_rules(self):
        self.put(".git/HEAD", "ref: refs/heads/main\n")
        self.put("AGENTS.md", "# Café\r\n\r\nLast line")
        self.put("packages/tool/AGENTS.md", "Shadowed by Claude at this depth.\n")
        self.put("packages/tool/.claude/CLAUDE.md", "# Local notes\n")
        self.put("packages/tool/.omp/RULES.md", "Sticky.\n")
        self.put(
            "packages/tool/.omp/rules/everywhere.md",
            "---\nalwaysApply: true # sticky\n---\nAlways.\n",
        )
        self.put(
            "packages/tool/.omp/rules/scoped.md",
            "---\nalwaysApply: 'true'\n---\nScoped.\n",
        )
        self.put(
            "packages/tool/.omp/rules/disabled.md",
            "---\nalwaysApply: true\nenabled: false\n---\nDisabled.\n",
        )
        self.put("packages/other/AGENTS.md", "Not on the path.\n")
        self.put(".omp/RULES.md", "Does not fall back.\n")
        self.put(
            "packages/tool/.omp/rules/triggered.md",
            "---\nalwaysApply: true\ncondition:\n  - rollback\n---\nTriggered instead.\n",
        )
        report = self.report("--root", "packages/tool")
        sizes = {
            path: entry["size"] for path, entry in report.items() if "size" in entry
        }
        self.assertEqual(
            sizes,
            {
                "AGENTS.md": {"lines": 3, "bytes": 20},
                "packages/tool/.claude/CLAUDE.md": {"lines": 1, "bytes": 14},
                "packages/tool/.omp/RULES.md": {"lines": 1, "bytes": 8},
                "packages/tool/.omp/rules/everywhere.md": {"lines": 4, "bytes": 43},
            },
        )

    def test_nested_root_uses_nearest_native_rules_and_skills(self):
        self.put(".git/HEAD", "ref: refs/heads/main\n")
        self.put(".omp/rules/check.md", "---\nalwaysApply: true\n---\nCheck.\n")
        self.put(".omp/skills/demo/SKILL.md", "---\ndescription: Check\n---\nDemo.\n")
        self.put("pkg/AGENTS.md", "See rule://check and skill://demo.\n")
        report = self.report("--root", "pkg")
        self.assertEqual(report["pkg/AGENTS.md"]["leads"], [])
        self.assertIn("size", report[".omp/rules/check.md"])
        self.put("pkg/.omp/RULES.md", "Local\n")
        report = self.report("--root", "pkg")
        self.assertNotIn(".omp/rules/check.md", report)
        self.assertEqual(
            [lead["target"] for lead in report["pkg/AGENTS.md"]["leads"]],
            ["rule://check", "skill://demo"],
        )

    def test_shallower_import_restores_remaining_depth(self):
        self.put("AGENTS.md", "@1.md @shared.md\n")
        for index in range(1, 4):
            self.put(f"{index}.md", f"@{index + 1}.md\n")
        self.put("4.md", "@shared.md\n")
        self.put("shared.md", "@leaf.md\n")
        self.put("leaf.md", "Read this.\n")
        self.assertIn("size", self.report()["leaf.md"])

    def test_native_selection_extra_context_and_import_sizes(self):
        self.put(".omp/config.yml", "contextFiles:\n  extra:\n    - TEAM.md\n")
        self.put(".omp/AGENTS.md", "Read @../decisions.md.\n")
        self.put(".agent/AGENTS.md", "Shadowed by native.\n")
        self.put("TEAM.md", "Team notes.\n")
        self.put("decisions.md", "See `./retired-tool`.\n")
        self.put("project-notes.md", "Not configured.\n")
        report = self.report()
        self.assertEqual(
            {name for name, entry in report.items() if "size" in entry},
            {".omp/AGENTS.md", "TEAM.md", "decisions.md"},
        )
        (lead,) = report["decisions.md"]["leads"]
        self.assertEqual(
            (lead["line"], lead["kind"], lead["target"]),
            (1, "dangling-path", "./retired-tool"),
        )

    def test_missing_imports_are_relative_to_each_context_source(self):
        self.put(".omp/config.yml", "contextFiles:\n  extra: [TEAM.md]\n")
        self.put(
            ".omp/AGENTS.md",
            "Read @../notes/plan.md, then @../missing.md.\n@./local and\t@policy.md!\n",
        )
        self.put("TEAM.md", "@notes/plan.md @notes/stale.txt @notes/README\n")
        self.put("notes/plan.md", "@../TEAM.md\nRead @policy.md.\n")
        self.put("policy.md", "Wrong directory for both imports.\n")
        report = self.report()
        self.assertEqual(
            [
                (path, lead["line"], lead["target"])
                for path, entry in report.items()
                for lead in entry["leads"]
                if lead["kind"] == "dangling-path"
            ],
            [
                (".omp/AGENTS.md", 1, "../missing.md"),
                (".omp/AGENTS.md", 2, "./local"),
                (".omp/AGENTS.md", 2, "policy.md"),
                ("TEAM.md", 1, "notes/stale.txt"),
                ("TEAM.md", 1, "notes/README"),
                ("notes/plan.md", 2, "policy.md"),
            ],
        )

    def test_imports_skip_code_mentions_globs_and_non_context_guidance(self):
        self.put(
            "CLAUDE.md",
            "Ask @alex or @org/team. Mail user@example.md or git@host:org/repo.md.\n"
            "Example: `see @hidden.md` or ``use `x` and @hidden.md``.\n"
            "`prefix`@hidden.md @<name>.md @docs/*.md @~not-a-user/path\n"
            "~~~md\n@hidden.md\n~~~\n"
            "@empty.md\n",
        )
        self.put("hidden.md", "Not imported.\n")
        self.put("empty.md", "")
        self.put(".omp/RULES.md", "Read @missing.md.\n")
        self.put(
            "skills/read/SKILL.md",
            "---\nname: read\ndescription: Read files\n---\nRead @missing.md.\n",
        )
        report = self.report()
        self.assertEqual(set(report), {"CLAUDE.md", ".omp/RULES.md"})
        self.assertFalse(report["CLAUDE.md"]["leads"])
        self.assertFalse(report[".omp/RULES.md"]["leads"])

    def test_imports_stop_at_five_hops_and_stay_inside_the_workspace(self):
        self.put("AGENTS.md", f"@{self.project}/1.md @../outside.md\n")
        for index in range(1, 5):
            self.put(f"{index}.md", f"@{index + 1}.md\n")
        self.put("5.md", "@6.md\n")
        self.put("6.md", "Too deep\n")
        self.put("../outside.md", "Outside\n")
        report = self.report()
        self.assertIn("size", report["5.md"])
        self.assertNotIn("6.md", report)
        self.assertNotIn(str(self.root / "outside.md"), report)
        self.assertFalse(report["5.md"]["leads"])
        self.assertFalse(report["AGENTS.md"]["leads"])

    def test_anchor_and_prose_checks_use_the_target_heading(self):
        self.put(
            "AGENTS.md",
            "## Live section\n"
            "[Here](#live-section) and [gone](#gone).\n"
            "Read the Removed topic section of `AGENTS.md`.\n"
            "Read the Live section section of AGENTS.md.\n"
            "[Existing](docs/policy.md#linked-title) [gone](docs/policy.md#live-section).\n"
            "[Custom](docs/policy.md#custom) [second heading](docs/policy.md#repeat-1).\n"
            "[Web](https://example.test/doc#unchecked)\n"
            "Example: `[not a link](#ignored)`.\n"
            "```md\n## Gone\n```\n",
        )
        self.put(
            "docs/policy.md",
            '[Linked](elsewhere.md) title\n============================\n\n## Repeat\n## Repeat\n<a id="custom"></a>\n',
        )
        self.assertEqual(
            [(lead["line"], lead["target"]) for lead in self.leads("dangling-anchor")],
            [
                (2, "#gone"),
                (3, "AGENTS.md#removed-topic"),
                (5, "docs/policy.md#live-section"),
            ],
        )

    def test_selected_file_resolves_source_names_and_wrapped_headings(self):
        self.put("src/helper.py", "pass\n")
        self.put("guide.markdown", "# Setup\n")
        self.put(
            "AGENTS.md",
            "Use `helper.py` or `missing.py`.\n"
            "Read THE Setup section of guide.markdown.\n"
            "Read THE Removed\nheading of guide.markdown.\n",
        )
        report = self.report("--files", "AGENTS.md")
        self.assertEqual(
            [(lead["line"], lead["target"]) for lead in report["AGENTS.md"]["leads"]],
            [(1, "missing.py"), (3, "guide.markdown#removed")],
        )

    def test_root_relative_markdown_links_start_at_checkout_not_cwd(self):
        self.put(".git/HEAD", "ref: refs/heads/main\n")
        self.put("docs/guide.md", "# Install\n")
        self.put(
            "pkg/AGENTS.md",
            "[ok](/docs/guide.md#install) [bad](/docs/guide.md#gone)\n"
            "[missing](/docs/missing.md) [not repo](//example.test/guide.md)\n"
            "[sibling](docs/guide.md) [normal](../docs/guide.md#install)\n",
        )
        leads = self.report("--root", "pkg")["pkg/AGENTS.md"]["leads"]
        self.assertEqual(
            [lead["target"] for lead in leads],
            ["/docs/guide.md#gone", "/docs/missing.md", "docs/guide.md"],
        )

    def test_uri_checks_ignore_placeholders_and_resolve_local_and_installed_names(self):
        self.put(
            "AGENTS.md",
            "See `rule://checkout`, `skill://verify/setup.md`, and `skill://installed`.\n"
            "See `rule://retired`, `skill://missing` and `skill://verify/gone.md`.\n"
            "Read `rule://<name>` and `skill://<name>` to see the syntax.\n"
            "Example: `skill://namespace/<name>/SKILL.md`.\n",
        )
        self.put(
            ".omp/rules/checkout.md",
            "---\ndescription: Checkout\n---\nCheckout behavior.\n",
        )
        self.put(
            "skills/verify/SKILL.md", "---\ndescription: Verify\n---\nSkill body.\n"
        )
        self.put("skills/verify/setup.md", "## Setup\n")
        installed = self.home / "agent/skills/installed/SKILL.md"
        installed.parent.mkdir(parents=True)
        installed.write_text(
            "---\nname: installed\ndescription: Check\n---\nInstalled.\n",
            encoding="utf-8",
        )
        self.assertEqual(
            [(lead["line"], lead["target"]) for lead in self.leads("dangling-uri")],
            [
                (2, "rule://retired"),
                (2, "skill://missing"),
                (2, "skill://verify/gone.md"),
            ],
        )

    def test_namespaced_skill_owns_its_resources_before_bare_skill_paths(self):
        self.put("skills/verify/SKILL.md", "---\ndescription: Verify\n---\n# Local\n")
        self.put("skills/tools/SKILL.md", "---\ndescription: Tools\n---\n# Bare\n")
        self.put("skills/tools/verify/references/wrong.md", "# Decoy\n")
        self.put("skills/tools/references/guide.md", "# Guide\n")
        plugin = self.home / ".omp/plugins/node_modules/tools/skills/verify"
        self.put(plugin / "SKILL.md", "---\ndescription: Verify\n---\n# Plugin\n")
        self.put(plugin / "references/setup guide.md", "# Install\n")
        self.put(
            "AGENTS.md",
            "[local](skill://verify#local) [plugin](skill://tools/verify#plugin)\n"
            "Read skill://tools/verify/references/setup%20guide.md#install.\n"
            "Read skill://tools/references/guide.md#guide.\n"
            "Read skill://tools/verify/references/wrong.md.\n"
            "Read skill://tools/verify#local.\n"
            "Read skill://tools/verify/references/setup%20guide.md#gone.\n",
        )
        self.assertEqual(
            [
                (lead["line"], lead["kind"])
                for lead in self.report()["AGENTS.md"]["leads"]
            ],
            [(4, "dangling-uri"), (5, "dangling-anchor"), (6, "dangling-anchor")],
        )

    def test_only_discoverable_skills_claim_names_and_normalized_aliases(self):
        plugins = self.home / ".omp/plugins/node_modules"
        self.put("skills/check/SKILL.md", "---\ndescription: Check\n---\n# Local\n")
        self.put("skills/invalid/SKILL.md", "# No description\n")
        self.put(".omp/skills/check/SKILL.md", "# No description\n")
        self.put(plugins / "lint-rules/skills/check/SKILL.md", "# Missing\n")
        self.put(
            plugins / "lint.rules/skills/check/SKILL.md",
            "---\ndescription: Check lint\n---\n# Plugin\n",
        )
        self.put(
            "AGENTS.md",
            "skill://lint-rules/check#plugin skill://lint.rules/check\n"
            "skill://native/check skill://invalid skill://lint-rules/check~2\n",
        )
        self.assertEqual(
            [lead["target"] for lead in self.report()["AGENTS.md"]["leads"]],
            [
                "skill://lint.rules/check",
                "skill://native/check",
                "skill://invalid",
                "skill://lint-rules/check~2",
            ],
        )

    def test_collision_aliases_exclude_duplicates_and_invalid_raw_names(self):
        local = "---\ndescription: Check\n---\n# Local\n"
        self.put("skills/check/SKILL.md", local)
        self.put(".agent/skills/check/SKILL.md", "# Other\n")
        self.put(".agents/skills/check/SKILL.md", "# Third\n")
        self.put(".claude/skills/check/SKILL.md", local)
        self.put(".claude/skills/unique/SKILL.md", "# Unique\n")
        self.put(
            "skills/fake/SKILL.md",
            "---\nname: bogus/check\ndescription: Check\n---\n# Fake\n",
        )
        self.put(
            "AGENTS.md",
            "skill://agents/check#other skill://agents/check~2#third\n"
            "skill://claude/check skill://claude/unique skill://bogus/check\n",
        )
        self.assertEqual(
            [lead["target"] for lead in self.report()["AGENTS.md"]["leads"]],
            ["skill://claude/check", "skill://claude/unique", "skill://bogus/check"],
        )

    def test_skill_resource_paths_reject_traversal_even_when_target_exists(self):
        self.put("skills/check/SKILL.md", "---\ndescription: Check\n---\n# Check\n")
        self.put("skills/check/references/setup.md", "# Setup\n")
        self.put(
            "AGENTS.md",
            "skill://check/references/../SKILL.md\n"
            "skill://check/%2e%2e/check/SKILL.md\n"
            "skill://check/%2FSKILL.md\n"
            "skill://check/%00\n"
            "skill://check/references\n",
        )
        self.assertEqual(
            [lead["target"] for lead in self.leads("dangling-uri")],
            [
                "skill://check/references/../SKILL.md",
                "skill://check/%2e%2e/check/SKILL.md",
                "skill://check/%2FSKILL.md",
                "skill://check/%00",
            ],
        )

    def test_checkout_guidance_checks_local_rules_skills_and_bench_references(self):
        self.put("omp/rules/check.md", "# Local\n")
        self.put(self.home / "agent/rules/check.md", "# Installed\n")
        self.put("skills/check/SKILL.md", "---\ndescription: Check\n---\n# Local\n")
        paths = [
            "omp/agents/reviewer.md",
            "omp/commands/review.md",
            "omp/extensions/review.md",
            "omp/rules/review.md",
            "omp/RULES.md",
            "omp/WATCHDOG.md",
            "bench/references/cases.md",
        ]
        for path in paths:
            self.put(
                path,
                "See rule://check#local, skill://check#local and skill://retired.\n"
                "Inspect `pyproject.toml` and `.omp/rules/` in the user's project.\n",
            )
        self.assertEqual(
            {
                path: [lead["target"] for lead in entry["leads"]]
                for path, entry in self.report().items()
                if entry["leads"]
            },
            {path: ["skill://retired"] for path in paths},
        )

    def test_skill_structure_reports_unusable_or_misplaced_bundles(self):
        for path, content in {
            "empty": "",
            "blank": "---\ndescription: ''\n---\nCheck\n",
            "unclosed": "---\nname: unclosed\ndescription: Check\n",
            "mismatch": "---\nname: another\ndescription: Check\n---\nCheck\n",
            "body": "---\nname: body\ndescription: Check\n---\n \n",
            "nested/check": "---\nname: check\ndescription: Check\n---\nCheck\n",
            "manual": "---\nname: manual\ndescription: >-\n  Check\nhide: true\n---\nCheck\n",
            "disabled": "---\nenabled: false\n---\n",
        }.items():
            self.put(f"skills/{path}/SKILL.md", content)
        self.assertEqual(
            {path for path, entry in self.report().items() if entry["leads"]},
            {
                "skills/empty/SKILL.md",
                "skills/blank/SKILL.md",
                "skills/unclosed/SKILL.md",
                "skills/mismatch/SKILL.md",
                "skills/body/SKILL.md",
                "skills/nested/check/SKILL.md",
            },
        )

    def test_portable_skill_checks_bundled_resources_not_consumer_filenames(self):
        self.put(
            "skills/check/SKILL.md",
            "---\nname: check\ndescription: Check\n---\n"
            "Inspect `playwright.config.ts` in the user's project.\n"
            "Run [helper](scripts/check.py) or [missing](scripts/retired.py).\n"
            "Use [data](assets/test%20data.json) and `assets/missing.json`.\n",
        )
        self.put("skills/check/scripts/check.py", "pass\n")
        self.put("skills/check/assets/test data.json", "{}\n")
        self.assertEqual(
            [
                lead["target"]
                for lead in self.leads("dangling-path", "skills/check/SKILL.md")
            ],
            ["scripts/retired.py", "assets/missing.json"],
        )

    def test_null_and_empty_block_descriptions_do_not_claim_skill_names(self):
        self.put(
            "AGENTS.md", "skill://blank skill://block skill://real skill://quoted\n"
        )
        for name, description in {
            "blank": "null",
            "block": ">-",
            "real": "|-\n  Use when asked # including this detail",
            "quoted": "' # title' # comment",
        }.items():
            self.put(
                f"skills/{name}/SKILL.md",
                f"---\nname: {name}\ndescription: {description}\n---\nRun\n",
            )
        self.assertEqual(
            [lead["target"] for lead in self.leads("dangling-uri")],
            ["skill://blank", "skill://block"],
        )

    def test_audit_does_not_read_eval_batches_or_skill_fixture_guidance(self):
        self.put("skills/check/SKILL.md", "---\ndescription: Check\n---\nCheck\n")
        self.put("skills/check/tests/fixtures/AGENTS.md", "skill://fixture\n")
        self.put(".omp/evals/check/confirm-1/base/AGENTS.md", "skill://batch\n")
        self.put(
            ".omp/evals/check/confirm-1/.omp/skills/test/SKILL.md", "skill://test\n"
        )
        self.assertEqual(self.report(), {})

    def test_skill_root_holds_only_skill_md_and_folders(self):
        self.put("skills/verify/SKILL.md", "---\nname: verify\n---\nSkill body.\n")
        self.put("skills/verify/notes.md", "## Notes\n")
        self.put("skills/verify/run.py", "print()\n")
        self.put("skills/verify/references/setup.md", "## Setup\n")
        flagged = sorted(
            path
            for path, entry in self.report().items()
            if any(lead["kind"] == "skill-root-file" for lead in entry["leads"])
        )
        self.assertEqual(flagged, ["skills/verify/notes.md", "skills/verify/run.py"])

    def test_skill_reference_links_resolve_from_the_linking_file(self):
        self.put(
            "skills/verify/SKILL.md",
            "---\nname: verify\n---\nRead [setup](references/setup.md).\n",
        )
        self.put(
            "skills/verify/references/setup.md",
            "See [SKILL.md](../SKILL.md) and [SKILL.md](SKILL.md).\n",
        )
        self.assertEqual(
            [
                lead["target"]
                for entry in self.report().values()
                for lead in entry["leads"]
                if lead["kind"] == "dangling-path"
            ],
            ["SKILL.md"],
        )

    def test_an_empty_agent_dir_means_the_default_one(self):
        self.put("AGENTS.md", "See `skill://installed`.\n")
        self.put(
            self.home / ".omp/agent/skills/installed/SKILL.md",
            "---\nname: installed\ndescription: Check\n---\nInstalled.\n",
        )
        self.assertEqual(self.report(agent_dir="")["AGENTS.md"]["leads"], [])

    def test_backticked_repo_paths_ignore_routes_globs_and_commands(self):
        self.put(
            "AGENTS.md",
            "Read `src/stale.rs` and `src/valid.rs:4`.\n"
            "Read `.omp/gone.md` instead.\n"
            "Call `/api/orders`, `cargo run`, `src/*.rs` or `record.field`.\n"
            "Do not edit `../other-repo/private.md`.\n",
        )
        self.put("src/valid.rs", "")
        self.assertEqual(
            [(lead["line"], lead["target"]) for lead in self.leads("dangling-path")],
            [(1, "src/stale.rs"), (2, ".omp/gone.md")],
        )

    def test_selected_files_keep_clean_results_and_use_the_full_catalog(self):
        self.put(".git/HEAD", "ref: refs/heads/main\n")
        self.put("pkg/AGENTS.md", "See skill://check and @missing.md.\n")
        self.put("skills/check/SKILL.md", "---\ndescription: Check\n---\n# Usage\n")
        clean = "omp/commands/check.md"
        self.put(clean, "See skill://check#usage.\n")
        self.put("omp/commands/other.md", "See skill://check#removed.\n")

        args = ("--root", "pkg", "--files", clean, "pkg/AGENTS.md")
        report = self.report(*args)
        self.assertEqual(set(report), {clean, "pkg/AGENTS.md"})
        self.assertEqual(report[clean]["leads"], [])
        (lead,) = report["pkg/AGENTS.md"]["leads"]
        self.assertEqual(lead["target"], "missing.md")
        self.assertIn("size", report["pkg/AGENTS.md"])
        result = self.run_audit(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"{clean} (no leads)", result.stdout)
        self.assertIn("1 [dangling-path]", result.stdout)
        self.assertNotIn("other.md", result.stdout)

        full = self.report("--root", "pkg")
        self.assertNotIn(clean, full)
        (lead,) = full["omp/commands/other.md"]["leads"]
        self.assertEqual(lead["target"], "skill://check#removed")

    def test_unscanned_targets_fail_without_partial_output(self):
        self.put("AGENTS.md", "Check.\n")
        self.put("notes.md", "Not guidance.\n")
        self.put("fixtures/AGENTS.md", "Skipped.\n")
        for path in (
            "missing.md",
            "notes.md",
            "fixtures/AGENTS.md",
            "fixtures",
            "../AGENTS.md",
            str(self.project / "AGENTS.md"),
        ):
            with self.subTest(path=path):
                result = self.run_audit("--json", "--files", "AGENTS.md", path)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(path, result.stderr)
                self.assertEqual(result.stdout, "")
        self.assertNotEqual(self.run_audit("--files").returncode, 0)

    def test_unscanned_files_report_checkout_root_not_session_directory(self):
        self.put(".git/HEAD", "ref: refs/heads/main\n")
        self.put("pkg/AGENTS.md", "Check.\n")
        self.put("docs/setup.md", "Setup.\n")
        self.put(".omp/WATCHDOG.yml", "enabled: true\n")
        args = (
            "--root",
            "pkg",
            "--files",
            "pkg/AGENTS.md",
            "missing.md",
            "docs/setup.md",
            ".omp/WATCHDOG.yml",
        )
        for flags in ((), ("--json",)):
            with self.subTest(flags=flags):
                result = self.run_audit(*flags, *args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn(f"Audit root: {self.project.resolve()}\n", result.stderr)
                self.assertIn(
                    "not scanned: .omp/WATCHDOG.yml, docs/setup.md, missing.md",
                    result.stderr,
                )
                self.assertNotIn("pkg/AGENTS.md", result.stderr)

    def test_selected_skill_layout_leads_are_not_lost(self):
        self.put("skills/check/SKILL.md", "---\ndescription: Check\n---\nCheck.\n")
        path = "skills/check/stray.py"
        self.put(path, "pass\n")
        (lead,) = self.report("--files", path)[path]["leads"]
        self.assertEqual(lead["kind"], "skill-root-file")

    def test_text_groups_results_and_nonexistent_root_is_an_error(self):
        self.put("AGENTS.md", "Read `docs/gone.md`.\n")
        self.put(".omp/RULES.md", "For now this holds.\n")
        result = self.run_audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("AGENTS.md (1 lines, 21 bytes)", result.stdout)
        self.assertIn(".omp/RULES.md (1 lines, 20 bytes)", result.stdout)
        self.assertIn(
            "1 [dangling-path] Read `docs/gone.md`. → docs/gone.md", result.stdout
        )
        self.assertNotEqual(self.run_audit("--root", "does-not-exist").returncode, 0)


if __name__ == "__main__":
    unittest.main()
