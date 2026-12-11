import fcntl
import gzip
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import sessions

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


def notice(rule, mode):
    tag = "interrupt" if mode == "interrupt" else "reminder"
    return (
        f'<system-{tag} reason="rule_violation" rule="{rule}" path=".omp/rules/{rule}.md">\n'
        f"{mode}\n</system-{tag}>"
    )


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
                runtime={"version": "19.4.11"},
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

    def custom(self, custom_type, content, **fields):
        return self.add(
            "custom_message",
            customType=custom_type,
            content=content,
            display=False,
            attribution="agent",
            **fields,
        )

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("".join(json.dumps(row) + "\n" for row in self.rows))


class SessionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.project = base / "project"
        self.project.mkdir()
        self.root = base / "history"
        self.bundle = base / "bundle"
        self.findings = base / "findings.json"
        self.log = Log(
            self.root
            / f"--{str(self.project)[1:].replace('/', '-')}--"
            / "2026-01-24_root.jsonl",
            self.project,
        )
        self.env = dict(
            os.environ,
            GUIDANCE_SESSIONS=str(self.root),
            GUIDANCE_REVIEW_STATE=str(base / "state"),
            PI_SESSION_FILE="",
            PI_CODING_AGENT_DIR=str(base / "agent"),
        )

    def cli(self, *args, ok=True):
        result = subprocess.run(
            [sys.executable, SCRIPT, *map(str, args)],
            capture_output=True,
            text=True,
            env=self.env,
            check=False,
        )
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def scan(self, *logs, args=()):
        for log in (self.log, *logs):
            log.save()
        self.cli(
            "scan",
            "--project",
            self.project,
            "--since",
            "2026-01-24",
            "--until",
            "2026-01-25",
            "--out",
            self.bundle,
            *args,
        )
        return [
            json.loads(line)
            for line in (self.bundle / "facts.jsonl").read_text().splitlines()
        ]

    def test_cases_preserve_replay_location_and_exclude_empty_subject(self):
        for path, snippet in (("a.py", "token"), ("b.py", "")):
            self.log.say("assistant", call("write", path=path, content=snippet))
            self.log.result("write")
        self.scan()
        out = self.bundle / "cases.json"
        result = self.cli("cases", self.bundle, "--path", "*.py", "--out", out)
        self.assertIn("1 empty snippet", result.stderr)
        (case,) = json.loads(out.read_text())["rule_cases"]
        self.assertEqual((case["transcript"], case["line"]), (str(self.log.path), 2))
        self.assertFalse({"file", "instance", "session"} & case.keys())

    def test_inventory_identity_wins_over_the_repo_directory_name(self):
        project = self.project / "skills"
        project.mkdir()
        self.project = project
        self.log.path = (
            self.root / f"-{str(project)[1:].replace('/', '-')}" / self.log.path.name
        )
        self.log.rows[0]["cwd"] = str(project)
        for root in ("skills/reader", "custom/inspector"):
            directory = project / root
            directory.mkdir(parents=True)
            (directory / "SKILL.md").write_text("Real skill root")
        for target in (
            "skills/reader/reference.md",
            "custom/inspector/reference.md",
            "skills/unmarked/reference.md",
            str(project / "docs/superpowers/specs/design.md"),
            ".omp/commands/simplify.md",
            ".omp/rules/guard.md",
        ):
            path = project / target
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("Test guidance")
            self.log.say("assistant", call("read", path=target))
            self.log.result("read")
        facts = self.scan()
        self.assertEqual(
            [f["target"] for f in facts if f["kind"] == "READ"],
            [
                "skills/reader/reference.md",
                "custom/inspector/reference.md",
                ".omp/commands/simplify.md",
                ".omp/rules/guard.md",
            ],
        )
        report = self.cli("report", self.bundle).stdout
        self.assertIn(
            "skill://reader/reference.md: deliveries -; reads reference=1", report
        )
        self.assertIn(
            "skill://inspector/reference.md: deliveries -; reads reference=1", report
        )
        self.assertNotIn("skill://unmarked/", report)
        self.assertNotIn("skill://docs/", report)
        self.assertIn(
            f"{project}/.omp/commands/simplify.md: deliveries -; reads body=1", report
        )
        self.assertIn("rule://guard: deliveries -; reads body=1", report)

    def test_batch_reads_only_credit_parts_with_evidence_and_keep_selectors(self):
        self.log.say(
            "assistant",
            call("read", path="skill://one/doc.md:2-5;rule://missing;rule://ambiguous"),
        )
        self.log.result(
            "read",
            "2: retained text\n\n[Could not read rule://missing: not found]",
            isError=False,
            details={
                "notes": ["Could not read rule://missing: not found"],
                "displayReadTargets": ["skill://one/doc.md:2-5", "rule://missing"],
                "displayReadTargetLinks": ["/installed/one/doc.md", None],
            },
        )
        reads = [f for f in self.scan() if f["kind"] == "READ"]
        self.assertEqual(
            [(f["target"], f["extent"]) for f in reads],
            [
                ("skill://one/doc.md:2-5", "range"),
                ("rule://missing", "failed"),
                ("rule://ambiguous", "unknown"),
            ],
        )
        self.assertNotIn("rule://ambiguous:", self.cli("report", self.bundle).stdout)

    def test_structured_protocol_failure_survives_shaking(self):
        self.log.say("assistant", call("edit", path="a.py"))
        self.log.result(
            "edit",
            "[shaken ~104 tokens — recover: local://301.log (region 55)]",
            isError=True,
            details={"diff": "", "errorKind": "ambiguous_boundary"},
        )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("edit a.py failed (protocol)", packet)

    def test_nonzero_bash_exits_keep_foreground_and_delivery_citations(self):
        self.log.say("assistant", call("bash", command="check foreground"))
        self.log.result("bash", "bad", isError=False, details={"exitCode": 2})
        self.log.say("assistant", call("bash", command="check in background"))
        self.log.result(
            "bash",
            "running",
            isError=False,
            details={
                "async": {"state": "running", "jobId": "trial-py-4", "type": "bash"}
            },
        )
        self.log.add(
            "custom",
            customType="job_result",
            data={"toolCallId": "call-bash", "toolName": "bash"},
        )
        self.log.custom(
            "async-result",
            "Background job trial-py-4 failed",
            details={
                "jobs": [
                    {
                        "jobId": "trial-py-4",
                        "type": "bash",
                        "status": "failed",
                        "exitCode": 1,
                    }
                ]
            },
        )
        self.assertEqual(
            [
                (f["outcome"], f["refs"][0]["line"])
                for f in self.scan()
                if f["kind"] == "CALL"
            ],
            [("failed", 2), ("ok", 4), ("failed", 7)],
        )

    def test_async_failure_combines_only_matching_observations(self):
        citations = []
        for i in range(2):
            call_id = f"bash-{i}"
            self.log.say("assistant", call("bash", command="check") | {"id": call_id})
            self.log.say(
                "toolResult",
                text("running"),
                toolCallId=call_id,
                toolName="bash",
                details={
                    "async": {"state": "running", "jobId": "job-1", "type": "bash"}
                },
            )
            frame = {
                "content": [text("bad")],
                "details": {
                    "exitCode": 2,
                    "async": {"state": "failed", "jobId": "job-1", "type": "bash"},
                },
            }
            self.log.add(
                "custom",
                customType="job_result",
                data={"toolCallId": call_id, "toolName": "bash", "result": frame},
            )
            result_line = len(self.log.rows)
            self.log.custom(
                "async-result",
                "Job failed.",
                details={"jobs": [{"jobId": "job-1", "type": "bash", "exitCode": 2}]},
            )
            citations.append((result_line, len(self.log.rows)))
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        failures = [line for line in packet.splitlines() if "exit 2" in line]
        self.assertEqual(len(failures), 2)
        for row, (result, report) in zip(failures, citations, strict=True):
            self.assertIn(f"L{result},L{report}", row)
            for line in (result, report):
                self.assertIn(
                    "job-1",
                    self.cli("show", self.bundle, f"{self.log.path}:L{line}").stdout,
                )

    def test_shaken_ask_uses_structured_answers(self):
        self.log.say("assistant", call("ask", question="Approve both runs?"))
        self.log.result(
            "ask",
            "[shaken ~104 tokens — recover: local://301.log (region 55)]",
            details={
                "answers": [
                    {"name": "go", "question": "Approve", "answer": "Only if A passes."}
                ]
            },
        )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn('ASK "Approve" → "Only if A passes." L3', packet)

    def test_shaken_eval_uses_bounded_cell_output_and_keeps_benchmark_verdict(self):
        self.log.say("assistant", call("eval", code="grade()"))
        self.log.result(
            "eval",
            "[shaken ~104 tokens — recover: local://301.log (region 55)]",
            details={
                "cells": [
                    {"output": "Graded 36 runs\n" + "benchmark table " * 85},
                    {
                        "output": "## Cases (Gates: incomplete (1 incomplete); control gates)\n"
                    },
                ],
            },
        )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        rows = [
            line
            for line in packet.splitlines()
            if "Gates: incomplete (1 incomplete)" in line
        ]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].endswith(" L3"), rows[0])
        self.assertIn("Graded 36 runs", rows[0])
        self.assertNotIn("shaken", rows[0])
        self.assertLess(len(rows[0]), 330)
        self.assertIn(
            "benchmark table",
            self.cli("show", self.bundle, f"{self.log.path}:L3").stdout,
        )

    def test_packet_alias_legend_is_stable_across_pages(self):
        for prefix in (
            "source/long-root/working-files/",
            "other/a-different-long-root/",
        ):
            self.log.say("user", text("Start the next turn"))
            self.log.say("assistant", text("a" * 280))
            for suffix in ("one.py", "two.py", "three.py"):
                self.log.say("assistant", call("write", path=prefix + suffix))
                self.log.result("write")
                self.log.say("assistant", text("Keep the editing steps separate."))
        self.scan(args=("--budget", "700"))
        pages = [
            p.read_text().splitlines() for p in (self.bundle / "packets").glob("*.md")
        ]
        self.assertGreater(len(pages), 1)
        legends = [[line for line in page if line.startswith("$")] for page in pages]
        self.assertTrue(all(legend == legends[0] for legend in legends), legends)
        self.assertEqual(len(legends[0]), 2)
        self.assertTrue(
            all("Transcript stem (@):" not in "\n".join(page) for page in pages)
        )

    def test_packet_stem_keeps_main_and_child_citations_resolvable(self):
        self.log.path = self.log.path.with_name(
            "2026-01-24_" + "long-stem-" * 16 + ".jsonl"
        )
        self.log.say("user", text("review"))
        children = []
        for child_name in ("Scout", "Checker"):
            child = Log(
                self.log.path.with_suffix("") / f"{child_name}.jsonl",
                self.project,
                child_name,
                forkTrigger="task",
            )
            child.add("session_init", task="Verify")
            children.append(child)
        self.scan(*children)
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        stem_line = next(
            (
                line
                for line in packet.splitlines()
                if line.startswith("Transcript stem (@): ")
            ),
            "",
        )
        self.assertEqual(
            stem_line, f"Transcript stem (@): {self.log.path.with_suffix('')}"
        )
        self.assertNotIn("Transcript root:", packet)
        stem = stem_line.removeprefix("Transcript stem (@): ")
        for name, heading, body in (
            ("main", "@.jsonl", "review"),
            ("Scout", "@/Scout.jsonl", "Verify"),
        ):
            self.assertIn(f"## {name} · {heading}\n", packet)
            self.assertIn(
                body,
                self.cli(
                    "show", self.bundle, f"{heading.replace('@', stem, 1)}:L2"
                ).stdout,
            )

    def test_leads_index_disambiguates_main_and_child_and_excludes_routine_calls(self):
        self.log.say("user", text("review"))
        self.log.say("assistant", call("bash", command="check"))
        self.log.result("bash", details={"exitCode": 2})
        self.log.say(
            "assistant", stopReason="aborted", errorMessage="Interrupted by user"
        )
        self.log.say("assistant", call("read", path="routine.py"))
        self.log.result("read")
        child = Log(
            self.log.path.with_suffix("") / "Scout.jsonl",
            self.project,
            "child",
            forkTrigger="task",
        )
        child.say("user", text("review the output"))
        self.scan(child)
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        leads = next(
            (line for line in packet.splitlines() if line.startswith("Leads: ")), ""
        )
        self.assertIn("USER main:L2 Scout:L2", leads)
        self.assertIn("STOP user main:L5", leads)
        self.assertIn("failed CALL main:L3", leads)
        self.assertNotIn("L6", leads)
        self.assertNotIn("review", leads)
        self.assertLess(packet.index(leads), packet.index("### Turn"))

    def test_packet_evidence_is_unbulleted(self):
        self.log.say("user", text("Proceed"))
        self.log.say("assistant", call("bash", command="check"))
        self.log.result("bash")
        self.log.say("assistant", call("write", path="safe.txt"))
        self.log.result("write")
        self.log.say("assistant", text("Done."))
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertEqual(
            [
                line
                for line in packet.splitlines()
                if line.endswith((" L2", " L3", " L5", " L7"))
            ],
            [
                'USER "Proceed" L2',
                "CALLS bash L3",
                "EDITS safe.txt L5",
                'REPLY "Done." L7',
            ],
        )

    def test_packets_separate_quoted_evidence_from_labels_and_commands(self):
        self.log.say("user", text('Review "this"'))
        self.log.say("assistant", text('I tried "it".'))
        self.log.say("assistant", call("ask", question='Proceed with "A"?'))
        self.log.result(
            "ask",
            details={
                "answers": [{"question": 'Proceed with "A"?', "answer": 'Use "B"'}]
            },
        )
        self.log.custom(
            "advisor",
            "",
            details={"notes": [{"severity": "concern", "note": 'Check "B".'}]},
        )
        self.log.custom(
            "ttsr-injection",
            "",
            details={
                "rules": ["split"],
                "matched": {"split": 'read "cache"'},
                "deliveryId": 1,
            },
        )
        self.log.say("assistant", call("bash", command='check "logs"'))
        self.log.result(
            "bash",
            'Tool "bash" is blocked by tool policy.\nReason: Use "edit"',
            isError=True,
        )
        child = Log(
            self.log.path.with_suffix("") / "Scout.jsonl",
            self.project,
            "child",
            forkTrigger="task",
        )
        child.add("session_init", task='Review "child"')
        self.scan(child)
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        for expected in (
            r'USER "Review \"this\"" L2',
            r'REPLY "I tried \"it\"." L3',
            r'ASK "Proceed with \"A\"?" → "Use \"B\"" L5',
            r'ADVISOR concern: "Check \"B\"." L6',
            r'RULE split · prose-notice · "read \"cache\"" L7',
            'CALL bash check "logs" blocked L8',
            r'GUARD "blocked by tool policy. Reason: Use \"edit\"" L9',
            r'ASSIGN "Review \"child\"" L2',
        ):
            self.assertIn(f"\n{expected}\n", packet)

    def test_pipeline_stage_failure_is_visible_without_failing_the_bash_call(self):
        prefix = "printf é\n"
        script = "python3 -m unittest test_state 2>&1 | tail -3"
        for leading in ("", prefix):
            with self.subTest(leading=leading):
                self.log.say("assistant", call("bash", command=leading + script))
                self.log.result(
                    "bash",
                    "FAILED (errors=1)",
                    isError=False,
                    details={
                        "exitCode": None,
                        "trace": {
                            "v": 1,
                            "status": 0,
                            "script": leading + script,
                            "units": [
                                {
                                    "at": len(leading.encode()),
                                    "line": 2 if leading else 1,
                                    "bytes": 45,
                                    "nodes": [
                                        {
                                            "k": "and_or",
                                            "lo": 0,
                                            "hi": 45,
                                            "state": "ok",
                                        },
                                        {
                                            "k": "pipeline",
                                            "lo": 0,
                                            "hi": 45,
                                            "p": 0,
                                            "state": "ok",
                                        },
                                        {
                                            "k": "simple",
                                            "lo": 0,
                                            "hi": 35,
                                            "p": 1,
                                            "state": "fail",
                                            "st": 1,
                                        },
                                        {
                                            "k": "simple",
                                            "lo": 38,
                                            "hi": 45,
                                            "p": 1,
                                            "state": "ok",
                                            "st": 0,
                                        },
                                    ],
                                }
                            ],
                        },
                    },
                )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        for line in (2, 4):
            self.assertIn(
                f"STAGE bash python3 -m unittest test_state 2>&1 (st 1) L{line}\n",
                packet,
            )
        self.assertNotIn("CALLS bash", packet)

    def bash_trace(self, script, nodes, *, status=0):
        source = script.encode()
        data = []
        for kind, fragment, parent, state, details in nodes:
            start = source.index(fragment.encode())
            data.append(
                {
                    "k": kind,
                    "lo": start,
                    "hi": start + len(fragment.encode()),
                    "state": state,
                    **({"p": parent} if parent is not None else {}),
                    **details,
                }
            )
        self.log.say("assistant", call("bash", command=script))
        self.log.result(
            "bash",
            isError=False,
            details={
                "exitCode": status or None,
                "trace": {
                    "v": 1,
                    "status": status,
                    "script": script,
                    "units": [
                        {"at": 0, "line": 1, "bytes": len(source), "nodes": data}
                    ],
                },
            },
        )

    def test_tool_results_belong_to_the_window_in_which_they_arrive(self):
        script = "ruff check | grep token"
        self.bash_trace(
            script,
            [
                ("and_or", script, None, "fail", {}),
                ("pipeline", script, 0, "fail", {}),
                ("simple", "ruff check", 1, "fail", {"st": 1}),
                ("simple", "grep token", 1, "fail", {"st": 2}),
            ],
            status=2,
        )
        self.log.rows[1]["timestamp"] = "2026-01-24T23:59:00Z"
        self.log.rows[1]["message"]["content"].append(call("read", path="ordinary.py"))
        self.log.rows[2]["timestamp"] = "2026-01-25T00:01:00Z"
        self.log.result("read")
        self.log.rows[3]["timestamp"] = "2026-01-25T00:02:00Z"

        before = [f for f in self.scan() if f["kind"] == "CALL"]
        self.assertEqual(
            [(f["tool"], f["outcome"], [r["line"] for r in f["refs"]]) for f in before],
            [("bash", "pending", [2]), ("read", "pending", [2])],
        )
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertNotIn("\nSTAGE ", packet)
        result = self.cli("show", self.bundle, f"{self.log.path}:L3", "--json")
        self.assertEqual(json.loads(result.stdout)["message"]["toolName"], "bash")

        self.bundle = self.bundle.with_name("next")
        after = [
            f
            for f in self.scan(args=("--since", "2026-01-25", "--until", "2026-01-26"))
            if f["kind"] == "CALL"
        ]
        self.assertEqual(
            [(f["tool"], f["outcome"], [r["line"] for r in f["refs"]]) for f in after],
            [("bash", "failed", [3, 2]), ("read", "ok", [4, 2])],
        )
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn(
            "STAGE bash ruff check (st 1) [call failed] (call L2) L3\n", packet
        )
        self.assertIn("CALL read ordinary.py (call L2) L4\n", packet)
        self.assertIn(
            script, self.cli("show", self.bundle, f"{self.log.path}:L2").stdout
        )

    def test_pipeline_predicate_status_one_is_not_an_error(self):
        predicates = (
            "grep token notes.txt",
            "egrep token notes.txt",
            "fgrep token notes.txt",
            "/usr/bin/rg token",
            "ag token",
            "diff old new",
            "cmp old new",
            "test -f missing",
            "[ -f missing ]",
            "[[ -f missing ]]",
            "git -C ./work diff --exit-code",
            "git diff --quiet",
        )
        for stage in predicates:
            script = f"{stage} | tail"
            self.bash_trace(
                script,
                [
                    ("and_or", script, None, "ok", {}),
                    ("pipeline", script, 0, "ok", {}),
                    (
                        "cond" if stage.startswith("[[") else "simple",
                        stage,
                        1,
                        "fail",
                        {"st": 1},
                    ),
                    ("simple", "tail", 1, "ok", {"st": 0}),
                ],
            )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("CALLS bash", packet)
        self.assertNotIn("\nSTAGE ", packet)

    def test_packet_lists_multiple_failed_stages_once_and_show_keeps_shell_command(
        self,
    ):
        script = "ruff check | grep token unreadable.txt | tail"
        self.bash_trace(
            script,
            [
                ("and_or", script, None, "ok", {}),
                ("pipeline", script, 0, "ok", {}),
                ("simple", "ruff check", 1, "fail", {"st": 1}),
                ("simple", "grep token unreadable.txt", 1, "fail", {"st": 2}),
                ("simple", "tail", 1, "ok", {"st": 0}),
            ],
        )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertEqual(
            [line for line in packet.splitlines() if line.startswith("STAGE ")],
            ["STAGE bash ruff check (st 1); grep token unreadable.txt (st 2) L2"],
        )
        shown = self.cli("show", self.bundle, f"{self.log.path}:L2", "--json").stdout
        command = json.loads(shown)["message"]["content"][0]["arguments"]["command"]
        self.assertEqual(command, script)

    def test_pipeline_reports_only_errors_not_handled_by_or(self):
        # An executed recovery branch handles the failure; a skipped one does not.
        self.bash_trace(
            "cmd || true",
            [
                ("and_or", "cmd || true", None, "ok", {}),
                ("pipeline", "cmd", 0, "fail", {}),
                ("simple", "cmd", 1, "fail", {"st": 2}),
                ("pipeline", "true", 0, "ok", {"taken": True}),
                ("simple", "true", 3, "ok", {"st": 0}),
            ],
        )
        script = "ruff check | tail || true"
        for handled in (True, False):
            state = "ok" if handled else "skipped"
            self.bash_trace(
                script,
                [
                    ("and_or", script, None, "ok", {}),
                    (
                        "pipeline",
                        "ruff check | tail",
                        0,
                        "fail" if handled else "ok",
                        {},
                    ),
                    ("simple", "ruff check", 1, "fail", {"st": 1}),
                    ("simple", "tail", 1, "ok", {"st": 0}),
                    ("pipeline", "true", 0, state, {"taken": handled}),
                    ("simple", "true", 4, state, {"st": 0} if handled else {}),
                ],
            )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertNotIn("\nSTAGE bash cmd", packet)
        self.assertEqual(packet.count("\nSTAGE bash ruff check"), 1)
        self.assertIn("STAGE bash ruff check (st 1) L6\n", packet)

    def test_pipeline_condition_errors_are_not_reported_but_body_errors_are(self):
        for start, delimiter, end in (("if", "then", "fi"), ("while", "do", "done")):
            condition = "grep token unreadable.txt | head"
            body = "ruff check | tail"
            script = f"{start} {condition}; {delimiter} {body}; {end}"
            self.bash_trace(
                script,
                [
                    ("and_or", script, None, "ok", {}),
                    ("pipeline", script, 0, "ok", {}),
                    (start, script, 1, "ok", {"st": 0}),
                    ("and_or", condition, 2, "ok", {}),
                    ("pipeline", condition, 3, "ok", {}),
                    ("simple", "grep token unreadable.txt", 4, "fail", {"st": 2}),
                    ("simple", "head", 4, "ok", {"st": 0}),
                    ("and_or", body, 2, "ok", {}),
                    ("pipeline", body, 7, "ok", {}),
                    ("simple", "ruff check", 8, "fail", {"st": 1}),
                    ("simple", "tail", 8, "ok", {"st": 0}),
                ],
            )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertNotIn("grep token unreadable.txt (st 2)", packet)
        self.assertEqual(packet.count("\nSTAGE bash ruff check"), 2)

    def test_pipeline_failure_already_reported_as_bash_exit_is_not_repeated(self):
        script = "ruff check | tail"
        self.bash_trace(
            script,
            [
                ("and_or", script, None, "fail", {}),
                ("pipeline", script, 0, "fail", {}),
                ("simple", "ruff check", 1, "fail", {"st": 1}),
                ("simple", "tail", 1, "ok", {"st": 0}),
            ],
            status=1,
        )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("CALL bash ruff check | tail failed L2", packet)
        self.assertNotIn("\nSTAGE ", packet)

    def test_a_later_command_with_the_same_status_does_not_hide_a_stage(self):
        pipeline = "ruff check | tail"
        script = f"{pipeline}; exit 1"
        self.bash_trace(
            script,
            [
                ("and_or", pipeline, None, "fail", {}),
                ("pipeline", pipeline, 0, "fail", {}),
                ("simple", "ruff check", 1, "fail", {"st": 1}),
                ("simple", "tail", 1, "ok", {"st": 0}),
                ("and_or", "exit 1", None, "fail", {}),
                ("pipeline", "exit 1", 4, "fail", {}),
                ("simple", "exit 1", 5, "fail", {"st": 1}),
            ],
            status=1,
        )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("STAGE bash ruff check (st 1) [call failed] L2\n", packet)

    def test_assignment_omits_multiline_dispatch_wrapper(self):
        child = Log(
            self.log.path.with_suffix("") / "Scout.jsonl",
            self.project,
            "child",
            forkTrigger="task",
        )
        child.add(
            "session_init", task="Complete assignment thoroughly:\n\nVerify the output"
        )
        self.scan(child)
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn('ASSIGN "Verify the output" L2\n', packet)

    def test_packet_omits_advisor_and_single_guard_defaults_not_exceptions(self):
        self.log.custom(
            "advisor",
            '<advisory advisor="Reviewer" severity="concern">Check that.</advisory>',
        )
        self.log.say("assistant", call("bash", command="replace"))
        self.log.result(
            "bash",
            'Tool "bash" is blocked by tool policy.\nReason: Use edit instead',
            isError=True,
        )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn('ADVISOR concern: "Check that." L2\n', packet)
        self.assertIn(
            'GUARD "blocked by tool policy. Reason: Use edit instead" L4\n', packet
        )

    def test_upstream_sigpipe_requires_successful_early_consumer(self):
        for consumer, consumer_state, status in (
            ("head -3", "ok", 0),
            ("grep -qm1 needle", "ok", 0),
            ("tail -3", "ok", 0),
            ("head -Z", "fail", 1),
        ):
            script = f"producer | {consumer}"
            self.bash_trace(
                script,
                [
                    ("and_or", script, None, "ok", {}),
                    ("pipeline", script, 0, "ok", {}),
                    ("simple", "producer", 1, "fail", {"st": 141}),
                    ("simple", consumer, 1, consumer_state, {"st": status}),
                ],
            )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertNotIn("(st 141) L2\n", packet)
        self.assertNotIn("(st 141) L4\n", packet)
        self.assertIn("STAGE bash producer (st 141) L6\n", packet)
        self.assertIn("STAGE bash producer (st 141); head -Z (st 1) L8\n", packet)

    def test_stop_error_keeps_provider_reason_and_citation(self):
        self.log.say(
            "assistant",
            stopReason="error",
            errorMessage="Codex error event: The usage limit has been reached (code=usage_limit_reached)",
        )
        self.log.say("assistant", stopReason="error", errorMessage="Provider timed out")
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("STOP error usage_limit_reached L2\n", packet)
        self.assertIn('STOP error "Provider timed out" L3\n', packet)

    def test_packet_aliases_pay_for_their_legend_and_do_not_rewrite_prose(self):
        path_roots = (
            "skills/testing-guidance/scripts/",
            f"{self.project / 'fixture'}/skills/testing-guidance/scripts/",
            f"{self.project / 'worktree'}/skills/testing-guidance/scripts/",
        )
        for prefix in path_roots:
            marker = self.project / f"{prefix}SKILL.md"
            marker.parent.mkdir(parents=True)
            marker.write_text("Test skill")
            self.log.say("user", text(f"Keep {prefix}quoted.py in this request"))
            self.log.say("assistant", text(f"I saw {prefix}quoted.py"))
            self.log.say("assistant", call("write", path=f"{prefix}edit-one.py"))
            self.log.result("write")
            self.log.say("assistant", call("write", path=f"{prefix}edit-two.py"))
            self.log.result("write")
            self.log.say("assistant", call("read", path=f"{prefix}SKILL.md"))
            self.log.result("read")
            self.log.say("assistant", call("write", path=f"{prefix}blocked.py"))
            self.log.result("write", "Permission denied", isError=True)
            script = f"ruff check '{prefix}edited.py' | tail"
            self.bash_trace(
                script,
                [
                    ("and_or", script, None, "ok", {}),
                    ("pipeline", script, 0, "ok", {}),
                    ("simple", script.partition(" | ")[0], 1, "fail", {"st": 1}),
                    ("simple", "tail", 1, "ok", {"st": 0}),
                ],
            )
        self.log.say("assistant", call("write", path="d/a.py"))
        self.log.result("write")
        self.log.say("assistant", call("write", path="d/b.py"))
        self.log.result("write")
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        legends = {
            prefix: alias
            for line in packet.splitlines()
            if line.startswith("$")
            for alias, prefix in [line.split(" = ")]
        }
        self.assertEqual(set(legends), {path_roots[0]})
        for prefix in path_roots:
            shown = f"{legends[prefix]}/" if prefix in legends else prefix
            self.assertIn(f"EDITS {shown}: edit-one.py, edit-two.py", packet)
            self.assertIn(f"READ {shown}SKILL.md", packet)
            self.assertIn(f"CALL write {shown}blocked.py failed", packet)
            self.assertIn(f"Keep {prefix}quoted.py in this request", packet)
            self.assertIn(f"I saw {prefix}quoted.py", packet)
            self.assertIn(f"STAGE bash ruff check '{prefix}edited.py' (st 1)", packet)
        self.assertIn("EDITS d/: a.py, b.py", packet)

    def test_show_uses_retained_shaken_display_text_and_marks_missing_bodies(self):
        placeholder = "[shaken ~2102 tokens — recover: local://301.log (region 2)]"
        self.log.say("assistant", call("read", path="a.md"))
        self.log.result(
            "read",
            placeholder,
            details={"displayContent": {"text": "retained wording"}},
        )
        self.log.say("assistant", call("grep", pattern="token"))
        self.log.result("grep", placeholder, details='{"scopePath":"b.md"}')
        self.scan()
        self.assertIn(
            "retained wording",
            self.cli("show", self.bundle, f"{self.log.path}:L3").stdout,
        )
        self.assertIn(
            "body unavailable",
            self.cli("show", self.bundle, f"{self.log.path}:L5").stdout,
        )

    def test_rule_notice_uses_retained_shaken_match_text(self):
        self.log.custom(
            "ttsr-injection",
            "[shaken ~100 tokens — recover: local://301.log (region 68)]",
            details={
                "displayContent": {
                    "text": notice("before", 'tool ran.\nMatched: "retained match"')
                }
            },
        )
        (rule,) = [f for f in self.scan() if f["kind"] == "RULE"]
        self.assertEqual(rule["matched"], {"before": "retained match"})

    def test_packet_marks_display_only_advisor_and_names_new_model(self):
        self.log.say("assistant", text("review"))
        self.log.custom(
            "advisor",
            '<advisory advisor="Reviewer" severity="concern">Check that.</advisory>',
            excludeFromContext=True,
        )
        self.log.add("model_change", modelId="example-model")
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn('ADVISOR concern (display only): "Check that."', packet)
        self.assertIn("BOUNDARY model-change example-model", packet)

    def test_ast_edit_preview_does_not_count_but_resolved_application_does(self):
        self.log.say("assistant", call("bash", command="ast_edit preview"))
        self.log.result(
            "bash",
            "PREVIEW — no files changed",
            details={
                "toolCommands": [
                    {
                        "tool": "ast_edit",
                        "exitCode": 0,
                        "inner": {"applied": False, "files": ["pkg/a.py"]},
                    }
                ]
            },
        )
        self.log.say("assistant", call("bash", command="resolve preview"))
        self.log.result(
            "bash",
            "Applied",
            details={
                "toolCommands": [
                    {
                        "tool": "resolve",
                        "exitCode": 0,
                        "inner": {
                            "action": "apply",
                            "sourceToolName": "ast_edit",
                            "sourceResultDetails": {
                                "applied": True,
                                "files": ["pkg/a.py"],
                            },
                        },
                    }
                ]
            },
        )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        (edit,) = [line for line in packet.splitlines() if line.startswith("EDITS ")]
        self.assertIn("pkg/a.py", edit)
        self.assertTrue(edit.endswith("L5"), edit)

    def test_task_job_suffix_links_using_its_own_agent_handle(self):
        child = Log(
            self.log.path.with_suffix("") / "VerifyTranscript.jsonl",
            self.project,
            "child",
            forkTrigger="task",
        )
        child.add("session_init", task="Verify", agent="worker")
        self.log.say("assistant", call("wait"))
        self.log.result(
            "wait",
            "## Completed (1)\n\n### VerifyTranscript-2 [task] — completed\nLabel: VerifyTranscript\nAgent: agent://VerifyTranscript, history://VerifyTranscript",
            details={
                "jobs": [
                    {
                        "id": "VerifyTranscript-2",
                        "type": "task",
                        "status": "completed",
                        "label": "VerifyTranscript",
                    }
                ]
            },
        )
        (task,) = [f for f in self.scan(child) if f["kind"] == "TASK"]
        self.assertEqual(
            (task["child"], task.get("child_file")),
            ("VerifyTranscript-2", str(child.path)),
        )

    def test_show_bounds_session_init_with_full_record_on_request(self):
        child = Log(
            self.log.path.with_suffix("") / "Camel.jsonl",
            self.project,
            "child",
            forkTrigger="task",
        )
        child.add(
            "session_init",
            task="Verify",
            systemPrompt=["stored prompt " * 6000 + "prompt tail"],
        )
        self.scan(child)
        ref = f"{child.path}:L2"
        rendered = self.cli("show", self.bundle, ref).stdout
        self.assertIn("session_init", rendered)
        self.assertIn("stored prompt", rendered)
        self.assertLess(len(rendered), 3000)
        self.assertIn(
            "prompt tail", self.cli("show", self.bundle, ref, "--json").stdout
        )

    def test_packet_keeps_timing_citations_and_both_reply_ends_without_boilerplate(
        self,
    ):
        question = "Which location should I change?"
        self.log.say("user", text("review"))
        self.log.say(
            "assistant",
            text(
                "Opening "
                + "x" * 216
                + " run checks before editing "
                + "y" * 148
                + " "
                + question
            ),
        )
        child = Log(
            self.log.path.with_suffix("") / "Scout.jsonl",
            self.project,
            "child",
            forkTrigger="task",
        )
        child.add(
            "session_init", task="Complete assignment thoroughly:\n\nVerify the output"
        )
        self.scan(child)
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn(f"Transcript root: {self.log.path.parent}/\n", packet)
        self.assertIn(f"## main · {self.log.path.name}\n", packet)
        child_name = child.path.relative_to(self.log.path.parent)
        self.assertIn(f"## Scout · {child_name}\n", packet)
        for name, line in ((self.log.path.name, 3), (child_name, 2)):
            self.assertIn(
                f"{self.log.path.parent / name}:{line} ",
                self.cli(
                    "show", self.bundle, f"{self.log.path.parent / name}:L{line}"
                ).stdout,
            )
        self.assertIn("### Turn 2 · 00:00:01\n", packet)
        self.assertNotIn("remaining", packet.splitlines()[0])
        self.assertNotIn("Main context inferred", packet)
        self.assertNotIn("CALLS groups", packet)
        self.assertIn('ASSIGN "Verify the output"', packet)
        self.assertIn("run checks before editing", packet)
        self.assertIn(f' … {"y" * 68} {question}" L3', packet)

    def test_packet_keeps_autoload_route_but_omits_default_read_route(self):
        self.log.say("assistant", call("read", path="rule://guard"))
        self.log.result("read")
        self.log.say("fileMention", files=[{"path": "rule://loaded"}])
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("READ rule://guard L3", packet)
        self.assertIn("READ rule://loaded (autoload) L4", packet)

    def test_show_groups_filtered_facts_and_provides_json_and_small_neighbours(self):
        self.log.say("assistant", text("before" * 500))
        self.log.say("user", text("needle"))
        self.log.say("assistant", text("after" * 500))
        child = Log(
            self.log.path.with_suffix("") / "Scout.jsonl",
            self.project,
            "child",
            forkTrigger="task",
        )
        child.add("session_init", task="Check")
        child.say("assistant", text("needle in child"))
        self.scan(child)
        shown = self.cli(
            "show",
            self.bundle,
            "--session",
            "root",
            "--agent",
            "Scout",
            "--match",
            "needle",
        ).stdout
        self.assertIn(f"## Scout · {child.path}\n- REPLY needle in child L3", shown)
        self.assertNotIn(str(self.log.path) + "\n", shown)
        (raw,) = [
            json.loads(line)
            for line in self.cli(
                "show", self.bundle, "--match", "needle", "--kind", "USER", "--json"
            ).stdout.splitlines()
        ]
        self.assertEqual(raw["file"], str(self.log.path))
        self.assertEqual(raw["excerpt"], "needle")
        focus = self.cli(
            "show", self.bundle, f"{self.log.path}:L2", "--around", 2
        ).stdout
        before, target, user, after = focus.splitlines()
        self.assertIn("before" * 500, target)
        self.assertIn("needle", user)
        for neighbour in (before, user, after):
            self.assertLessEqual(len(neighbour), 300)

    def test_report_groups_all_refs_for_a_target_by_transcript(self):
        for _ in range(2):
            self.log.say("assistant", call("read", path="rule://guard"))
            self.log.result("read")
        self.scan()
        report = self.cli("report", self.bundle, "--refs").stdout
        self.assertEqual(report.count(str(self.log.path)), 1)
        self.assertIn(f"{self.log.path}: L2, L3, L4, L5", report)

    def test_manifest_stores_transcript_metadata_once_and_only_nonempty_gaps(self):
        self.log.say("user", text("quiet turn"))
        self.scan()
        manifest = json.loads((self.bundle / "manifest.json").read_text())
        (transcript,) = manifest["transcripts"]
        self.assertEqual(
            (transcript["session"], transcript["path"]), ("root", str(self.log.path))
        )
        self.assertNotIn("transcripts", manifest["sessions"]["root"])
        self.assertFalse(
            {
                "unparsed_lines",
                "live",
                "incomplete",
                "missing_parents",
                "unknown_types",
                "unknown_custom_types",
                "records",
                "transcript_id",
                "copied_from",
            }
            & transcript.keys()
        )

    def test_only_calls_used_by_replay_or_triggers_keep_their_ids(self):
        self.log.say("assistant", call("bash", command="inspect"))
        self.log.result("bash")
        self.log.say("assistant", call("read", path="a.py"))
        self.log.result("read", notice("after", "tool ran."))
        self.log.say("assistant", call("write", path="b.py", content="draft"))
        self.log.result("write")
        facts = self.scan()
        self.assertEqual(
            [(f["tool"], f.get("id")) for f in facts if f["kind"] == "CALL"],
            [("bash", None), ("read", "call-read"), ("write", "call-write")],
        )
        self.assertTrue(all("agent" not in f and "session" not in f for f in facts))
        (rule,) = [f for f in facts if f["kind"] == "RULE"]
        self.assertNotIn("paths", rule)

    def test_user_excludes_assignment_and_harness_from_genuine_prompts(self):
        self.log.say("user", text("fabricated"), attribution="system")
        self.log.say("user", text("first"))
        self.log.say("user", text("keep going"), steering=True)
        child = Log(
            self.log.path.with_suffix("") / "Scout.jsonl",
            self.project,
            "child",
            forkTrigger="task",
        )
        child.add(
            "session_init",
            task="Read skill://reader and rule://guard",
            agent="scout",
            parentToolCallId="call-task",
            tools=["read"],
            systemPrompt=["<skills>\n- reader: read\n</skills>"],
        )
        child.say(
            "user", text("Read skill://reader and rule://guard"), attribution="agent"
        )
        facts = self.scan(child)
        self.assertEqual(
            [
                (f["author"], f["steer"], f["excerpt"])
                for f in facts
                if f["kind"] == "USER"
            ],
            [
                ("harness", False, "fabricated"),
                ("user", False, "first"),
                ("user", True, "keep going"),
            ],
        )
        (assignment,) = [f for f in facts if f["kind"] == "ASSIGN"]
        self.assertEqual(assignment["excerpt"], "Read skill://reader and rule://guard")
        self.assertFalse({"definition", "guidance"} & assignment.keys())
        self.assertEqual(
            json.loads(
                self.cli("prompts", "--project", self.project, "--first", 1).stdout
            ),
            ["first"],
        )

    def test_context_labels_main_inference_and_child_observed_base(self):
        self.log.add("custom", customType="system-prompt-digest", data="123456789")
        self.log.say("assistant", call("task", agent="scout"), stopReason="toolUse")
        child = Log(
            self.log.path.with_suffix("") / "Scout.jsonl",
            self.project,
            "child",
            forkTrigger="task",
        )
        child.add(
            "session_init",
            task="Inspect",
            agent="scout",
            parentToolCallId="call-task",
            tools=["read"],
            systemPrompt=[
                (
                    '<repo-rules><file path="example.md">body</file></repo-rules>\n'
                    "<skills>\n- reader: read\n</skills>\n<domain-rules>\n- guard (): guard\n</domain-rules>"
                )
            ],
        )
        facts = self.scan(child)
        context = {f["file"]: f for f in facts if f["kind"] == "CONTEXT"}
        self.assertNotIn(str(self.log.path), context)
        manifest = json.loads((self.bundle / "manifest.json").read_text())
        self.assertNotIn("digest", manifest["sessions"]["root"]["main_context"])
        self.assertIn(
            "123456789", self.cli("show", self.bundle, f"{self.log.path}:L2").stdout
        )
        self.assertEqual(context[str(child.path)]["basis"], "observed")
        self.assertEqual(context[str(child.path)]["skills"], ["reader"])
        self.assertEqual(context[str(child.path)]["rules"], ["guard"])
        self.assertEqual(context[str(child.path)]["files"], ["example.md"])
        (assignment,) = [f for f in facts if f["kind"] == "ASSIGN"]
        self.assertEqual(assignment["parent_call"]["line"], 3)
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("(parent main L3)", packet)
        self.assertNotIn(
            str(self.log.path),
            next(line for line in packet.splitlines() if line.startswith("ASSIGN")),
        )
        self.assertIn(
            '"name":"task"', self.cli("show", self.bundle, f"{self.log.path}:L3").stdout
        )

    def test_packet_lists_shared_skills_and_rule_names_only_once(self):
        (self.project / "RULES.md").write_text("Shared generic rule")
        children = []
        for name, skill in (
            ("Alpha", "shared"),
            ("Beta", "shared"),
            ("Gamma", "special"),
        ):
            log = Log(
                self.log.path.with_suffix("") / f"{name}.jsonl",
                self.project,
                name,
                forkTrigger="task",
            )
            log.add(
                "session_init",
                task=f"Inspect as {name}",
                agent=name.lower(),
                systemPrompt=[
                    (
                        f"<skills>\n- {skill}: skill\n</skills>\n<domain-rules>\n- guard (): guard\n</domain-rules>"
                        '<repo-rules><file path="shared.md">Body</file></repo-rules>'
                        "<generic-rules>Shared generic rule</generic-rules>"
                    )
                ],
            )
            children.append(log)
        self.scan(*children)
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertEqual(packet.count("rules: guard"), 1)
        self.assertIn("skills: shared", packet)
        self.assertIn("skills +special -shared", packet)
        self.assertEqual(packet.count("files: shared.md"), 1)
        self.assertEqual(packet.count(str(self.project / "RULES.md")), 1)

    def test_packet_keeps_all_root_level_edits_in_one_group(self):
        for path in ("a.py", "b.py", "a.py"):
            self.log.say("assistant", call("write", path=path, content="updated"))
            self.log.result("write")
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("\nEDITS a.py\u00d72, b.py L2\u2013L6\n", packet)

    def test_read_extent_and_guidance_classification(self):
        directory = self.project / "skills/reader"
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text("Reader skill")
        for path, error in (
            ("skill://reader", False),
            ("skill://reader/docs.md:2-5", False),
            ("skills/reader/SKILL.md", False),
            ("skills/reader/scripts/audit.py", False),
            ("rule://guard", True),
            ("rule://", False),
            ("skills/reader/reference.md", False),
        ):
            self.log.say("assistant", call("read", path=path), stopReason="toolUse")
            self.log.result("read", isError=error)
        self.log.say(
            "assistant", call("read", path="rule://lost"), stopReason="toolUse"
        )
        facts = self.scan()
        self.assertEqual(
            [f["extent"] for f in facts if f["kind"] == "READ"],
            ["body", "range", "body", "failed", "listing", "reference", "no-result"],
        )
        (script,) = [
            f for f in facts if f["kind"] == "CALL" and "audit.py" in f["target"]
        ]
        self.assertNotIn("guidance", script)

    def test_report_joins_file_and_uri_reads_of_skill_references(self):
        skill = self.project / "skills" / "reader"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("Reader skill")
        (skill / "reference.md").write_text("Decision guide")
        for path in ("skill://reader/reference.md", "skills/reader/reference.md"):
            self.log.say("assistant", call("read", path=path))
            self.log.result("read")
        self.scan()
        report = self.cli("report", self.bundle).stdout
        self.assertIn(
            "skill://reader/reference.md: deliveries -; reads reference=2", report
        )
        self.assertNotIn("skill://reader/reference.md: no observed activity", report)

    def test_delivery_modes_and_separate_stop_causes(self):
        self.log.say(
            "assistant",
            text("stopped"),
            stopReason="aborted",
            errorMessage="Interrupted by user",
        )
        self.log.say(
            "assistant", stopReason="aborted", errorMessage="Stopped by parent agent"
        )
        self.log.say(
            "assistant",
            call("edit", input="partial"),
            stopReason="aborted",
            errorMessage="TTSR matched rule: before",
        )
        self.log.custom(
            "ttsr-injection",
            notice("before", "interrupt"),
            details={"rules": ["before"]},
        )
        self.log.add("ttsr_injection", injectedRules=["before"])
        self.log.say(
            "assistant", call("write", path="a.py", content="x"), stopReason="toolUse"
        )
        self.log.add(
            "custom",
            customType="tool_execution_start",
            data={"toolCallId": "call-write", "toolName": "write"},
        )
        self.log.add("ttsr_injection", injectedRules=["after"])
        self.log.result("write")
        self.log.say(
            "developer", text(notice("after", "tool ran.")), attribution="agent"
        )
        self.log.say("assistant", text("prose"), stopReason="stop")
        self.log.custom(
            "ttsr-injection",
            notice("prose", "output was not interrupted"),
            details={"rules": ["prose"], "deliveryId": 7},
        )
        self.log.add("ttsr_injection", injectedRules=["prose"])
        self.log.custom(
            "ttsr-injection",
            notice("judge", "Rule judge flagged your reply"),
            details={"rules": ["judge"]},
        )
        self.log.add("ttsr_injection", injectedRules=["judge"])
        facts = self.scan()
        rules = [f for f in facts if f["kind"] == "RULE"]
        self.assertEqual(
            [(f["rules"], f["mode"], f["linkage"]) for f in rules],
            [
                (["before"], "interrupt", "batch"),
                (["after"], "tool-reminder", "exact"),
                (["prose"], "prose-notice", "unknown"),
                (["judge"], "judged", "unknown"),
            ],
        )
        self.assertEqual(
            [f["by"] for f in facts if f["kind"] == "STOP"],
            ["user", "parent", "rule:before"],
        )
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("RULE before · interrupt · batch msg L4 L5", packet)
        self.assertIn("RULE after · tool-reminder · exact L7 L11", packet)

    def test_ask_timeout_and_approval_without_ui(self):
        self.log.say(
            "assistant",
            call("ask", html='<input name="answer" value="no">'),
            stopReason="toolUse",
        )
        self.log.result(
            "ask",
            details={
                "timedOut": True,
                "answers": [{"name": "answer", "question": "Proceed?", "answer": "no"}],
            },
        )
        self.log.add(
            "custom",
            customType="tool_approval_requested",
            data={"toolCallId": "next", "toolName": "bash"},
        )
        self.log.add(
            "custom",
            customType="tool_approval_resolved",
            data={
                "toolCallId": "next",
                "toolName": "bash",
                "approved": False,
                "reason": "no interactive UI available",
            },
        )
        facts = self.scan()
        (ask,) = [f for f in facts if f["kind"] == "ASK"]
        self.assertTrue(ask["timed_out"])
        self.assertEqual(ask["answers"], [{"question": "Proceed?", "answer": "no"}])
        (deny,) = [f for f in facts if f["kind"] == "DENY"]
        self.assertEqual(deny["reason"], "no-ui")
        self.assertEqual(len(deny["refs"]), 2)

    def test_guards_fold_without_folding_admissions_or_successful_edits(self):
        self.log.say("user", text("edit that"))
        for _ in range(2):
            self.log.say(
                "assistant", call("bash", command="replace"), stopReason="toolUse"
            )
            self.log.result(
                "bash",
                'Tool "bash" is blocked by tool policy.\nReason: Use edit instead',
                isError=True,
            )
        self.log.say(
            "assistant",
            call(
                "edit",
                input="*** Begin Patch\n[a.py#ABCD]\nPUT 1.=1:\n+x\n*** End Patch",
            ),
            stopReason="toolUse",
        )
        self.log.result("edit")
        self.log.say(
            "assistant",
            text("The edit landed on the wrong lines. What should I change?"),
            stopReason="stop",
        )
        facts = self.scan()
        (guard,) = [f for f in facts if f["kind"] == "GUARD"]
        self.assertEqual(guard["count"], 2)
        (reply,) = [f for f in facts if f["kind"] == "REPLY"]
        self.assertIn("What should I change?", reply["excerpt"])
        self.assertNotIn("question", reply)
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertLess(
            packet.index("EDITS a.py"),
            packet.index("The edit landed on the wrong lines"),
        )

    def test_packet_folds_calls_only_between_other_evidence(self):
        self.log.say("user", text("review"))
        for tool in ("bash", "read", "bash"):
            self.log.say("assistant", call(tool, path="a.py", command="inspect"))
            self.log.result(tool)
        self.log.say("assistant", text("Try the next file."))
        for path in (
            "dir/a.py",
            "dir/a.py",
            "dir/b.py",
            "nested/deep/c.py",
            "nested/deep/d.py",
        ):
            self.log.say("assistant", call("write", path=path, content="draft"))
            self.log.result("write")
        for _ in range(2):
            self.log.say("assistant", call("edit", path="a.py", new_string="next"))
            self.log.result("edit", "Hashline anchors did not match", isError=True)
        self.log.say("assistant", call("read", path="rule://escape"))
        self.log.result("read")
        self.log.say("assistant", call("read", path="rule://missing"))
        self.log.result("read", "Rule not found", isError=True)
        facts = self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("CALLS bash\u00d72 read L3\u2013L7", packet)
        self.assertLess(
            packet.index("CALLS bash"), packet.index('REPLY "Try the next file."')
        )
        self.assertLess(
            packet.index('REPLY "Try the next file."'), packet.index("EDITS dir/")
        )
        self.assertIn(
            "EDITS dir/: a.py\u00d72, b.py; nested/deep/: c.py, d.py L10\u2013L18",
            packet,
        )
        self.assertEqual(packet.count("\nCALL edit a.py failed"), 2)
        self.assertNotIn("\nCALL read rule://escape ok", packet)
        self.assertIn("READ rule://escape L", packet)
        self.assertIn("CALL read rule://missing failed", packet)
        (read,) = [
            f for f in facts if f["kind"] == "READ" and f["target"] == "rule://escape"
        ]
        self.assertEqual(read["refs"][1]["line"], 24)
        self.assertFalse(
            any(f["kind"] == "CALL" and f["target"] == "rule://escape" for f in facts)
        )

    def test_internal_url_writes_fold_as_routine_and_never_replay(self):
        self.log.say(
            "assistant", call("write", path="out://notes/a.py", content="draft")
        )
        self.log.result("write")
        self.log.say(
            "assistant",
            call("edit", input="[agent://Scout/result.py#ABCD]\nPUT 1.=1:\n+updated"),
        )
        self.log.result("edit")
        self.log.say("assistant", call("write", path="actual.py", content="source"))
        self.log.result("write")
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("CALLS write edit", packet)
        self.assertIn("EDITS actual.py", packet)
        out = self.bundle / "cases.json"
        result = self.cli("cases", self.bundle, "--path", "**", "--out", out)
        self.assertIn("0 unsupported", result.stderr)
        self.assertEqual(
            [case["path"] for case in json.loads(out.read_text())["rule_cases"]],
            ["actual.py"],
        )

    def test_read_covering_part_of_a_multi_target_call_preserves_the_call(self):
        self.log.say("assistant", call("read", path="rule://guard;sample.py"))
        self.log.result(
            "read",
            details={"notes": [], "displayReadTargets": ["rule://guard", "sample.py"]},
        )
        self.scan()
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("CALL read rule://guard, sample.py [guidance] L", packet)
        self.assertIn("READ rule://guard L", packet)

    def test_advisor_task_and_boundary_do_not_copy_bodies(self):
        self.log.custom(
            "advisor",
            '<advisory advisor="Reviewer" severity="concern">Check that.</advisory>',
        )
        self.log.say("assistant", call("wait"), stopReason="toolUse")
        self.log.result(
            "wait",
            '<task-result id="Scout" agent="scout" status="completed">Secret duplicate</task-result>',
        )
        self.log.add(
            "compaction",
            summary="Do not copy this summary",
            firstKeptEntryId="00000001",
        )
        facts = self.scan()
        self.assertTrue(
            any(f["kind"] == "ADVISOR" and f["severity"] == "concern" for f in facts)
        )
        self.assertTrue(
            any(
                f["kind"] == "TASK"
                and f["child"] == "Scout"
                and f["status"] == "completed"
                for f in facts
            )
        )
        self.assertTrue(
            any(
                f["kind"] == "BOUNDARY" and f["boundary"] == "compaction" for f in facts
            )
        )
        self.assertNotIn("Secret duplicate", json.dumps(facts))
        self.assertNotIn("Do not copy this summary", json.dumps(facts))

    def test_task_only_keeps_the_latest_final_status_and_its_refs(self):
        child = Log(
            self.log.path.with_suffix("") / "Scout.jsonl",
            self.project,
            "child",
            forkTrigger="task",
        )
        child.add("session_init", task="Inspect", agent="scout")
        for status in ("running", "failed", "completed", "completed"):
            self.log.say("assistant", call("wait"))
            self.log.result(
                "wait",
                f'<task-result id="Scout" agent="scout" status="{status}"></task-result>',
            )
        facts = self.scan(child)
        self.assertEqual(
            [(f["status"], f.get("child_file")) for f in facts if f["kind"] == "TASK"],
            [("completed", str(child.path))],
        )
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        (task,) = [line for line in packet.splitlines() if line.startswith("TASK ")]
        self.assertNotIn(str(child.path), task)
        self.assertIn("Scout L", task)
        self.assertIn(
            "completed", self.cli("show", self.bundle, f"{self.log.path}:L7").stdout
        )

    def test_sibling_branches_keep_separate_final_task_states(self):
        pivot = self.log.say("user", text("Review the task"))
        self.log.say("assistant", call("wait"))
        active = self.log.result(
            "wait", '<task-result id="Scout" status="completed"></task-result>'
        )
        sibling = self.log.say("assistant", call("wait"), parent=pivot)
        self.log.result(
            "wait", '<task-result id="Scout" status="failed"></task-result>'
        )
        self.log.add("branch_summary", activeLeafId=active, parent=active)
        tasks = [fact for fact in self.scan() if fact["kind"] == "TASK"]
        self.assertEqual(
            {
                fact["branch"]: (fact["status"], fact["refs"][0]["line"])
                for fact in tasks
            },
            {"active": ("completed", 4), sibling: ("failed", 6)},
        )

    def test_evidence_stores_one_transcript_path_for_each_fact(self):
        self.log.say("assistant", call("read", path="rule://guard"))
        self.log.result("read")
        facts = self.scan()
        (read,) = [f for f in facts if f["kind"] == "READ"]
        self.assertEqual(read.get("file"), str(self.log.path))
        self.assertEqual([set(ref) for ref in read["refs"]], [{"line", "fp"}] * 2)
        self.assertIn(
            "toolResult", self.cli("show", self.bundle, f"{self.log.path}:L3").stdout
        )

    def test_fork_prefix_counts_once_and_sibling_result_is_not_linked(self):
        prefix = self.log.say("user", text("please edit"))
        self.log.add("ttsr_injection", injectedRules=["once"])
        fork = Log(
            self.log.path.with_name("2026-01-25_fork.jsonl"),
            self.project,
            "fork",
            parentSession=str(self.log.path),
            forkTrigger="fork",
        )
        fork.rows.extend(self.log.rows[1:])
        fork.rows[0]["timestamp"] = "2026-01-24T00:01:00Z"
        self.log.say(
            "assistant", call("write", path="a.py", content="x"), stopReason="toolUse"
        )
        self.log.say(
            "toolResult",
            text(notice("sibling", "tool ran.")),
            toolCallId="call-write",
            toolName="write",
            parent=prefix,
        )
        facts = self.scan(fork)
        self.assertEqual(
            len([f for f in facts if f["kind"] == "RULE" and f["rules"] == ["once"]]), 1
        )
        (attempted,) = [
            f for f in facts if f["kind"] == "CALL" and f["tool"] == "write"
        ]
        self.assertEqual(attempted["outcome"], "no-result")
        (sibling,) = [
            f for f in facts if f["kind"] == "RULE" and f["rules"] == ["sibling"]
        ]
        self.assertEqual(sibling["linkage"], "unknown")

    def test_nested_abandoned_branch_keeps_its_own_result(self):
        pivot = self.log.say("user", text("review"))
        write = self.log.say("assistant", call("write", path="a.py", content="draft"))
        self.log.result("write")
        self.log.say(
            "toolResult",
            text(notice("approval", "tool ran.")),
            toolCallId="call-write",
            toolName="write",
            parent=write,
        )
        self.log.say("assistant", text("Done reviewing."), parent=pivot)
        facts = self.scan()
        (attempt,) = [f for f in facts if f["kind"] == "CALL"]
        (rule,) = [f for f in facts if f["kind"] == "RULE"]
        self.assertNotEqual(attempt["branch"], rule["branch"])
        self.assertEqual(len(attempt["other_outcomes"]), 1)
        self.assertEqual(rule["linkage"], "exact")
        cases = self.bundle / "cases.json"
        self.cli(
            "cases",
            self.bundle,
            "--path",
            "*.py",
            "--delivered",
            "approval",
            "--out",
            cases,
        )
        (replay,) = json.loads(cases.read_text())["rule_cases"]
        self.assertEqual(
            (replay["branch"], replay["delivery"]), (rule["branch"], "exact")
        )

    def test_show_uses_only_the_selected_forks_call_outcomes(self):
        pivot = self.log.say("user", text("review"))
        edit = self.log.say("assistant", call("edit", path="a.py", new_string="next"))
        fork = Log(
            self.log.path.with_name("2026-01-25_fork.jsonl"),
            self.project,
            "fork",
            parentSession=str(self.log.path),
            forkTrigger="fork",
        )
        fork.rows.extend(self.log.rows[1:])
        self.log.result("edit", "Hashline anchors did not match", isError=True)
        self.log.say(
            "toolResult",
            text("other branch"),
            toolCallId="call-edit",
            toolName="edit",
            isError=True,
            parent=edit,
        )
        self.log.say("assistant", text("Skip"), parent=pivot)
        fork.result("edit")
        self.scan(fork)
        shown = self.cli(
            "show", self.bundle, "--session", "fork", "--kind", "CALL"
        ).stdout
        self.assertIn(f"## main · {fork.path}", shown)
        self.assertIn("- CALL edit a.py ok L3\n", shown)

    def test_show_matches_the_selected_occurrence_not_its_fork_family(self):
        self.log.say("assistant", call("edit", path="a.py", new_string="next"))
        fork = Log(
            self.log.path.with_name("2026-01-25_fork.jsonl"),
            self.project,
            "fork",
            parentSession=str(self.log.path),
            forkTrigger="fork",
        )
        fork.rows.extend(self.log.rows[1:])
        self.log.result("edit", "This edit failed", isError=True)
        fork.result("edit")
        self.scan(fork)
        for session, hit, miss in (
            ("fork", "ok", '"failed'),
            ("root", "failed", '"outcome":"ok"'),
        ):
            with self.subTest(session=session):
                args = ("show", self.bundle, "--session", session, "--kind", "CALL")
                self.assertIn(
                    f"CALL edit a.py {hit}",
                    self.cli(*args, "--match", f'"outcome":"{hit}"').stdout,
                )
                self.assertEqual(self.cli(*args, "--match", miss).stdout, "")

    def test_cases_match_delivery_in_fork_without_crediting_original(self):
        self.log.say("user", text("review"))
        self.log.say("assistant", call("write", path="a.py", content="draft"))
        fork = Log(
            self.log.path.with_name("2026-01-25_fork.jsonl"),
            self.project,
            "fork",
            parentSession=str(self.log.path),
            forkTrigger="fork",
        )
        fork.rows.extend(self.log.rows[1:])
        self.log.result("write")
        fork.result("write", notice("approval", "tool ran."))
        self.scan(fork)
        cases = self.bundle / "cases.json"
        self.cli(
            "cases",
            self.bundle,
            "--path",
            "*.py",
            "--delivered",
            "approval",
            "--out",
            cases,
        )
        (replay,) = json.loads(cases.read_text())["rule_cases"]
        self.assertEqual(
            (replay["transcript"], replay["delivery"]), (str(fork.path), "exact")
        )
        cases = self.bundle / "original-cases.json"
        self.cli(
            "cases", self.bundle, "--path", "*.py", "--session", "root", "--out", cases
        )
        (replay,) = json.loads(cases.read_text())["rule_cases"]
        self.assertEqual(
            (replay["transcript"], replay["delivered"]), (str(self.log.path), [])
        )

    def test_imported_history_uses_record_timestamps_not_file_mtime(self):
        self.log.say("user", text("Imported prompt"))
        self.log.save()
        os.utime(self.log.path, (1, 1))
        self.cli(
            "scan",
            "--project",
            self.project,
            "--sessions",
            self.root,
            "--since",
            "2026-01-24",
            "--until",
            "2026-01-25",
            "--out",
            self.bundle,
        )
        self.assertIn(
            "Imported prompt", self.cli("show", self.bundle, "--kind", "USER").stdout
        )

    def test_show_can_open_an_uncited_line_in_a_manifest_transcript(self):
        self.log.say("assistant", call("read", path="notes.txt"))
        self.log.add(
            "custom",
            customType="tool_execution_start",
            data={"toolCallId": "call-read"},
        )
        self.log.result("read")
        self.log.say("assistant", call("bash", command="inspect"))
        self.log.result("bash")
        self.scan()
        row = self.cli("show", self.bundle, f"{self.log.path}:L3", "--json")
        self.assertEqual(json.loads(row.stdout)["customType"], "tool_execution_start")
        self.cli("show", self.bundle, f"{self.log.path}:L90", ok=False)

    def test_show_rejects_rewritten_source_even_with_same_id(self):
        self.log.say("user", text("original"))
        self.scan()
        ref = f"{self.log.path}:2"
        self.assertIn(
            "original", self.cli("show", self.bundle, ref, "--around", 1).stdout
        )
        self.log.rows[-1]["message"]["content"] = [text("replacement")]
        self.log.save()
        self.assertIn(
            "fingerprint", self.cli("show", self.bundle, ref, ok=False).stderr
        )
        self.log.rows[-1]["message"]["content"] = [text("original")]
        self.log.rows[-1]["id"] = "000000ff"
        self.log.save()
        self.assertIn(
            "fingerprint", self.cli("show", self.bundle, ref, ok=False).stderr
        )

    def test_record_requires_every_review_and_keeps_checkpoint_continuous(self):
        self.log.say("user", text("hello"))
        self.scan()
        self.findings.write_text('{"sessions": {}}')
        self.assertIn(
            "root",
            self.cli(
                "record", self.bundle, "--findings", self.findings, ok=False
            ).stderr,
        )
        self.findings.write_text(
            '{"sessions": {"root": {"reviewed": true, "incidents": []}}}'
        )
        self.cli("record", self.bundle, "--findings", self.findings)
        (stamp,) = Path(self.env["GUIDANCE_REVIEW_STATE"]).glob("*.json")
        self.assertEqual(
            json.loads(stamp.read_text())["until"], "2026-01-25T00:00:00.000000"
        )

    def test_scan_reports_no_previous_review_for_each_new_project(self):
        other = self.project.with_name("other")
        other.mkdir()
        self.scan(args=("--project", other))
        manifest = json.loads((self.bundle / "manifest.json").read_text())
        self.assertEqual(
            manifest.get("previous_review"), {str(self.project): None, str(other): None}
        )

    def test_recorded_versions_and_models_round_trip_as_previous_review(self):
        self.log.add("model_change", modelId="model-z")
        self.log.say("assistant", text("First model"))
        self.log.add("model_change", modelId="model-a")
        self.log.add("model_change", modelId="model-z")
        self.log.add("model_change", modelId="next-model")
        self.log.rows[-1]["timestamp"] = "2026-01-25T00:01:00Z"
        self.log.rows[-1]["runtime"] = {"version": "20.1.0"}
        self.scan()
        manifest = json.loads((self.bundle / "manifest.json").read_text())
        self.assertEqual(manifest.get("models"), ["model-a", "model-z"])
        self.findings.write_text(
            '{"sessions":{"root":{"reviewed":true,"incidents":[]}}}'
        )
        self.cli("record", self.bundle, "--findings", self.findings)
        expected = {
            "until": "2026-01-25T00:00:00.000000",
            "omp_versions": ["19.4.11"],
            "models": ["model-a", "model-z"],
        }
        (stamp,) = Path(self.env["GUIDANCE_REVIEW_STATE"]).glob("*.json")
        recorded = json.loads(stamp.read_text())
        self.assertEqual({key: recorded.get(key) for key in expected}, expected)
        following = self.bundle.with_name("following")
        self.cli("scan", "--project", self.project, "--out", following)
        next_manifest = json.loads((following / "manifest.json").read_text())
        self.assertEqual(
            next_manifest["previous_review"], {str(self.project): expected}
        )
        self.assertEqual(next_manifest["models"], ["next-model"])
        self.assertEqual(next_manifest["omp_versions"], ["20.1.0"])

    def test_scan_preserves_unknown_versions_and_models_from_old_checkpoint(self):
        self.scan()
        state = Path(self.env["GUIDANCE_REVIEW_STATE"])
        self.findings.write_text(
            '{"sessions":{"root":{"reviewed":true,"incidents":[]}}}'
        )
        self.cli("record", self.bundle, "--findings", self.findings)
        (stamp,) = state.glob("*.json")
        stamp.write_text('{"until":"2026-01-25T00:00:00.000000"}')
        following = self.bundle.with_name("following")
        self.cli("scan", "--project", self.project, "--out", following)
        manifest = json.loads((following / "manifest.json").read_text())
        self.assertEqual(manifest["since"], "2026-01-25T00:00:00.000000")
        self.assertEqual(
            manifest.get("previous_review"),
            {
                str(self.project): {
                    "until": "2026-01-25T00:00:00.000000",
                    "omp_versions": None,
                    "models": None,
                }
            },
        )

    def test_overlapping_records_do_not_move_checkpoint_backwards(self):
        self.scan()
        following = self.bundle.with_name("following")
        self.cli(
            "scan",
            "--project",
            self.project,
            "--since",
            "2026-01-24",
            "--until",
            "2026-01-26",
            "--out",
            following,
        )
        self.findings.write_text(
            '{"sessions":{"root":{"reviewed":true,"incidents":[]}}}'
        )
        older, newer = "2026-01-25T00:00:00.000000", "2026-01-26T00:00:00.000000"
        save, flock = sessions.save_checkpoint, fcntl.flock

        def record_in_order(first, second, first_end):
            paused = threading.Event()
            contender = threading.Event()

            def pause_save(path, obj):
                if obj["until"] == first_end:
                    paused.set()
                    self.assertTrue(
                        contender.wait(timeout=5), "second record did not arrive"
                    )
                save(path, obj)
                if obj["until"] != first_end:
                    contender.set()

            def observe_lock(handle, operation):
                # Resume the first writer once the second tries to enter its lock.
                if paused.is_set():
                    contender.set()
                flock(handle, operation)

            state = self.bundle.parent / f"state-{first.name}"
            with (
                patch.dict(
                    os.environ, self.env | {"GUIDANCE_REVIEW_STATE": str(state)}
                ),
                patch.object(sessions, "save_checkpoint", side_effect=pause_save),
                patch.object(fcntl, "flock", side_effect=observe_lock),
                redirect_stdout(io.StringIO()),
                ThreadPoolExecutor(max_workers=2) as pool,
            ):
                first_record = pool.submit(
                    sessions.record,
                    Namespace(directory=first, findings=self.findings),
                )
                self.assertTrue(paused.wait(timeout=5), "first record did not pause")
                second_record = pool.submit(
                    sessions.record,
                    Namespace(directory=second, findings=self.findings),
                )
                first_record.result(timeout=5)
                second_record.result(timeout=5)
            (stamp,) = state.glob("*.json")
            return json.loads(stamp.read_text())["until"]

        for first, second, first_end in (
            (self.bundle, following, older),
            (following, self.bundle, newer),
        ):
            with self.subTest(first_end=first_end):
                self.assertEqual(record_in_order(first, second, first_end), newer)

    def test_record_defers_the_running_session_without_losing_its_turns(self):
        self.log.say("user", text("Previous work"))
        self.log.save()
        audit = Log(
            self.log.path.with_name("2026-01-25_audit.jsonl"), self.project, "audit"
        )
        audit.rows[0]["timestamp"] = "2026-01-25T00:00:00Z"
        audit.say("user", text("Work still in progress"))
        audit.rows[-1]["timestamp"] = "2026-01-25T00:00:01Z"
        audit.save()
        self.env["PI_SESSION_FILE"] = str(audit.path)
        result = self.cli(
            "scan",
            "--project",
            self.project,
            "--since",
            "2026-01-24",
            "--out",
            self.bundle,
        )
        manifest = json.loads((self.bundle / "manifest.json").read_text())
        cap = "2026-01-25T00:00:00.000000"
        self.assertEqual(manifest["until"], cap)
        self.assertEqual(
            manifest["live_cutoff"], {"path": str(audit.path), "until": cap}
        )
        self.assertEqual(result.stdout.strip(), str(self.bundle))
        self.assertIn(f"capped at {cap} UTC", result.stderr)
        self.assertEqual(set(manifest["sessions"]), {"root"})
        self.assertEqual(manifest["blocking"], [])
        self.assertEqual(manifest["live_excluded"], [str(audit.path)])
        self.findings.write_text(
            '{"sessions":{"root":{"reviewed":true,"incidents":[]}}}'
        )
        self.cli("record", self.bundle, "--findings", self.findings)
        (stamp,) = Path(self.env["GUIDANCE_REVIEW_STATE"]).glob("*.json")
        self.assertEqual(json.loads(stamp.read_text())["until"], manifest["until"])

        self.env["PI_SESSION_FILE"] = ""
        following = self.bundle.with_name("following")
        self.cli("scan", "--project", self.project, "--out", following)
        next_manifest = json.loads((following / "manifest.json").read_text())
        self.assertEqual(next_manifest["since"], cap)
        self.assertEqual(set(next_manifest["sessions"]), {"audit"})
        self.assertIn(
            "Work still in progress",
            self.cli("show", following, "--kind", "USER").stdout,
        )

    def test_cases_projects_per_file_and_reports_unrecognized_forms(self):
        self.log.say(
            "assistant",
            call(
                "edit",
                input="*** Begin Patch\n[a.py#ABCD]\nPUT 1.=1:\n++value\n+\n[b.py#9876]\nPUT >3:\n+other\n*** End Patch",
            ),
            stopReason="toolUse",
        )
        self.log.result("edit")
        self.log.say(
            "assistant",
            call("write", path="c.py", content="last\n"),
            stopReason="toolUse",
        )
        self.log.result("write")
        self.log.say(
            "assistant",
            call("edit", input="magic edit d.py without section"),
            stopReason="toolUse",
        )
        self.log.result("edit")
        self.scan()
        out = self.bundle / "cases.json"
        emitted = self.cli("cases", self.bundle, "--path", "*.py", "--out", out)
        self.assertIn("1 unsupported", emitted.stderr)
        cases = json.loads(out.read_text())["rule_cases"]
        self.assertEqual(
            [(c["path"], c["snippet"]) for c in cases],
            [("a.py", "+value\n"), ("b.py", "other"), ("c.py", "last\n")],
        )
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)

    def test_cases_use_the_omp_matcher_output_for_a_single_file_add(self):
        payload = "*** Begin Patch\n*** Add File: a.py\n+made = 1\n*** End Patch"
        self.log.say("assistant", call("edit", input=payload))
        self.log.result("edit", notice("guard", 'tool ran.\nMatched: "made = 1"'))
        self.scan()
        out = self.bundle / "cases.json"
        result = self.cli(
            "cases", self.bundle, "--path", "*.py", "--delivered", "guard", "--out", out
        )
        self.assertIn("1 cases; 0 unsupported", result.stderr)
        (case,) = json.loads(out.read_text())["rule_cases"]
        self.assertEqual(
            case["snippet"], json.dumps({"input": payload}, separators=(",", ":"))
        )
        self.assertEqual(case["delivery"], "exact")
        self.assertIn("made = 1", case["snippet"])

    def test_cases_keep_native_paths_from_a_nested_cwd(self):
        cwd = self.project / "pkg"
        cwd.mkdir()
        self.log.rows[0]["cwd"] = str(cwd)
        self.log.say(
            "assistant",
            call("edit", input="[./src/a.py#ABCD]\nPUT 1.=1:\n+token"),
        )
        self.log.result("edit")
        self.scan()
        out = self.bundle / "cases.json"
        self.cli("cases", self.bundle, "--path", "pkg/**", "--out", out)
        (case,) = json.loads(out.read_text())["rule_cases"]
        self.assertEqual(case["path"], "pkg/src/a.py")
        self.assertEqual(
            case["paths"], ["./src/a.py", "src/a.py", str(cwd / "src/a.py")]
        )

    def test_cases_projects_structured_patch_and_replace_batches(self):
        self.log.say(
            "assistant",
            call(
                "edit",
                path="test.py",
                edits=[
                    {"diff": "--- a/test.py\n+++ b/test.py\n@@\n-old\n+one\n"},
                    {"op": "update", "diff": "@@\n+two\n"},
                ],
            ),
        )
        self.log.result("edit")
        self.log.say(
            "assistant",
            call(
                "edit",
                path="draft.py",
                edits=[
                    {"old_string": "old", "new_string": "new"},
                    {"old_string": "delete", "new_string": ""},
                ],
            ),
        )
        self.log.result("edit")
        self.scan()
        out = self.bundle / "cases.json"
        self.cli("cases", self.bundle, "--path", "*.py", "--out", out)
        self.assertEqual(
            [
                (c["path"], c["snippet"])
                for c in json.loads(out.read_text())["rule_cases"]
            ],
            [("test.py", "one\ntwo"), ("draft.py", "new\n")],
        )

    def test_scoped_interrupt_links_only_the_blocked_call(self):
        self.log.say(
            "assistant",
            call("edit", path="a.py", old_string="x", new_string="y"),
            call("write", path="b.py", content="z"),
            stopReason="toolUse",
        )
        self.log.result("edit", "TTSR matched rule: before", isError=True)
        self.log.result("write", "TTSR interrupt on another tool call", isError=True)
        self.log.say(
            "assistant", stopReason="aborted", errorMessage="TTSR matched rule: before"
        )
        self.log.custom(
            "ttsr-injection",
            notice("before", "interrupt"),
            details={"rules": ["before"]},
        )
        self.log.add("ttsr_injection", injectedRules=["before"])
        facts = self.scan()
        (rule,) = [f for f in facts if f["kind"] == "RULE"]
        self.assertEqual(
            (rule["linkage"], [t["id"] for t in rule["trigger"]]),
            ("exact", ["call-edit"]),
        )
        out = self.bundle / "cases.json"
        self.cli(
            "cases",
            self.bundle,
            "--path",
            "*.py",
            "--delivered",
            "before",
            "--out",
            out,
        )
        (case,) = json.loads(out.read_text())["rule_cases"]
        self.assertEqual((case["path"], case["delivery"]), ("a.py", "exact"))

    def test_prior_turn_context_is_visible_without_counting_a_prior_read(self):
        self.log.rows[0]["timestamp"] = "2026-01-23T23:59:55Z"
        prefix = self.log.say("user", text("The request started yesterday"))
        self.log.rows[-1]["timestamp"] = "2026-01-23T23:59:56Z"
        self.log.say("assistant", call("read", path="skill://abandoned"))
        self.log.rows[-1]["timestamp"] = "2026-01-23T23:59:57Z"
        self.log.result("read")
        self.log.rows[-1]["timestamp"] = "2026-01-23T23:59:58Z"
        self.log.say("assistant", call("read", path="skill://reader"), parent=prefix)
        self.log.rows[-1]["timestamp"] = "2026-01-23T23:59:57Z"
        self.log.result("read")
        self.log.rows[-1]["timestamp"] = "2026-01-23T23:59:58Z"
        self.log.add("ttsr_injection", injectedRules=["prior-rule"])
        self.log.rows[-1]["timestamp"] = "2026-01-23T23:59:59Z"
        self.log.say("assistant", text("Done."))
        facts = self.scan()
        self.assertEqual(
            [(f["target"], f.get("prior")) for f in facts if f["kind"] == "READ"],
            [("skill://reader", True)],
        )
        self.assertEqual(
            [(f["rules"], f.get("prior")) for f in facts if f["kind"] == "RULE"],
            [(["prior-rule"], True)],
        )
        packet = next((self.bundle / "packets").glob("*.md")).read_text()
        self.assertIn("The request started yesterday", packet)
        self.assertIn("### Prior guidance", packet)
        self.assertLess(
            packet.index("READ [before window] skill://reader"), packet.index("Done.")
        )
        report = self.cli("report", self.bundle).stdout
        self.assertNotIn("skill://reader: deliveries", report)
        self.assertNotIn("rule://prior-rule: deliveries", report)

    def test_reports_parse_gaps_and_refuses_to_record_them(self):
        self.log.say("user", text("Look at this"))
        self.log.add("future-format")
        self.log.add("custom", customType="future-custom")
        self.log.save()
        with self.log.path.open("a") as stream:
            stream.write("{cut")
        self.cli(
            "scan",
            "--project",
            self.project,
            "--since",
            "2026-01-24",
            "--until",
            "2026-01-25",
            "--out",
            self.bundle,
        )
        (transcript,) = json.loads((self.bundle / "manifest.json").read_text())[
            "transcripts"
        ]
        self.assertEqual(transcript["unparsed_lines"], [5])
        self.assertEqual(transcript["unknown_types"], {"future-format": 1})
        self.assertEqual(transcript["unknown_custom_types"], {"future-custom": 1})
        self.findings.write_text(
            '{"sessions":{"root":{"reviewed":true,"incidents":[]}}}'
        )
        self.assertIn(
            "blocking coverage gaps",
            self.cli(
                "record", self.bundle, "--findings", self.findings, ok=False
            ).stderr,
        )

    def test_duplicate_session_ids_block_and_preserve_both_transcripts(self):
        self.log.say("user", text("First conversation"))
        duplicate = Log(
            self.log.path.with_name("2026-01-24_other.jsonl"), self.project, "root"
        )
        duplicate.say("user", text("Second conversation"))
        facts = self.scan(duplicate)
        manifest = json.loads((self.bundle / "manifest.json").read_text())
        self.assertTrue(
            any(
                str(self.log.path) in gap and str(duplicate.path) in gap
                for gap in manifest["blocking"]
            ),
            manifest["blocking"],
        )
        self.assertEqual(
            {fact["file"] for fact in facts if fact["kind"] == "USER"},
            {str(self.log.path), str(duplicate.path)},
        )
        packet = "\n".join(
            (self.bundle / path).read_text()
            for path in manifest["sessions"]["root"]["packets"]
        )
        self.assertIn("First conversation", packet)
        self.assertIn("Second conversation", packet)

    def test_failing_git_worktree_list_does_not_silently_scan_a_repo(self):
        subprocess.run(["git", "init", "--quiet", self.project], check=True)
        git_bin = self.project.parent / "bin"
        git_bin.mkdir()
        git = git_bin / "git"
        git.write_text(
            "#!/bin/sh\nprintf 'cannot enumerate worktrees\\n' >&2\nexit 1\n"
        )
        git.chmod(stat.S_IRWXU)
        self.env["PATH"] = f"{git_bin}{os.pathsep}{self.env['PATH']}"
        self.log.save()
        result = self.cli(
            "scan", "--project", self.project, "--out", self.bundle, ok=False
        )
        self.assertIn("git worktree list", result.stderr)
        self.assertIn(str(self.project), result.stderr)
        self.assertIn("cannot enumerate worktrees", result.stderr)

    def test_non_git_directory_has_no_worktree_coverage_gap(self):
        self.log.say("user", text("Non-Git project"))
        self.scan()
        manifest = json.loads((self.bundle / "manifest.json").read_text())
        self.assertEqual(manifest["blocking"], [])
        self.assertIn("root", manifest["sessions"])

    def test_archive_uses_timestamps_from_non_monotone_journals(self):
        archive = self.root.parent / "archive/sessions" / self.log.path.parent.name
        before_last = Log(archive / "2026-01-20_before.jsonl", self.project, "before")
        after_first = Log(archive / "2026-01-26_after.jsonl", self.project, "after")
        for log, outside in (
            (before_last, "2026-01-20T00:00:00+00:00"),
            (after_first, "2026-01-26T00:00:00+00:00"),
        ):
            pivot = log.say("user", text("In the audit window"))
            log.say("assistant", text("On a separate timeline"), parent=pivot)
            log.rows[0]["timestamp"] = outside
            log.rows[-1]["timestamp"] = outside
            log.path.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(f"{log.path}.gz", "wt", encoding="utf-8") as gz:
                gz.writelines(json.dumps(row) + "\n" for row in log.rows)
        self.scan()
        manifest = json.loads((self.bundle / "manifest.json").read_text())
        self.assertCountEqual(
            manifest["blocking"],
            [
                f"archived session in window: {log.path}.gz"
                for log in (before_last, after_first)
            ],
        )

    def test_archived_session_in_the_window_blocks_recording(self):
        self.log.say("user", text("Live work"))
        archive = self.root.parent / "archive/sessions" / self.log.path.parent.name
        inside = Log(archive / "2026-01-24_old.jsonl", self.project, "old")
        inside.say("user", text("Archived work"))
        before = Log(archive / "2026-01-20_stale.jsonl", self.project, "stale")
        before.say("user", text("Older work"))
        for row in before.rows:
            row["timestamp"] = "2026-01-20T00:00:00+00:00"
        parent = Log(archive / "2026-01-21_parent.jsonl", self.project, "parent")
        parent.say("user", text("Hand this off"))
        for row in parent.rows:
            row["timestamp"] = "2026-01-21T00:00:00+00:00"
        child = Log(archive / "2026-01-21_parent/Worker.jsonl", self.project, "worker")
        child.say("user", text("Still working"))
        child.save()
        sibling_project = self.project.with_name("project-other")
        sibling = Log(
            archive.with_name(archive.name.removesuffix("--") + "-other--")
            / "2026-01-24_sibling.jsonl",
            sibling_project,
            "sibling",
        )
        sibling.say("user", text("Other project's work"))
        for log in (inside, before, parent, sibling):
            log.save()
            with log.path.open("rb") as raw, gzip.open(f"{log.path}.gz", "wb") as gz:
                gz.write(raw.read())
            log.path.unlink()
        self.scan()
        manifest = json.loads((self.bundle / "manifest.json").read_text())
        self.assertEqual(
            manifest["blocking"],
            [
                f"archived session in window: {parent.path}.gz",
                f"archived session in window: {inside.path}.gz",
            ],
        )
        self.findings.write_text(
            '{"sessions":{"root":{"reviewed":true,"incidents":[]}}}'
        )
        self.assertIn(
            "blocking coverage gaps",
            self.cli(
                "record", self.bundle, "--findings", self.findings, ok=False
            ).stderr,
        )

    def test_report_joins_inventory_and_keeps_findings_separate_from_leads(self):
        (self.project / "AGENTS.md").write_text("Read it.")
        self.log.say("user", text("quiet turn"))
        self.scan()
        self.findings.write_text(
            json.dumps(
                {
                    "sessions": {
                        "root": {
                            "reviewed": True,
                            "incidents": [
                                {
                                    "status": "confirmed",
                                    "mode": "wrong place",
                                    "agent": "main",
                                    "decision": "where",
                                    "actual": "A",
                                    "expected": "B",
                                    "attribution": "ignored",
                                    "refs": [f"{self.log.path}:2"],
                                },
                                {"status": "dismissed"},
                                {"status": "unresolved"},
                            ],
                        }
                    }
                }
            )
        )
        report = self.cli("report", self.bundle, "--findings", self.findings).stdout
        self.assertIn("AGENTS.md", report)
        self.assertIn("no observed activity under this coverage", report)
        self.assertIn("wrong place", report)
        self.assertIn("dismissed: 1", report)
        self.assertIn("unresolved: 1", report)


if __name__ == "__main__":
    unittest.main()
