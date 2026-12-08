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
        self.script = Path(__file__).with_name("audit.py").resolve()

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

    def report(self, *args):
        result = self.run_audit("--json", *args)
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
        self.assertEqual(report["decisions.md"]["leads"][0]["line"], 1)

    def test_placement_matches_unique_documented_homes_not_code_or_shared_terms(self):
        self.put(
            "AGENTS.md",
            "Use LedgerFence for effect ordering.\n"
            "Use ReceiptJournal for historical records.\n"
            "Reserve consignee manifests carefully.\n"
            "Use SharedFilter for broad filtering.\n"
            "Use UndocumentedClock to compute a date.\n"
            "Resolve via `crates/platform/src/config.rs`.\n"
            "Open `skill://fiscal` for ReceiptJournal procedures.\n"
            "Use AgreementCheck before merging.\n",
        )
        self.put(
            "crates/ledger.rs",
            "//! LedgerFence orders effects. SharedFilter is available.\n",
        )
        self.put(
            "crates/search.rs",
            "/// SharedFilter omits archived rows.\npub struct UndocumentedClock;\n",
        )
        self.put(
            ".omp/skills/fiscal/SKILL.md",
            "---\nname: fiscal\n---\nReceiptJournal links refunds.\n",
        )
        self.put("shipping.py", '"""Consignee manifests capture shipments."""\n')
        self.put(
            ".omp/rules/merge.md",
            "---\ndescription: Merge checks\n---\nAgreementCheck handles merges.\n",
        )
        self.put(
            "crates/platform/src/config.rs",
            "//! Re-exports settings declared in crates/platform/src/config.rs.\n",
        )
        self.assertEqual(
            [(lead["line"], lead["target"]) for lead in self.leads("placement")],
            [
                (1, "crates/ledger.rs"),
                (2, ".omp/skills/fiscal/SKILL.md"),
                (3, "shipping.py"),
                (6, "crates/platform/src/config.rs"),
                (8, ".omp/rules/merge.md"),
            ],
        )

    def test_authority_citations_suppress_leads_not_legal_syntax(self):
        self.put(
            "AGENTS.md",
            "Retain the files as required by VendorCorp.\n"
            "The regulation requires preserving an export.\n"
            "For compliance follow the specified policy.\n"
            "The law requires this ([official text](https://example.test/act)).\n"
            "This is a legal requirement under Regulation (EU) 2016/679.\n"
            "The field is required by the endpoint.\n"
            "Preserve the fields as required by VendorCorp.\n"
            "Source: [vendor terms](https://example.test/terms).\n"
            "A trailing comma is legal in this language.\n"
            "Our queue requires a retry.\n",
        )
        self.assertEqual(
            [lead["line"] for lead in self.leads("outside-authority")], [1, 2, 3]
        )

    def test_runtime_claims_not_a_docs_pointer_or_product_load(self):
        self.put(
            "AGENTS.md",
            "Most rules arrive only\n"
            "after an edit matches.\n"
            "Subagents see the sticky rules.\n"
            "The context file loads into the system prompt.\n"
            "Set `interruptMode` to `never`.\n"
            "The loader loads into new arrays.\n"
            "See the [TTSR docs](omp://ttsr-injection-lifecycle.md).\n"
            "Subagents gather evidence read-only.\n"
            "```yaml\ninterruptMode: never\n```\n",
        )
        self.assertEqual(
            [lead["line"] for lead in self.leads("harness-behavior")], [1, 3, 4, 5]
        )

    def test_approval_lines_include_provenance_text_and_not_generic_approval_fields(
        self,
    ):
        self.put(
            "AGENTS.md",
            "A schema change needs approval.\n"
            "You may restart the worker without asking.\n"
            "Ask first before dropping data.\n"
            "Operators are allowed to schedule report jobs.\n"
            "The approval record is unique per request.\n",
        )
        self.assertEqual(
            [(lead["line"], lead["text"]) for lead in self.leads("approval")],
            [
                (1, "A schema change needs approval."),
                (2, "You may restart the worker without asking."),
                (3, "Ask first before dropping data."),
                (4, "Operators are allowed to schedule report jobs."),
            ],
        )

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

    def test_uri_checks_ignore_placeholders_and_resolve_local_and_installed_names(self):
        self.put(
            "AGENTS.md",
            "See `rule://checkout`, `skill://verify/setup.md`, and `skill://installed`.\n"
            "See `rule://retired`, `skill://missing` and `skill://verify/gone.md`.\n"
            "Read `rule://<name>` and `skill://<name>` to see the syntax.\n",
        )
        self.put(
            ".omp/rules/checkout.md",
            "---\ndescription: Checkout\n---\nCheckout behavior.\n",
        )
        self.put("skills/verify/SKILL.md", "---\nname: verify\n---\nSkill body.\n")
        self.put("skills/verify/setup.md", "## Setup\n")
        installed = self.home / "agent/skills/installed/SKILL.md"
        installed.parent.mkdir(parents=True)
        installed.write_text(
            "---\nname: installed\n---\nInstalled.\n", encoding="utf-8"
        )
        self.assertEqual(
            [(lead["line"], lead["target"]) for lead in self.leads("dangling-uri")],
            [
                (2, "rule://retired"),
                (2, "skill://missing"),
                (2, "skill://verify/gone.md"),
            ],
        )

    def test_an_empty_agent_dir_means_the_default_one(self):
        self.put("AGENTS.md", "See `skill://installed`.\n")
        installed = self.home / ".omp/agent/skills/installed/SKILL.md"
        installed.parent.mkdir(parents=True)
        installed.write_text(
            "---\nname: installed\n---\nInstalled.\n", encoding="utf-8"
        )
        result = self.run_audit("--json", agent_dir="")
        self.assertEqual(result.returncode, 0, result.stderr)
        leads = {e["path"]: e for e in json.loads(result.stdout)["files"]}["AGENTS.md"]
        self.assertEqual(
            [lead for lead in leads["leads"] if lead["kind"] == "dangling-uri"], []
        )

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

    def test_time_words_ignore_identifiers_commands_and_fences(self):
        self.put(
            "AGENTS.md",
            "Currently use these settings.\n"
            "For now leave the new value alone.\n"
            "This was changed recently.\n"
            "Suspend the job until further notice.\n"
            "Use `/new`, `new()`, or `new_value` to begin; renew leases automatically.\n"
            "```text\nFor now is an example.\n```\n",
        )
        self.assertEqual(
            [lead["line"] for lead in self.leads("time-relative")], [1, 2, 3, 4]
        )

    def test_eval_mentions_search_only_guidance_and_only_prompt_or_criteria_fields(
        self,
    ):
        self.put(
            ".omp/rules/export.md",
            "## Export policy\nKeep this wording\nacross two lines.\n",
        )
        self.put("docs/unrelated.md", "## Retired section\nold exact wording\n")
        self.put(
            ".omp/evals/export/evals.json",
            '{"evals": [{\n'
            '  "prompt": "Follow the Retired section heading.",\n'
            '  "expectations": ["Quote the phrase \\"old exact wording\\".",\n'
            '                   "Quote the phrase \\"Keep this wording across two lines\\".",\n'
            '                   "No pointer to the old section."],\n'
            '  "origin": "Used to quote the phrase \\"another old phrase\\"."\n'
            '}, {"prompt": "Read AGENTS.md#export-policy."}]}\n',
        )
        self.put("AGENTS.md", "## Export policy\n")
        self.put(
            ".omp/evals/export/other.json",
            '{"criteria": [{"text": "Use the `Lost heading` section."}]}\n',
        )
        report = self.report()
        self.assertEqual(
            [
                (lead["line"], lead["target"])
                for lead in report[".omp/evals/export/evals.json"]["leads"]
            ],
            [(2, "Retired section"), (3, "old exact wording")],
        )
        self.assertEqual(
            report[".omp/evals/export/other.json"]["leads"][0]["target"], "Lost heading"
        )

    def test_eval_mentions_cover_heldout_batches_but_not_their_fixture_link(self):
        self.put("AGENTS.md", "## Export policy\n")
        self.put(
            ".omp/evals/export/heldout-2/evals.json",
            '{"heldout": true, "evals": [{"prompt": "Follow the Retired section heading."}]}\n',
        )
        self.put(
            ".omp/evals/export/fixtures/shop/notes.md",
            "Follow the Gone section heading.\n",
        )
        (self.project / ".omp/evals/export/heldout-2/fixtures").symlink_to(
            "../fixtures"
        )
        report = self.report()
        self.assertEqual(
            [
                lead["target"]
                for lead in report[".omp/evals/export/heldout-2/evals.json"]["leads"]
            ],
            ["Retired section"],
        )
        self.assertFalse([path for path in report if "/fixtures/" in path])

    def test_text_groups_results_and_nonexistent_root_is_an_error(self):
        self.put("AGENTS.md", "Currently ask first.\n")
        self.put(".omp/RULES.md", "For now this holds.\n")
        result = self.run_audit()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("AGENTS.md (1 lines, 21 bytes)", result.stdout)
        self.assertIn(".omp/RULES.md (1 lines, 20 bytes)", result.stdout)
        self.assertIn("1 [approval]", result.stdout)
        self.assertNotEqual(self.run_audit("--root", "does-not-exist").returncode, 0)


if __name__ == "__main__":
    unittest.main()
