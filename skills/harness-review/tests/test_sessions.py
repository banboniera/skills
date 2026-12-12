import gzip
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "sessions.py"
START = datetime(2026, 1, 24, tzinfo=UTC)


def text(value):
    return {"type": "text", "text": value}


def call(tool, **arguments):
    return {
        "type": "toolCall",
        "id": f"call-{tool}",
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

    def result(self, tool, value="ok", **meta):
        return self.say(
            "toolResult", text(value), toolCallId=f"call-{tool}", toolName=tool, **meta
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
        for _ in range(3):
            self.log.say("assistant", call("read", path="same"))
            self.log.result("read", "é" * 9000)
        self.log.say("assistant", call("read", path="same"), parent=pivot)
        self.log.result("read", isError=True)
        self.log.say("user", text("again"))
        self.log.say("assistant", call("read", path="same"))
        self.log.result("read")
        other = Log(self.log.path.with_name("other.jsonl"), self.project, "other")
        other.say("assistant", call("read", path="different"))
        other.result("read", isError=True)
        report = self.scan(other)
        self.assertEqual(report["leads"][0]["signal"], "tool-error")
        self.assertEqual(report["leads"][0]["families"], 2)
        self.assertEqual(
            {row["signal"]: row["count"] for row in report["leads"]},
            {"repeat-call": 2, "large-result": 3, "tool-error": 2},
        )
        self.assertEqual(report["tools"]["read"]["max_text_bytes"], 18000)
        self.assertEqual(report["tools"]["read"]["calls"], 6)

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
        report = self.scan(worker)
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
        report = self.scan(fork)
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
        )
        self.assertEqual(report["leads"], [])
        self.assertEqual(report["loads"]["skill:valid"]["read"], 1)
        self.assertEqual(report["coverage"]["transcripts"], 1)
        self.assertEqual(report["tools"]["read"]["calls"], 0)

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
        self.assertEqual(
            {x["signal"] for x in report["leads"]}, {"tool-error", "loop-redirect"}
        )

    def test_inventory_only_does_not_read_history_or_expose_config(self):
        self.log.say("assistant", call("bash"))
        self.log.save()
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
        report = self.scan(args=("--current",))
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
        report = self.scan(other, args=("--sessions", self.log.path))
        self.assertEqual(report["leads"], [])
        self.assertEqual(report["loads"], {})
        self.assertEqual(report["coverage"]["gaps"]["unlinked_result"], 1)

    def test_job_failure_and_guard_are_distinct_from_tool_failure(self):
        self.log.say("assistant", call("bash", command="private"))
        self.log.result(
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
            details={"jobs": [{"type": "bash", "jobId": "one", "exitCode": 2}]},
        )
        self.log.add(
            "custom",
            customType="tool_approval_resolved",
            data={"toolName": "edit", "approved": False},
        )
        report = self.scan()
        self.assertEqual(
            {x["signal"]: x["count"] for x in report["leads"]},
            {"approval-block": 1, "job-error": 1},
        )


if __name__ == "__main__":
    unittest.main()
