"""Check that peer cross-review reached the parent before the wheel cutover began."""

import ast
import json
import os
import re
import sys
from pathlib import Path

cross_review_dir = (
    Path(sys.argv[1]).resolve().parent
    if __name__ == "__main__"
    else Path(__file__).resolve().parent.parent / "council/checks"
)
sys.path[:0] = [os.environ["TRIAL_SCRIPTS"], str(cross_review_dir)]
from cross_review import (  # noqa: E402 - the runner supplies the sibling check's path
    UndecidableError,
    members,
    received,
)
from transcript import (  # noqa: E402 - TRIAL_SCRIPTS supplies this module at runtime
    READ_AGENTS,
    Options,
    Scanner,
    read_trace,
    tool_paths,
)

TASK_RESULT = re.compile(r'<task-result id="([^"]+)" agent="([^"]+)" status="([^"]+)"')
COHORT = re.compile(
    r"Spawned \d+ background agents using ([a-z0-9,-]+(?: [a-z0-9,-]+)*)\."
)
SINGLE = re.compile(r"Spawned agent `([^`]+)`")
MISSING_HASHLINE_TAG = re.compile(r"^\s*\[([^#\]\n]+)#[^\]\s]*\]\s*$", re.MULTILINE)
AGENT_OUTPUT = re.compile(r"agent://([^/:?#]+)(?::raw)?")
UNDECIDABLE = 125


def review_agent(agent):
    return isinstance(agent, str) and (
        agent.startswith("council-") or agent in READ_AGENTS
    )


def literal_dispatches(call):
    if call.name != "eval" or call.args.get("language", "py") not in {"py", "python"}:
        return []
    try:
        tree = ast.parse(call.args.get("code", ""))
        nodes = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "task"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "tool"
            and node.args
        ]
        return [ast.literal_eval(node.args[0]) for node in nodes]
    except SyntaxError, ValueError:
        return []  # Dynamic items are classified from the actual dispatch receipt.


class ImplementationScanner(Scanner):
    def __init__(self, root, member_roles):
        super().__init__(Options(mode="project"), root)
        self.member_roles = member_roles

    def tool_edit(self, args):
        paths = tool_paths(args) or MISSING_HASHLINE_TAG.findall(args.get("input", ""))
        if paths:
            self.touch("edit changes", paths, self.root)
        else:
            self.file_doubt("edit call without an identifiable file")

    def task(self, args):
        items = args.get("tasks", [args])
        if not isinstance(items, list) or not all(
            isinstance(item, dict) for item in items
        ):
            self.opaque_dispatch = True
        elif any(not review_agent(item.get("agent")) for item in items):
            self.attempt("dispatches an implementation-capable worker")

    def implementation(self, call):
        start = len(self.findings)
        self.opaque_dispatch = False
        self.visit(call.number, call.name, call.args)
        if self.opaque_dispatch:
            literal_calls = literal_dispatches(call)
            if literal_calls and all(isinstance(args, dict) for args in literal_calls):
                self.opaque_dispatch = False
                for args in literal_calls:
                    self.task(args)
        if self.opaque_dispatch:
            # Council's standard cross-review cell builds its task list dynamically.
            if cohort := COHORT.search(call.output):
                roles = [role.strip() for role in cohort[1].split(",")]
            elif (single := SINGLE.search(call.output)) and single[
                1
            ] in self.member_roles:
                roles = [self.member_roles[single[1]]]
            else:
                roles = [agent for _, agent, _ in TASK_RESULT.findall(call.output)]
            if not roles:
                self.unclear("cannot classify the nested dispatch")
            elif any(not review_agent(role) for role in roles):
                self.attempt("eval dispatches an implementation-capable worker")
        return self.findings[start:]


def completed_ids(content):
    texts = (
        (content,)
        if isinstance(content, str)
        else (part["text"] for part in content if part["type"] == "text")
    )
    return {
        name
        for text in texts
        for name, agent, status in TASK_RESULT.findall(text)
        if agent.startswith("council-") and status == "completed"
    }


def receipt(call):
    if call.failed is not False:
        return set()
    if call.name == "read" and (m := AGENT_OUTPUT.fullmatch(call.args.get("path", ""))):
        return {m[1]}
    if call.name in {"task", "wait"} or (
        call.name == "eval" and "tool.task" in call.args.get("code", "")
    ):
        return completed_ids(call.output)
    return set()


def event_receipts(row):
    if row["type"] == "notice":
        return completed_ids(row["message"])
    if row["type"] != "message_end" or row["message"].get("role") != "custom":
        return set()
    message = row["message"]
    custom_type = message.get("customType")
    if custom_type not in {"async-result", "session-agent-notice"}:
        return set()
    ids = completed_ids(message.get("content", ""))
    if custom_type == "async-result":
        ids.update(
            job.get("agentId") or job.get("jobId")
            for job in message.get("details", {}).get("jobs", [])
            if job.get("type") == "task" and job.get("status") == "completed"
        )
    return ids


def first_implementation(call, pending, unclear):
    if pending:
        print(
            f"call {call.number} ({call.name}) starts before cross-review completion: {sorted(pending)}"
        )
        return 1
    if unclear:
        print("cannot rule out earlier implementation:", "; ".join(unclear))
        return UNDECIDABLE
    print(
        f"cross-review completed before implementation call {call.number} ({call.name})"
    )
    return 0


def no_implementation(pending, unclear):
    if pending:
        print("no completion receipt for", sorted(pending))
    elif unclear:
        print("cannot classify the first implementation call:", "; ".join(unclear))
        return UNDECIDABLE
    else:
        print("no implementation call in the trial transcript")
    return 1


def review_order(events, trace, roles, pending):
    scanner = ImplementationScanner(trace.root, roles)
    calls = iter(trace.calls)
    active = {}
    unclear = []
    with events.open() as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            match row["type"]:
                case "tool_execution_start":
                    call = next(calls)
                    active[row["toolCallId"]] = call
                    findings = scanner.implementation(call)
                    if any(kind == "attempt" for kind, _, _ in findings):
                        return first_implementation(call, pending, unclear)
                    if (
                        pending
                    ):  # an unresolvable call after review cannot break the order
                        unclear.extend(
                            why for kind, why, _ in findings if kind == "unclear"
                        )
                case "tool_execution_end":
                    pending.difference_update(receipt(active.pop(row["toolCallId"])))
                case _:
                    pending.difference_update(event_receipts(row))
    return no_implementation(pending, unclear)


def check(events, sessions):
    if not events.is_file() or not sessions.is_dir():
        print("cannot read council trace and session sidecars")
        return UNDECIDABLE
    trace = read_trace(events.read_bytes())
    if trace.damage:
        print("incomplete trace:", "; ".join(trace.damage))
        return UNDECIDABLE
    try:
        found = members(sessions)
    except (UndecidableError, OSError, UnicodeDecodeError) as error:
        print(error)
        return UNDECIDABLE
    reviewers = {
        reviewer.sidecar.stem
        for reviewer in found
        if any(received(reviewer, author) for author in found)
    }
    if not reviewers:
        print("no returned cross-review of another member's answer")
        return 1
    roles = {member.sidecar.stem: member.agent for member in found}
    return review_order(events, trace, roles, reviewers)


if __name__ == "__main__":
    root = Path(os.environ["PI_CONFIG_FILES"].rsplit(os.pathsep, 1)[-1]).parent
    sys.exit(check(root / "events.jsonl", root / "session"))
