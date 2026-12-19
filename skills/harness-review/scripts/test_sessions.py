import gzip
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCRIPT = Path(__file__).parent / "sessions.py"
START = datetime(2026, 1, 24, tzinfo=UTC)


def text(value):
    return {"type": "text", "text": value}


def call(tool, *, call_id=None, **arguments):
    return {
        "type": "toolCall",
        "id": call_id or f"call-{tool}",
        "name": tool,
        "arguments": arguments,
    }


class Log:
    def __init__(self, path, cwd, name="root", **header):
        self.path = path
        self.rows = [
            dict(
                type="session",
                version=3,
                id=name,
                cwd=str(cwd),
                timestamp=START.isoformat(),
                **header,
            )
        ]

    def add(self, kind, *, parent=True, **fields):
        previous = self.rows[-1].get("id") if len(self.rows) > 1 else None
        self.rows.append(
            dict(
                type=kind,
                id=f"{len(self.rows):08x}",
                timestamp=(START + timedelta(seconds=len(self.rows))).isoformat(),
                parentId=previous if parent is True else parent,
                **fields,
            )
        )
        return self.rows[-1]["id"]

    def say(self, role, *blocks, parent=True, **meta):
        return self.add(
            "message",
            parent=parent,
            message=dict(role=role, content=list(blocks), **meta),
        )

    def result(self, tool, value="ok", *, call_id=None, **meta):
        return self.say(
            "toolResult",
            text(value),
            toolCallId=call_id or f"call-{tool}",
            toolName=tool,
            **meta,
        )

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        content = "".join(json.dumps(row) + "\n" for row in self.rows)
        if self.path.suffix == ".gz":
            with gzip.open(self.path, "wt", encoding="utf-8") as f:
                f.write(content)
        else:
            self.path.write_text(content)


class SessionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.project = base / "project"
        self.project.mkdir()
        self.agent = base / "agent"
        self.root = self.agent / "sessions"
        self.log = Log(
            self.root
            / f"--{str(self.project)[1:].replace('/', '-')}--"
            / "private-root.jsonl",
            self.project,
        )
        self.env = dict(
            os.environ,
            PI_SESSION_FILE="",
            PI_CODING_AGENT_DIR=str(self.agent),
            OMP_PROFILE="",
        )

    def cli(self, *args):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                SCRIPT,
                "--project",
                self.project,
                "--since",
                "2026-01-24",
                "--until",
                "2026-01-25",
                *args,
            ],
            capture_output=True,
            text=True,
            env=self.env,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def scan(self, *others, args=()):
        for log in (self.log, *others):
            log.save()
        return self.cli(*args)

    def test_summary_keeps_ranked_refs_and_gaps_when_leads_overflow(self):
        self.log.add("session_init", tools=["read"], systemPrompt="private")
        self.log.result("read", "orphan")
        for i in range(10):
            self.log.say("assistant", call(f"tool{i}"))
            self.log.result(f"tool{i}", isError=True)
        self.log.say("assistant", model="fast", stopReason="error")
        self.log.say("assistant", model="fast", stopReason="error")
        summary = self.scan()
        full = self.cli("--full")
        self.assertEqual(summary["coverage"]["gaps"], {"unlinked_result": 1})
        self.assertEqual(summary["coverage"], full["coverage"])
        self.assertEqual(summary["window"], full["window"])
        self.assertEqual(summary["leads"], full["leads"][:10])
        self.assertEqual(summary["omitted_leads"], 1)
        self.assertEqual(summary["leads"][0]["signal"], "model-error")
        self.assertEqual(full["leads"][-1]["subject"], "tool9")
        self.assertEqual(full["recorded_contexts"][0]["tools"], ["read"])
        self.assertNotIn("recorded_contexts", summary)
        self.assertNotIn("private", json.dumps(full))

    def test_metadata_only_with_local_evidence_locator(self):
        self.log.say("user", text("private request"))
        self.log.say(
            "assistant", call("bash", command="private command"), text("private reply")
        )
        self.log.result("bash", "private error", details={"exitCode": 2})
        self.log.say("user", text("No, I asked for private changes"))
        self.log.say(
            "user", text("No, do not count me"), attribution="agent", steering=True
        )
        self.log.say("assistant", call("private tool?api_key=x"))
        self.log.save()
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        report = self.cli()
        self.assertNotIn("private", json.dumps(report))
        self.assertNotIn(str(self.project), json.dumps(report))
        self.assertEqual(
            {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, before
        )
        leads = {row["signal"]: row for row in report["leads"]}
        self.assertEqual(leads["possible-correction"]["count"], 1)
        error = leads["tool-error"]
        self.assertEqual(error["subject"], "bash")
        source, line = error["refs"][0].split(":")
        self.assertEqual(line, "4")
        self.assertEqual(self.cli("--locate", source), str(self.log.path))

    def test_signal_ranking_uses_breadth_and_prevents_cross_branch_retries(self):
        pivot = self.log.say("user", text("work"))
        for call_id in ("first", "second", "third"):
            self.log.say("assistant", call("read", call_id=call_id, path="same"))
            self.log.result("read", "é" * 9000, call_id=call_id)
        self.log.say("assistant", call("read", call_id="fourth", path="different"))
        self.log.result("read", call_id="fourth")
        self.log.say("assistant", call("read", path="same"), parent=pivot)
        self.log.result("read", isError=True)
        self.log.say("user", text("again"))
        self.log.say("assistant", call("read", path="same"))
        self.log.result("read")
        other = Log(self.log.path.with_name("other.jsonl"), self.project, "other")
        other.say("assistant", call("read", path="different"))
        other.result("read", isError=True)
        report = self.scan(other, args=("--full",))
        self.assertEqual(report["leads"][0]["signal"], "tool-error")
        self.assertEqual(report["leads"][0]["families"], 2)
        self.assertEqual(
            [(row["signal"], row["subject"], row["count"]) for row in report["leads"]],
            [
                ("tool-error", "read", 2),
                ("large-result", "read", 3),
                ("repeat-call", "read", 2),
            ],
        )
        self.assertEqual(report["tools"]["read"]["max_text_bytes"], 18000)
        self.assertEqual(report["tools"]["read"]["calls"], 7)

    def test_worker_inventory_is_not_receipt_and_reads_require_success(self):
        worker = Log(
            self.log.path.with_suffix("") / "Worker.jsonl",
            self.project,
            "worker",
            forkTrigger="task",
        )
        worker.add(
            "session_init",
            agent="worker",
            tools=["read", "lsp"],
            mountedTools=["lsp"],
            skills=["unused", "check"],
            hiddenSkills=["check"],
            systemPrompt=["<skills>\n- unused: private policy\n</skills>"],
        )
        worker.say("assistant", call("read", path="skill://failed"))
        worker.result("read", isError=True)
        worker.say("assistant", call("read", path="skill://check;skill://missing"))
        worker.result(
            "read",
            "private body",
            details={
                "notes": ["Could not read skill://missing: private"],
                "displayReadTargets": ["skill://check", "skill://missing"],
            },
        )
        worker.say("assistant", call("read", path="skill://part:1-4"))
        worker.result("read")
        worker.add(
            "custom_message",
            customType="skill-prompt",
            content="Skill: /private/auto/SKILL.md",
        )
        worker.add(
            "custom_message",
            customType="skill-prompt",
            details={"name": "explicit"},
            attribution="user",
            content="private prompt",
        )
        worker.add(
            "custom_message",
            customType="skill-prompt",
            details={"name": "excluded"},
            excludeFromContext=True,
        )
        worker.add("ttsr_injection", injectedRules=["guard"])
        report = self.scan(worker, args=("--full",))
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(report["loads"]["skill:check"]["read"], 1)
        self.assertEqual(report["loads"]["skill:explicit"]["invoked"], 1)
        self.assertEqual(report["loads"]["skill:auto"]["autoload"], 1)
        self.assertEqual(report["loads"]["rule:guard"]["injection"], 1)
        self.assertEqual(
            set(report["loads"]),
            {"skill:check", "skill:auto", "skill:explicit", "rule:guard"},
        )
        (context,) = report["recorded_contexts"]
        self.assertEqual(context["mounted"], ["lsp"])
        self.assertEqual(context["listed_skills"], ["unused"])
        self.assertEqual(context["hidden_skills"], ["check"])

    def test_fork_copies_do_not_inflate_spend_and_missing_usage_is_not_zero(self):
        self.log.say(
            "assistant",
            text("done"),
            model="fast",
            usage={"totalTokens": 10, "cost": {"total": 0.125}},
            duration=20,
        )
        fork = Log(
            self.log.path.with_name("fork.jsonl"),
            self.project,
            "fork",
            parentSession=str(self.log.path),
            forkTrigger="fork",
        )
        fork.rows.extend(self.log.rows[1:])
        fork.add(
            "model_usage",
            purpose="ttsr",
            model="judge",
            usage={"input": 7, "output": 2, "cost": {"total": 0}},
            duration=100,
        )
        fork.say(
            "assistant", model="fast", stopReason="error", errorMessage="private reason"
        )
        report = self.scan(fork, args=("--full",))
        chat = report["usage"]["fast"]["assistant"]
        self.assertEqual(chat["requests"], 2)
        self.assertEqual(chat["totalTokens"], {"sum": 10, "observations": 1})
        self.assertEqual(chat["cost"], {"sum": 0.125, "observations": 1})
        self.assertEqual(chat["duration_ms"]["sum"], 20)
        judge = report["usage"]["judge"]["ttsr"]
        self.assertEqual(judge["input"]["sum"], 7)
        self.assertEqual(judge["cost"]["observations"], 1)
        self.assertNotIn("totalTokens", judge)
        self.assertEqual(report["leads"][0]["signal"], "model-error")

    def test_copied_worker_prefix_preserves_new_results_and_repeats(self):
        fork = Log(
            self.log.path.with_name("z.jsonl"),
            self.project,
            "fork",
            parentSession="root",
        )
        slot = "Team/Worker.jsonl"
        original = Log(self.log.path.with_suffix("") / slot, self.project, "worker")
        original.say(
            "assistant",
            call("read", path="skill://check"),
            model="fast",
            usage={"totalTokens": 12},
        )
        copy = Log(fork.path.with_suffix("") / slot, self.project, "worker")
        copy.rows.extend(original.rows[1:])
        copy.result("read")
        copy.say("assistant", call("read", path="skill://check"), model="fast")
        independent = Log(
            fork.path.with_suffix("") / "Other.jsonl", self.project, "worker"
        )
        independent.rows.extend(original.rows[1:])

        report = self.scan(fork, original, copy, independent, args=("--full",))
        self.assertEqual(report["coverage"]["workers"], 3)
        self.assertEqual(report["coverage"]["copies_skipped"], 1)
        self.assertEqual(report["coverage"]["gaps"], {})
        self.assertEqual(report["tools"]["read"]["calls"], 3)
        self.assertEqual(report["usage"]["fast"]["assistant"]["totalTokens"]["sum"], 24)
        self.assertEqual(report["loads"]["skill:check"]["read"], 1)
        self.assertEqual(
            [(r["signal"], r["count"]) for r in report["leads"]], [("repeat-call", 1)]
        )

    def test_matching_worker_names_do_not_hide_independent_activity(self):
        fork = Log(
            self.log.path.with_name("z.jsonl"),
            self.project,
            "fork",
            parentSession="root",
        )
        workers = []
        for owner in (self.log, fork):
            for name, identity in (
                ("distinct", owner.rows[0]["id"]),
                ("missing", None),
                ("diverged", "same"),
            ):
                worker = Log(
                    owner.path.with_suffix("") / f"{name}.jsonl", self.project, identity
                )
                tokens = 2 if name == "diverged" and owner is fork else 1
                worker.say("assistant", model="fast", usage={"totalTokens": tokens})
                workers.append(worker)
        report = self.scan(fork, *workers, args=("--full",))
        self.assertEqual(report["coverage"]["copies_skipped"], 0)
        self.assertEqual(report["usage"]["fast"]["assistant"]["totalTokens"]["sum"], 7)

    def test_archived_parent_path_links_through_forward_reference(self):
        original = self.log.path
        self.log.path = original.with_suffix(".jsonl.gz")
        self.log.say("assistant", call("read", path="same"))
        fork = Log(
            self.log.path.with_name("a.jsonl"),
            self.project,
            "fork",
            parentSession=str(original),
        )
        fork.rows.extend(self.log.rows[1:])
        child = Log(
            self.log.path.with_name("z.jsonl"),
            self.project,
            "child",
            continuationOf="fork",
        )
        child.rows.extend(fork.rows[1:])
        child.say("assistant", call("read", path="same"))
        report = self.scan(fork, child, args=("--full",))
        self.assertEqual(report["coverage"]["families"], 1)
        self.assertEqual(report["coverage"]["copies_skipped"], 2)
        self.assertEqual(report["tools"]["read"]["calls"], 2)
        self.assertEqual(report["leads"][0]["signal"], "repeat-call")
        self.assertNotIn("private", json.dumps(report))

    def test_shared_workers_stay_private_when_either_main_is_skipped(self):
        archive = Log(self.log.path.with_suffix(".jsonl.gz"), self.project, "archived")
        worker = Log(
            self.log.path.with_suffix("") / "Worker.jsonl", self.project, "worker"
        )
        self.log.add("compaction")
        archive.add("compaction")
        worker.add("reset_boundary")
        for log in (self.log, archive, worker):
            log.save()
        for main in (self.log.path, archive.path):
            for live in (True, False):
                with self.subTest(main=main.name, live=live):
                    self.env["PI_SESSION_FILE"] = str(main) if live else ""
                    args = () if live else ("--exclude", main.name)
                    report = self.cli(*args)
                    self.assertEqual(report["coverage"]["workers"], 0)
                    self.assertEqual(report["coverage"]["transcripts"], 1)
                    self.assertEqual(
                        [r["signal"] for r in report["leads"]], ["compaction"]
                    )

    def test_exact_parent_wins_over_archive_and_worker_tree_is_scanned_once(self):
        archive = Log(self.log.path.with_suffix(".jsonl.gz"), self.project, "archived")
        self.log.add("compaction")
        archive.add("reset_boundary")
        fork = Log(
            self.log.path.with_name("z.jsonl"),
            self.project,
            "fork",
            parentSession=str(self.log.path),
        )
        fork.rows.extend(self.log.rows[1:])
        worker = Log(
            self.log.path.with_suffix("") / "Worker.jsonl", self.project, "worker"
        )
        worker.add("compaction")
        report = self.scan(archive, fork, worker)
        self.assertEqual(report["coverage"]["families"], 2)
        self.assertEqual(report["coverage"]["workers"], 1)
        self.assertEqual(report["coverage"]["copies_skipped"], 1)
        self.assertEqual(report["leads"][0]["families"], 1)

    def test_uncertain_lineage_does_not_merge_independent_journals(self):
        def journal(name, **meta):
            return Log(
                self.log.path.with_name(name + ".jsonl"), self.project, name, **meta
            )

        duplicate = journal("duplicate")
        duplicate.rows[0]["id"] = "root"
        others = [
            duplicate,
            journal("a", parentSession="root"),
            journal("b", parentSession="root"),
            journal("c", parentSession="private-missing"),
            journal("d", parentSession="private-missing"),
            journal("e", parentSession="f"),
            journal("f", parentSession="e"),
            journal("g", parentSession="external", forkTrigger="task"),
        ]
        for log in (self.log, *others):
            log.add("compaction")
        report = self.scan(*others)
        self.assertEqual(
            report["coverage"]["lineage"],
            {"ambiguous_parent": 2, "unresolved_parent": 2, "parent_cycle": 2},
        )
        self.assertEqual(report["coverage"]["families"], 9)
        self.assertEqual(report["leads"][0]["count"], 9)
        self.assertNotIn("private", json.dumps(report))

    def test_range_aliases_are_excerpts_not_skill_loads(self):
        for base in ("skill://check", "private/check/SKILL.md"):
            for selector in (
                "L10-L40",
                "1..4",
                "1..",
                "L2+L3",
                "raw:L5",
                "1-30,:-3:raw",
            ):
                self.log.say("assistant", call("read", path=f"{base}:{selector}"))
                self.log.result("read")
        report = self.scan(args=("--full",))
        self.assertEqual(report["loads"], {})
        self.assertEqual(
            report["skill_reads"], {"skill:check": {"uri_range": 6, "path_range": 6}}
        )

    def test_full_report_breaks_down_requested_skill_targets_without_changing_loads(
        self,
    ):
        for target in (
            "skill://check",
            "private/check/SKILL.md",
            "skill://check:1-4",
            "private/check/SKILL.md:3-8",
            "skill://check:raw:1-2",
            "private/check/SKILL.md:raw",
        ):
            self.log.say("assistant", call("read", path=target))
            self.log.result("read")
        self.log.say("assistant", call("read", path="skill://check:1"))
        self.log.result("read", isError=True)
        self.log.say("assistant", call("read", path="skill://check;skill://check:2"))
        self.log.result(
            "read",
            details={
                "notes": ["Could not read skill://check:2: private"],
                "displayReadTargets": ["skill://check", "skill://check:2"],
            },
        )
        report = self.scan(args=("--full",))
        self.assertEqual(report["loads"]["skill:check"]["read"], 3)
        self.assertEqual(
            report["skill_reads"],
            {"skill:check": {"uri": 2, "path": 2, "uri_range": 2, "path_range": 1}},
        )
        self.assertNotIn("private", json.dumps(report))
        self.assertNotIn("skill_reads", self.cli())

    def test_forks_resolve_forward_references_but_not_ambiguous_ids(self):
        def journal(name, session_id, **header):
            path = self.log.path.with_name(name + ".jsonl")
            return Log(path, self.project, session_id, **header)

        fork = journal("a", "child", parentSession="middle")
        middle = journal("b", "middle", continuationOf="root")
        for log in (self.log, middle, fork):
            log.add("compaction")
        copies = [journal(name, "duplicate") for name in ("c", "d")]
        ambiguous = journal("e", "other", parentSession="duplicate")
        for log in (*copies, ambiguous):
            log.add("reset_boundary")

        report = self.scan(fork, middle, *copies, ambiguous)
        self.assertEqual(report["coverage"]["copies_skipped"], 2)
        self.assertEqual(report["coverage"]["families"], 4)
        self.assertEqual(
            [(lead["signal"], lead["families"]) for lead in report["leads"]],
            [("reset_boundary", 3), ("compaction", 1)],
        )

    def test_copied_calls_link_new_results_and_sibling_overrides_are_local(self):
        pivot = self.log.say("assistant", call("read", path="skill://original"))
        fork = Log(
            self.log.path.with_name("z.jsonl"),
            self.project,
            "fork",
            parentSession="root",
        )
        fork.rows.extend(self.log.rows[1:])
        fork.say("assistant", call("read", path="skill://override"))
        fork.result("read")
        fork.say("toolResult", text("ok"), toolCallId="call-read", parent=pivot)

        report = self.scan(fork, args=("--full",))
        self.assertEqual(report["coverage"]["copies_skipped"], 1)
        self.assertEqual(report["coverage"]["gaps"], {})
        self.assertEqual(report["tools"]["read"]["calls"], 2)
        self.assertEqual(list(report["loads"]), ["skill:override", "skill:original"])

    def test_window_exclusions_live_tree_and_project_boundary(self):
        self.log.say("assistant", call("read", path="skill://valid"))
        self.log.result("read")
        self.log.add("compaction")
        self.log.save()
        os.utime(self.log.path, (1, 1))
        for name in ("sibling", "excluded", "live"):
            other = Log(
                self.log.path.with_name(name + ".jsonl"),
                self.project.with_name("project-other")
                if name == "sibling"
                else self.project,
                name,
            )
            other.say("assistant", call(name))
            other.result(name, isError=True)
            other.save()
        self.env["PI_SESSION_FILE"] = str(other.path.with_suffix("") / "Agent.jsonl")
        report = self.cli(
            "--since",
            "2026-01-24T00:00:02Z",
            "--until",
            "2026-01-24T00:00:03Z",
            "--exclude",
            "excluded*",
            "--full",
        )
        self.assertEqual(report["leads"], [])
        self.assertEqual(report["loads"]["skill:valid"]["read"], 1)
        self.assertEqual(report["coverage"]["transcripts"], 1)
        self.assertEqual(report["tools"]["read"]["calls"], 0)

    def test_out_of_window_journal_still_reports_broken_ancestry(self):
        self.log.add("compaction", parent="missing")
        cycle = self.log.add("compaction")
        self.log.rows[-1]["parentId"] = cycle
        report = self.scan(args=("--since", "2026-01-24T12:00:00Z"))
        self.assertEqual(report["coverage"]["transcripts"], 0)
        self.assertEqual(
            report["coverage"]["gaps"], {"missing_parent": 1, "unreachable": 1}
        )
        self.assertEqual(report["leads"], [])

    def test_explicit_file_can_be_outside_scope_but_directory_scan_cannot(self):
        self.log.rows[0]["cwd"] = str(self.project / "../other")
        self.log.add("compaction")
        self.assertEqual(self.scan()["coverage"]["transcripts"], 0)
        report = self.cli("--sessions", self.log.path)
        self.assertEqual(report["leads"][0]["signal"], "compaction")

    def test_unavailable_current_context_does_not_hide_history(self):
        self.log.add("compaction")
        report = self.scan(args=("--current",))
        self.assertEqual(report["current_base"]["status"], "unset")
        self.env["PI_SESSION_FILE"] = str(self.root / "stale.jsonl")
        report = self.cli("--current")
        self.assertEqual(report["current_base"]["status"], "missing")
        self.assertEqual(report["coverage"]["transcripts"], 1)
        self.env["PI_SESSION_FILE"] = str(self.log.path)
        report = self.cli("--current", "--inventory-only")
        self.assertEqual(report["current_base"]["status"], "no_session_init")

    def test_partial_read_counts_only_linked_targets_in_request_order(self):
        self.log.say("assistant", call("read", path="skill://a; skill://b; skill://c"))
        self.log.result(
            "read",
            details={
                "displayReadTargets": ["skill://c", "skill://b", "skill://a"],
                "displayReadTargetLinks": ["c", None, "a"],
            },
        )
        loads = self.scan(args=("--full",))["loads"]
        self.assertEqual(list(loads), ["skill:a", "skill:c"])

    def test_namespaced_skill_read_needs_whole_skill_evidence(self):
        for path, target in (
            ("skill://tools/verify", "/skills/verify/SKILL.md"),
            ("skill://tools/guide.md", "/skills/tools/guide.md"),
        ):
            self.log.say("assistant", call("read", path=path))
            self.log.result("read", details={"resolvedPath": target})
        loads = self.scan(args=("--full",))["loads"]
        self.assertEqual(list(loads), ["skill:tools/verify"])
        self.assertEqual(loads["skill:tools/verify"]["read"], 1)

    def test_covers_truncated_and_compressed_journals(self):
        self.log.say("assistant", call("edit"))
        self.log.result("edit", "private", isError=True)
        self.log.save()
        with self.log.path.open("ab") as stream:
            stream.write(b"{private")
        archive = Log(
            self.log.path.with_name("archive.jsonl.gz"), self.project, "archive"
        )
        archive.add(
            "custom_message", customType="tool-call-loop-redirect", content="private"
        )
        archive.save()
        report = self.cli()
        self.assertEqual(report["coverage"]["gaps"]["malformed"], 1)
        self.assertCountEqual(
            [(row["signal"], row["subject"], row["count"]) for row in report["leads"]],
            [("tool-error", "edit", 1), ("loop-redirect", "harness", 1)],
        )

    def test_inventory_only_omits_history_and_config_contents(self):
        for base, path in [
            (self.project / ".omp", "config.yml"),
            (self.agent, "hooks/pre/guard.ts"),
            (self.agent, "skills/check/SKILL.md"),
            (self.project / ".omp", "skills/check/SKILL.md"),
            (self.project, "AGENTS.md"),
        ]:
            target = base / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("private")
        report = self.cli("--inventory-only")
        self.assertNotIn("private", json.dumps(report))
        self.assertNotIn("coverage", report)
        self.assertEqual(report["local_files"]["project"][".omp/config.yml"], 7)
        self.assertEqual(report["local_files"]["agent"]["hooks/pre/guard.ts"], 7)
        self.assertEqual(report["local_files"]["project"]["AGENTS.md"], 7)
        self.assertEqual(report["overlapping_files"], ["skills/check/SKILL.md"])

    def test_current_base_is_separate_from_sample_and_uses_latest_snapshot(self):
        self.log.add("session_init", tools=["old"])
        self.log.add(
            "session_init",
            tools=["read"],
            readOnly=True,
            modelRole="slow",
            systemPrompt="private",
            compactionThreshold={"thresholdPercent": 80, "private": "secret"},
        )
        self.log.say("assistant", call("read", path="private"))
        self.env["PI_SESSION_FILE"] = str(self.log.path)
        report = self.scan(args=("--current", "--full"))
        self.assertEqual(report["current_base"]["status"], "available")
        self.assertEqual(report["current_base"]["tools"], ["read"])
        self.assertEqual(report["current_base"]["modelRole"], "slow")
        self.assertTrue(report["current_base"]["readOnly"])
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(report["coverage"]["live_skipped"], 1)
        self.assertEqual(report["tools"], {})

    def test_named_file_ignores_neighbors_and_orphan_does_not_inherit_read(self):
        pivot = self.log.say("user", text("review"))
        self.log.say("assistant", call("read", path="skill://hidden"))
        self.log.say(
            "toolResult",
            text("not that body"),
            toolCallId="call-read",
            toolName="read",
            parent=pivot,
        )
        other = Log(self.log.path.with_name("other.jsonl"), self.project, "other")
        other.add("compaction")
        report = self.scan(other, args=("--sessions", self.log.path, "--full"))
        self.assertEqual(report["leads"], [])
        self.assertEqual(report["loads"], {})
        self.assertEqual(report["coverage"]["gaps"]["unlinked_result"], 1)

    def test_job_failure_and_guard_are_distinct_from_tool_failure(self):
        self.log.say("assistant", call("bash", command="private"))
        parent = self.log.result(
            "bash", "running", details={"async": {"state": "running", "jobId": "one"}}
        )
        self.log.add(
            "custom",
            customType="job_result",
            data={
                "toolName": "bash",
                "result": {"details": {"exitCode": 2, "async": {"jobId": "one"}}},
            },
        )
        self.log.add(
            "custom_message",
            customType="async-result",
            parent=parent,
            details={"jobs": [{"type": "bash", "jobId": "one", "exitCode": 2}]},
        )
        self.log.add(
            "custom",
            customType="tool_approval_resolved",
            data={"toolName": "edit", "approved": False},
        )
        report = self.scan()
        self.assertCountEqual(
            [(row["signal"], row["subject"], row["count"]) for row in report["leads"]],
            [("approval-block", "edit", 1), ("job-error", "bash", 1)],
        )


if __name__ == "__main__":
    unittest.main()
