"""Extract evidence from one omp transcript tree; no incident classification."""

import html
import re
import shlex
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from session_projection import call_paths
from session_sources import (
    URI,
    blocks,
    eval_cell_output,
    excerpt,
    guidance_key,
    is_shaken,
    message_details,
    normalized_instruction,
    target_path,
    text_of,
    tree,
)

KNOWN_TYPES = {
    "session",
    "title",
    "title_change",
    "message",
    "model_usage",
    "thinking_level_change",
    "model_change",
    "sampling_change",
    "service_tier_change",
    "compaction",
    "branch_summary",
    "reset_boundary",
    "custom",
    "label",
    "ttsr_injection",
    "credential_pin",
    "session_init",
    "mode_change",
    "custom_message",
}
KNOWN_CUSTOM = {
    "advisor",
    "async-result",
    "date-cwd-reminder",
    "eval-state-context",
    "goal-mode-context",
    "interrupted-thinking",
    "irc:incoming",
    "job_result",
    "memory_recall",
    "mid-run-todo-nudge",
    "plan-mode-context",
    "plan-mode-reference",
    "provider-refusal",
    "resolve-reminder",
    "session_activation",
    "session_exit",
    "session-stop-continuation",
    "skill-prompt",
    "system-prompt-digest",
    "todo-error-reminder",
    "todo_hud_state",
    "tool_approval_requested",
    "tool_approval_resolved",
    "tool_execution_start",
    "tool-call-loop-redirect",
    "ttsr-injection",
    "unexpected-stop-retry",
    "vibe-mode-context",
}
ATTR = re.compile(r'([\w-]+)="([^"]*)"')
RULE_TAG = re.compile(
    r"<system-(interrupt|reminder)\b([^>]*)>(.*?)</system-\1>", re.DOTALL
)
MATCHED = re.compile(r'^Matched: "(.*)"$', re.MULTILINE)
ADVISORY = re.compile(r"<advisory\b([^>]*)>(.*?)</advisory>", re.DOTALL)
TASK_TAG = re.compile(r"<task-result\b([^>]*)>")
WAIT_AGENT = re.compile(
    r"^### (\S+) \[task\] [^\n]+\n(?:Label: [^\n]+\n)?Agent: agent://([^,\s]+)",
    re.MULTILINE,
)
GUARD = re.compile(
    r"blocked by tool policy|requires (?:explicit |human |user )?approval|requires human confirmation|guard blocked|^Rule: core\.",
    re.IGNORECASE | re.MULTILINE,
)
PROTOCOL = re.compile(
    r"hash #[\da-f]+|never displayed|anchor|body restates|snapshot|stale (?:ref|hash)|patch parse|invalid patch",
    re.IGNORECASE,
)
PROTOCOL_KINDS = {
    "parse",
    "stale_tag",
    "unknown_tag",
    "other_file_tag",
    "missing_tag",
    "header_only",
    "unseen_lines",
    "out_of_range",
    "ambiguous_boundary",
}
SKILL_BODY = re.compile(
    r'\[IMPORTANT: User invoked the "([^"]+)" skill|^Skill: .+[/\\]([^/\\]+)[/\\]SKILL\.md$',
    re.MULTILINE,
)


def unique(items):
    return list(dict.fromkeys(items))


def skill_prompt(msg):
    details = msg.get("details") or {}
    if name := details.get("name"):
        return (
            details.get("prompt") or f"/skill:{name} {details.get('args', '')}".rstrip()
        )
    return ""


def genuine_prompt(row):
    message = row.message
    if message.get("role") == "user" and message.get("attribution") in {None, "user"}:
        return text_of(message)
    if (
        message.get("customType") == "skill-prompt"
        and message.get("attribution") == "user"
    ):
        return skill_prompt(message)
    return ""


def context_fields(row, rules_md):
    content = row.data.get("systemPrompt")
    prompt = content if isinstance(content, str) else "\n".join(content or [])

    def section(tag):
        hit = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", prompt, re.DOTALL)
        return hit[1] if hit else ""

    generic = " ".join(section("generic-rules").split())
    candidates = [path for path, body in rules_md.items() if body and body in generic]
    return {
        "basis": "observed" if content is not None else "unknown",
        "files": unique(
            html.unescape(path)
            for path in re.findall(r'<file path="([^"]+)"', section("repo-rules"))
        ),
        "rules_md": candidates,
        "generic_rules": bool(generic),
        "skills": re.findall(r"^- ([^:\n]+):", section("skills"), re.MULTILINE),
        "rules": re.findall(r"^- ([^\s]+) \(", section("domain-rules"), re.MULTILINE),
    }


@dataclass(slots=True)
class Call:
    row: object
    block: dict
    results: list

    @property
    def tool(self):
        return self.block["name"]

    @property
    def args(self):
        args = self.block.get("arguments")
        return args if isinstance(args, dict) else {}

    @property
    def call_id(self):
        return self.block["id"]


def index_calls(records):
    calls = defaultdict(list)
    results = {}
    for row in records:
        if row.message.get("role") == "assistant":
            for block in blocks(row.message):
                if block.get("type") == "toolCall":
                    call = Call(row, block, [])
                    calls[call.call_id].append(call)
    for row in records:
        if row.message.get("role") == "toolResult" and (
            call := enclosing_call(calls, row.message.get("toolCallId"), row)
        ):
            call.results.append(row)
            results[row] = call
    return calls, results


def enclosing_call(calls, call_id, row):
    return max(
        (call for call in calls.get(call_id, ()) if call.row.includes(row)),
        key=lambda call: call.row.enter,
        default=None,
    )


def nonzero_exit(details):
    code = details.get("exitCode")
    return type(code) is int and code != 0


FALSE_STATUS_ONE = {
    "grep",
    "egrep",
    "fgrep",
    "rg",
    "ag",
    "diff",
    "cmp",
    "test",
    "[",
    "[[",
}
GIT_VALUE_OPTIONS = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--config-env",
}
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*\+?=")
SHELL_GAP_NOISE = re.compile(rb"\\\n|#[^\n]*")
CONDITION_BOUNDARY = re.compile(rb"\b(then|elif|else|do)\b")


def git_diff_predicate(args):
    for arg in args:
        if arg in GIT_VALUE_OPTIONS:
            next(args, None)
        elif not arg.startswith("-"):
            if arg != "diff":
                break
            for option in args:
                if option == "--":
                    break
                if option in {"--exit-code", "--quiet"}:
                    return True
            break
    return False


def traced_stage_words(command):
    try:
        words = iter(shlex.split(command))
    except ValueError:
        return "", iter(())
    executable = next(
        (Path(word).name for word in words if not ASSIGNMENT.match(word)), ""
    )
    return executable, words


def traced_stage_error(node, command):
    if node["st"] != 1:
        return True
    if node["k"] == "cond":  # [[ … ]] is a compound test.
        return False
    if node["k"] != "simple":
        return True
    executable, words = traced_stage_words(command)
    return executable not in FALSE_STATUS_ONE and not (
        executable == "git" and git_diff_predicate(words)
    )


def recovered_pipelines(nodes, members, gap):
    failed = previous = None
    for index in members:
        node = nodes[index]
        if node["state"] in {"ok", "fail"} and node.get("taken") is not False:
            if failed is not None and gap(
                previous["hi"], node["lo"]
            ).lstrip().startswith(b"||"):
                yield failed
            failed = index if node["state"] == "fail" else None
        previous = node


def handled_trace_nodes(nodes, children, script, at):
    def gap(lo, hi):
        return SHELL_GAP_NOISE.sub(b"", script[at + lo : at + hi])

    handled = set()
    for index, members in children.items():
        parent = nodes[index]
        if parent["k"] == "and_or" and len(members) > 1:
            handled.update(recovered_pipelines(nodes, members, gap))
        elif parent["k"] in {"if", "while", "until"}:
            end, condition = parent["lo"], True
            for child in members:
                node = nodes[child]
                if keywords := CONDITION_BOUNDARY.findall(gap(end, node["lo"])):
                    condition = keywords[-1] == b"elif"
                if condition:
                    handled.add(child)
                end = node["hi"]
    return handled


def trace_handled(nodes, handled, index):
    while index is not None:
        if index in handled:
            return True
        index = nodes[index].get("p")
    return False


def last_trace_root(units):
    for unit in reversed(units):
        nodes = unit["nodes"]
        for index in reversed(range(len(nodes))):
            node = nodes[index]
            if "p" not in node and node["state"] in {"ok", "fail"}:
                return unit, index
    return None, None


def exit_path(nodes, children, root):
    while root is not None and nodes[root]["state"] == "fail":
        yield root
        siblings = reversed(children.get(root, ()))
        if nodes[root]["k"] == "pipeline":
            # A failed pipeline reports its rightmost nonzero stage.
            root = next((i for i in siblings if nodes[i].get("st")), None)
        else:
            root = next(
                (
                    i
                    for i in siblings
                    if nodes[i]["k"] in {"and_or", "pipeline"}
                    and nodes[i]["state"] in {"ok", "fail"}
                ),
                None,
            )


SIGPIPE_STATUS = 141


def grep_caps_pipeline_input(words):
    for arg in words:
        if arg == "--" or not arg.startswith("-"):
            break
        if arg.startswith("--"):
            option, equals, _ = arg.partition("=")
            if option in {"--quiet", "--silent", "--max-count"}:
                return True
            if not equals and option in {
                "--regexp",
                "--file",
                "--color",
                "--context",
                "--before-context",
                "--after-context",
            }:
                next(words, None)
            continue
        for offset, option in enumerate(arg[1:], 2):
            if option in "qm":
                return True
            if option in "efABCDdg":
                if offset == len(arg):
                    next(words, None)
                break
    return False


def caps_pipeline_input(command):
    executable, words = traced_stage_words(command)
    return executable == "head" or (
        executable in {"grep", "egrep", "fgrep", "rg", "ag"}
        and grep_caps_pipeline_input(words)
    )


def trace_command(script, at, node):
    return script[at + node["lo"] : at + node["hi"]].decode()


def capped_upstream(nodes, siblings, upstream, script, at):
    for index in siblings:
        if index <= upstream:
            continue
        node = nodes[index]
        if node["state"] == "ok" and caps_pipeline_input(
            trace_command(script, at, node)
        ):
            return True
        if node["state"] == "fail" and node.get("st") != SIGPIPE_STATUS:
            break
    return False


def unmasked_stages(unit, failing, script, call_status, exit_root):
    nodes, at = unit["nodes"], unit["at"]
    children = defaultdict(list)
    for index, node in enumerate(nodes):
        if (parent := node.get("p")) is not None:
            children[parent].append(index)
    handled = handled_trace_nodes(nodes, children, script, at)
    reported = set(exit_path(nodes, children, exit_root))
    for index in failing:
        node = nodes[index]
        parent = node["p"]
        if (
            len(children[parent]) == 1
            or trace_handled(nodes, handled, parent)
            or (index in reported and node["st"] == call_status)
            or (
                node["st"] == SIGPIPE_STATUS
                and capped_upstream(nodes, children[parent], index, script, at)
            )
        ):
            continue
        command = trace_command(script, at, node)
        if traced_stage_error(node, command):
            yield {"command": command, "status": node["st"]}


def pipeline_failures(message):
    details = message_details(message)
    trace = details.get("trace")
    if not trace or trace.get("v") != 1:
        return []
    status = details.get("exitCode") or trace.get("status")
    exit_unit, exit_root = last_trace_root(trace["units"]) if status else (None, None)
    script = None
    stages = []
    for unit in trace["units"]:
        at = unit.get("at")
        if at is None:
            continue
        nodes = unit["nodes"]
        failing = [
            index
            for index, node in enumerate(nodes)
            if node["state"] == "fail"
            and node.get("st")
            and (parent := node.get("p")) is not None
            and nodes[parent]["k"] == "pipeline"
        ]
        if failing:
            # Unit and node offsets are UTF-8 bytes, not character positions.
            if script is None:
                script = trace["script"].encode()
            stages.extend(
                unmasked_stages(
                    unit,
                    failing,
                    script,
                    status,
                    exit_root if unit is exit_unit else None,
                )
            )
    return stages


def pipeline_details(tool, result):
    if tool == "bash" and result and (stages := pipeline_failures(result.message)):
        return {"failed_stages": stages}
    return {}


def classify_result(call, result):
    if result is None:
        stop = call.row.message.get("stopReason")
        return (
            (
                "blocked"
                if "TTSR matched rule" in call.row.message.get("errorMessage", "")
                else "aborted"
                if stop == "aborted"
                else "no-result"
            ),
            False,
            "",
        )
    if not result.message.get("isError"):
        details = result.message.get("details") or {}
        return (
            ("failed" if call.tool == "bash" and nonzero_exit(details) else "ok"),
            False,
            "",
        )
    body = text_of(result.message)
    if hit := GUARD.search(body):
        summary = body[hit.start() :].strip().split("\n\n", 1)[0]
        return "blocked", False, excerpt(summary, 180)
    if stop_rules(body) or body.startswith("TTSR interrupt on another tool call"):
        return "blocked", False, ""
    if re.match(
        r"^(?:aborted|interrupted by|stopped by|tool execution was aborted)",
        body,
        re.IGNORECASE,
    ):
        return "aborted", False, ""
    kind = message_details(result.message).get("errorKind")
    protocol = kind in PROTOCOL_KINDS if kind else bool(PROTOCOL.search(body))
    return "failed", call.tool == "edit" and protocol, ""


def call_targets(call):
    args = call.args
    if call.tool in {"edit", "write"}:
        return call_paths(args)
    if call.tool == "bash":
        return [excerpt(args.get("command", ""), 88)]
    if call.tool == "read":
        return [p.strip() for p in (args.get("path") or "").split(";") if p.strip()]
    return [
        excerpt(value, 88)
        for key in ("path", "target", "query", "agent", "name", "url", "pattern")
        if isinstance(value := args.get(key), str)
    ]


def call_fields(tool, targets, key_for_path):
    target = excerpt(", ".join(targets), 180)
    fields = {"tool": tool, "target": target}
    visible = targets
    if tool in {"edit", "write"}:
        visible = [path for path in targets if not URI.match(path)]
        if targets and not visible:
            fields["internal"] = True
        if targets and targets != [target]:
            fields["paths"] = targets
    if tool != "bash" and any(map(key_for_path, visible)):
        fields["guidance"] = True
    return fields


def read_extent(path, key):
    plain = target_path(path)
    if plain.endswith(("://", "/")):
        return "listing"
    if SELECTED_RANGE.search(path):
        return "range"
    if key.startswith("skill://") and "/" in key.removeprefix("skill://"):
        return "reference"
    return "body"


SELECTED_RANGE = re.compile(r":-?\d")
READ_LISTS = ("[Skills]", "[Rules]", "Available skills:", "Available rules:")


def read_outcomes(message, paths, outcome):
    if outcome != "ok":
        return dict.fromkeys(paths, "no-result" if outcome == "no-result" else "failed")
    if len(paths) == 1:
        return {
            paths[0]: "listing" if text_of(message).startswith(READ_LISTS) else "ok"
        }
    details = message_details(message)
    notes = details.get("notes") or ()
    displayed = details.get("displayReadTargets") or ()
    links = details.get("displayReadTargetLinks") or ()
    # omp emits explicit per-part errors even though the outer read succeeds.
    # The display list may expand one request into several resolved targets.
    outcomes = dict.fromkeys(paths, "unknown")
    complete = len(displayed) == len(paths) and all(
        target_path(actual) == target_path(asked)
        for asked, actual in zip(paths, displayed, strict=True)
    )
    for path in paths:
        prefix = f"Could not read {path}: "
        if any(note.startswith(prefix) for note in notes):
            outcomes[path] = "failed"
        elif complete or any(
            actual == path and link
            for actual, link in zip(displayed, links, strict=False)
        ):
            outcomes[path] = "ok"
    return outcomes


def ast_edits(result):
    details = result.get("details") or {}
    for command in details.get("toolCommands") or ():
        inner = command.get("inner") or {}
        if (
            command.get("tool") == "resolve"
            and inner.get("sourceToolName") == "ast_edit"
        ):
            inner = inner.get("sourceResultDetails") or {}
        elif command.get("tool") != "ast_edit":
            continue
        if inner.get("applied") is True:
            yield from inner.get("files") or ()


def wrapped_notice(body):
    rules, matched = [], {}
    mode = "unknown"
    modes = (
        ("Rule judge flagged", "judged"),
        ("output was not interrupted", "prose-notice"),
        ("tool ran.", "tool-reminder"),
    )
    for kind, attrs_text, value in RULE_TAG.findall(body):
        attrs = dict(ATTR.findall(attrs_text))
        if attrs.get("reason") != "rule_violation" or not (name := attrs.get("rule")):
            continue
        rules.append(name)
        if hit := MATCHED.search(value):
            matched[name] = html.unescape(hit[1])
        mode = (
            "interrupt"
            if kind == "interrupt"
            else next((mode for phrase, mode in modes if phrase in value), mode)
        )
    return rules, matched, mode


def rule_notice(row):
    message = row.message
    role = message.get("role")
    custom = message.get("customType") == "ttsr-injection"
    if not custom and role not in {"developer", "toolResult"}:
        return None
    body = text_of(message)
    if role == "toolResult" and not body.startswith(
        ("<system-reminder", "<system-interrupt", "TTSR matched rule")
    ):
        return None
    rules, matched, mode = wrapped_notice(body)
    if custom:
        details = message.get("details") or {}
        rules = unique([*(details.get("rules") or []), *rules])
        matched.update(details.get("matched") or {})
        if details.get("deliveryId") is not None:
            mode = "prose-notice"
        elif (
            mode == "unknown"
            and row.parent
            and stop_rules(row.parent.message.get("errorMessage"))
        ):
            mode = "interrupt"
    if not rules:
        return None
    return (
        rules,
        mode,
        {name: excerpt(value, 140) for name, value in matched.items()},
    )


def stop_rules(reason):
    if hit := re.match(r"TTSR matched rules?:\s*(.+)", reason or ""):
        return [name.strip() for name in hit[1].split(",")]
    return []


def rule_neighbours(row):
    for node in row.ancestors():
        if node.message.get("role") in {"assistant", "user"} or node.kind in {
            "reset_boundary",
            "compaction",
            "branch_summary",
        }:
            break
        yield node


def output_batch(row, calls):
    for node in row.ancestors():
        if node.message.get("role") == "assistant":
            batch = [
                call
                for block in blocks(node.message)
                if block.get("type") == "toolCall"
                and (call := enclosing_call(calls, block["id"], row))
            ]
            # A tool-phase interrupt can append a second, empty aborted message.
            if batch or node.message.get("stopReason") != "aborted":
                return batch
        if node.message.get("role") == "user" or node.kind in {
            "reset_boundary",
            "compaction",
            "branch_summary",
        }:
            break
    return []


def reminder_link(notice, results):
    row, marker = notice.row, notice.marker
    if call := results.get(row):
        return call, "exact", [row.ref]
    result = next((node for node in rule_neighbours(row) if node in results), None)
    if result is None:
        return None, "unknown", []
    call = results[result]
    start = marker.parent if marker else None
    if (
        start
        and start.data.get("customType") == "tool_execution_start"
        and start.data["data"].get("toolCallId") == call.call_id
    ):
        return call, "exact", [start.ref, result.ref]
    return call, "batch", [result.ref]


@dataclass(slots=True)
class Delivery:
    row: object
    marker: object
    rules: list
    mode: str

    def link(self, calls, results):
        row = self.row
        if self.mode == "tool-reminder":
            call, linkage, refs = reminder_link(self, results)
            if call and linkage == "exact":
                return [call], linkage, refs
        if self.mode not in {"interrupt", "tool-reminder", "judged"}:
            return [], "unknown", []
        batch = output_batch(row, calls)
        if self.mode == "interrupt":
            for call in batch:
                for result in call.results:
                    if (
                        result.includes(row)
                        and result.message.get("isError")
                        and set(stop_rules(text_of(result.message))) == set(self.rules)
                    ):
                        return [call], "exact", [result.ref]
        return batch, "batch" if batch else "unknown", []


def deliveries(records, calls, results):
    markers = {
        row: set(row.data.get("injectedRules") or [])
        for row in records
        if row.kind == "ttsr_injection"
    }
    notices = {
        row: notice for row in records if (notice := rule_notice(row)) is not None
    }
    paired = {}
    used = set()
    for row, (rules, _, _) in notices.items():
        for node in rule_neighbours(row):
            if node in notices:
                break
            if markers.get(node) == set(rules) and node not in used:
                paired[row] = node
                used.add(node)
                break
    for marker, rules in markers.items():
        if (
            marker not in used
            and marker.parent in notices
            and marker.parent not in paired
            and set(notices[marker.parent][0]) == rules
        ):
            paired[marker.parent] = marker
            used.add(marker)
    for row in sorted(
        set(notices) | (set(markers) - used), key=lambda node: node.enter
    ):
        if row in notices:
            rules, mode, matched = notices[row]
        else:
            rules, mode, matched = sorted(markers[row]), "unknown", {}
        if not rules:
            continue
        marker = paired.get(row)
        batch, linkage, refs = Delivery(row, marker, rules, mode).link(calls, results)
        trigger = [
            {"id": call.call_id, "delivery_branch": row.branch, **call.row.ref}
            for call in batch
        ]
        yield (
            row,
            {
                "rules": rules,
                "mode": mode,
                "matched": matched,
                "trigger": trigger,
                "linkage": linkage,
            },
            [
                *([marker.ref] if marker else []),
                *refs,
                *(call.row.ref for call in batch),
            ],
        )


def task_status(message):
    details = message.get("details") or {}
    body = text_of(message)
    handles = dict(WAIT_AGENT.findall(body))
    observed = {}
    for attrs in TASK_TAG.findall(body):
        values = dict(ATTR.findall(attrs))
        if child := values.get("id"):
            observed[child] = (values.get("status"), child)
    tasks = [job for job in details.get("jobs") or [] if job.get("type") == "task"]
    for task in tasks or details.get("results") or []:
        child = task.get("id") or task.get("jobId") or task.get("agentId")
        status = task.get("status")
        if not status and isinstance(task.get("exitCode"), int):
            status = (
                "aborted"
                if task.get("aborted")
                else "failed"
                if task["exitCode"]
                else "completed"
            )
        if child and status:
            observed[child] = (
                status,
                task.get("agentId") or handles.get(child) or child,
            )
    return {
        child: (status, handle)
        for child, (status, handle) in observed.items()
        if status in {"completed", "failed", "aborted"}
    }


@dataclass(slots=True)
class AuditScope:
    session: str
    agent: str
    window: tuple
    rules_md: dict
    parent_calls: dict
    child_paths: dict
    inventory_paths: dict


@dataclass(slots=True)
class AsyncFailure:
    row: object
    refs: list
    target: str
    stages: list | None = None
    origin: object = None


def eval_excerpt(output):
    preview = excerpt(output)
    if (
        gate := re.search(r"^## Cases \((Gates: .+)\)$", output, re.MULTILINE)
    ) and gate[1] not in preview:
        verdict = excerpt(gate[1], 145)
        return f"{verdict} · {excerpt(output, 297 - len(verdict))}"
    return preview


class Extractor:
    def __init__(self, records, head, scope):
        self.records = [record for record in records if record.enter]
        self.scope = scope
        self.head = head
        self.since, self.until = scope.window
        self.calls, self.results = index_calls(self.records)
        self.guards = {}
        self.tasks = defaultdict(list)
        self.denials = defaultdict(list)
        self.async_calls = {}
        self.async_failures = defaultdict(list)
        self.facts = []
        self.cwd = Path(head.data["cwd"])
        self.inits = [row for row in records if row.kind == "session_init"]

    def emit(self, row, kind, refs=(), *, prior=False, **fields):
        if not (prior or self.since <= row.ts < self.until):
            return
        self.facts.append(
            (
                row.enter,
                {
                    "kind": kind,
                    **({"prior": True} if prior else {}),
                    "ts": row.ts + "Z",
                    "branch": row.branch,
                    "turn": row.turn,
                    "refs": list(
                        {
                            (ref["file"], ref["line"]): ref for ref in (row.ref, *refs)
                        }.values()
                    ),
                    **fields,
                },
            )
        )

    def inspect_call(self, call):
        row = call.row
        ordered = sorted(
            (item for item in call.results if self.since <= item.ts < self.until),
            key=lambda item: (item.branch != row.branch, item.enter),
        )
        result = ordered[0] if ordered and ordered[0].branch == row.branch else None
        outcome, protocol, _ = classify_result(call, result)
        if outcome == "no-result" and any(
            item.ts >= self.until for item in call.results
        ):
            outcome = "pending"
        extra = [result.ref] if result else []
        branches = []
        for alternate in ordered:
            if alternate is not result:
                state, _, _ = classify_result(call, alternate)
                branches.append(
                    {
                        "branch": alternate.branch,
                        "outcome": state,
                        "ref": alternate.ref,
                        **pipeline_details(call.tool, alternate),
                    }
                )
                extra.append(alternate.ref)
        targets = call_targets(call)
        covered = (
            call.tool == "read"
            and targets
            and outcome == "ok"
            and not branches
            and all(map(self.guidance_path, targets))
            and all(
                state in {"ok", "listing"}
                for state in read_outcomes(
                    result.message, unique(targets), outcome
                ).values()
            )
        )
        if covered:
            return
        self.emit(
            row,
            "CALL",
            extra,
            **call_fields(call.tool, targets, self.guidance_path),
            id=call.call_id,
            outcome=outcome,
            **pipeline_details(call.tool, result),
            **({"protocol": True} if protocol else {}),
            **({"other_outcomes": branches} if branches else {}),
        )
        if call.tool == "read" and not call.results:
            self.inspect_read(row, targets, call, outcome)
        if call.tool == "ask" and not call.results:
            self.emit(
                row,
                "ASK",
                question=excerpt(
                    call.args.get("html", "") or call.args.get("question", "")
                ),
                status="no-result",
                answers=[],
                timed_out=False,
            )

    def inspect_late_result(self, row, call):
        outcome, protocol, _ = classify_result(call, row)
        self.emit(
            row,
            "CALL",
            [call.row.ref],
            **call_fields(call.tool, call_targets(call), self.guidance_path),
            outcome=outcome,
            late_result=True,
            **pipeline_details(call.tool, row),
            **({"protocol": True} if protocol else {}),
        )

    def guidance_path(self, path):
        return guidance_key(path, self.cwd, self.scope.inventory_paths)

    def inspect_read(self, row, targets, call, outcome, *, prior=False):
        refs = (call.row.ref,) if row is not call.row else ()
        for path, state in read_outcomes(row.message, unique(targets), outcome).items():
            if (key := self.guidance_path(path)) is None:
                continue
            extent = read_extent(path, key) if state == "ok" else state
            self.emit(
                row,
                "READ",
                refs,
                prior=prior,
                target=path,
                key=key,
                extent=extent,
                route="read",
            )

    def inspect_result(self, row):
        message = row.message
        call = self.results.get(row)
        extra = [call.row.ref] if call else []
        if call and not self.since <= call.row.ts < self.until:
            self.inspect_late_result(row, call)
        tool = message.get("toolName")
        if tool == "ask":
            self.inspect_ask(row, call, extra)
        elif tool == "eval":
            self.inspect_eval_output(row, extra)
        if tool in {"task", "wait", "await", "yield"}:
            self.inspect_task(row, extra)
            self.inspect_async_jobs(row, extra)
        if tool == "bash":
            if call and (
                job := (message_details(message).get("async") or {}).get("jobId")
            ):
                self.async_calls[row.branch, job] = call.row
            self.inspect_ast_edits(row, extra, ast_edits(message))
        elif tool == "ast_edit" and not message.get("isError"):
            details = message.get("details") or {}
            if details.get("applied") is True:
                self.inspect_ast_edits(row, extra, details.get("files") or ())
        if message.get("isError"):
            self.inspect_guard(row, call, extra)

    def inspect_guard(self, row, call, refs):
        if call:
            _, _, reason = classify_result(call, row)
        else:
            body = text_of(row.message)
            reason = excerpt(body, 180) if GUARD.search(body) else ""
        if reason:
            key = (row.branch, reason)
            if key not in self.guards:
                self.guards[key] = (row, [])
            self.guards[key][1].append([row.ref, *refs])

    def inspect_ask(self, row, call, refs):
        details = message_details(row.message)
        answers = [
            {
                "question": excerpt(str(item.get("question", "")), 200),
                "answer": excerpt(str(item.get("answer", "")), 180),
            }
            for item in details.get("answers") or []
        ]
        question = {}
        if not answers and call:
            question["question"] = excerpt(
                call.args.get("html", "") or call.args.get("question", "")
            )
        self.emit(
            row,
            "ASK",
            refs,
            answers=answers,
            timed_out=bool(details.get("timedOut")),
            status="answered" if answers else "unanswered",
            **question,
        )

    def inspect_eval_output(self, row, refs):
        message = row.message
        body = next((b["text"] for b in blocks(message) if b.get("type") == "text"), "")
        if is_shaken(body) and (output := eval_cell_output(message)):
            self.emit(row, "OUTPUT", refs, excerpt=f"eval {eval_excerpt(output)}")

    def inspect_ast_edits(self, row, refs, paths):
        paths = unique(paths)
        if paths:
            self.emit(
                row,
                "CALL",
                refs,
                tool="ast_edit",
                outcome="ok",
                target=", ".join(paths),
                paths=paths,
                edited=True,
                **({"guidance": True} if any(map(self.guidance_path, paths)) else {}),
            )

    def inspect_async_jobs(self, row, refs=()):
        jobs = (row.message.get("details") or {}).get("jobs") or ()
        for job in jobs:
            if job.get("type") == "bash" and nonzero_exit(job):
                name = job.get("jobId") or job.get("id")
                status = job["exitCode"]
                label = f"job {name}: exit {status} {job.get('label') or ''}".rstrip()
                self.record_async_failure(name, status, AsyncFailure(row, refs, label))

    def record_async_failure(self, name, status, report):
        branch = report.row.branch
        owner = report.origin or self.async_calls.get((branch, name))
        if owner is None or not name:
            self.emit_async_failure(
                report.row, report.refs, report.target, report.stages
            )
            return
        self.async_failures[branch, owner, name, status].append(report)

    def emit_async_failure(self, row, refs, target, stages, *, lines=()):
        self.emit(
            row,
            "CALL",
            refs,
            tool="bash",
            outcome="failed",
            target=target,
            **({"failed_stages": stages} if stages else {}),
            **({"job_lines": lines} if lines else {}),
        )

    def emit_async_failures(self):
        for reports in self.async_failures.values():
            first = reports[0]
            best = next(
                (report for report in reports if report.origin is not None), first
            )
            refs = [ref for report in reports for ref in (report.row.ref, *report.refs)]
            lines = sorted({report.row.ref["line"] for report in reports})
            self.emit_async_failure(
                first.row,
                refs,
                best.target,
                best.stages,
                lines=lines if len(lines) > 1 else (),
            )

    def inspect_job_result(self, row):
        data = row.data.get("data") or {}
        if data.get("toolName") != "bash":
            return
        call = enclosing_call(self.calls, data.get("toolCallId"), row)
        frame = data.get("result") or {}
        details = message_details(frame)
        refs = [call.row.ref] if call else []
        failed = nonzero_exit(details)
        stages = pipeline_failures(frame)
        if failed:
            name = (details.get("async") or {}).get("jobId")
            target = call_targets(call)[0] if call else "background job"
            target += f": exit {details['exitCode']}"
            if name:
                target = f"job {name}: {target}"
                if call:
                    self.async_calls.setdefault((row.branch, name), call.row)
            self.record_async_failure(
                name,
                details["exitCode"],
                AsyncFailure(row, refs, target, stages, call.row if call else None),
            )
        elif stages:
            self.emit(
                row,
                "CALL",
                refs,
                tool="bash",
                outcome="failed" if frame.get("isError") else "ok",
                target=call_targets(call)[0] if call else "background job",
                failed_stages=stages,
            )
        self.inspect_ast_edits(row, refs, ast_edits(frame))

    def inspect_task(self, row, extra=()):
        if self.since <= row.ts < self.until:
            for child, (status, handle) in task_status(row.message).items():
                self.tasks[child, row.branch].append((row, status, extra, handle))

    def emit_tasks(self):
        for (child, _), snapshots in self.tasks.items():
            snapshots.sort(key=lambda snap: snap[0].ref["line"])
            status = snapshots[-1][1]
            row, refs = None, []
            child_file = None
            for source, observed, extra, handle in reversed(snapshots):
                if observed != status:
                    break
                row = source
                refs.extend((source.ref, *extra))
                child_file = (
                    self.scope.child_paths.get(handle)
                    or self.scope.child_paths.get(child)
                    or child_file
                )
            self.emit(
                row,
                "TASK",
                refs,
                child=child,
                status=status,
                **({"child_file": child_file} if child_file else {}),
            )

    def inspect_assistant(self, row, message):
        if content := text_of(message).strip():
            content = " ".join(content.split())
            head, tail = 260, 100
            preview = (
                content
                if len(content) <= head + tail
                else f"{content[:head]} … {content[-tail:]}"
            )
            self.emit(row, "REPLY", excerpt=preview)
        if message.get("stopReason") in {"aborted", "error"}:
            error = message.get("errorMessage") or ""
            by = "error"
            if error == "Interrupted by user":
                by = "user"
            elif error == "Stopped by parent agent":
                by = "parent"
            elif rules := stop_rules(error):
                by = f"rule:{rules[0]}"
            details = {}
            if by == "error" and message.get("stopReason") == "error" and error:
                code = re.search(r"\(code=([\w.-]+)\)\s*$", error)
                details = (
                    {"reason": code[1]}
                    if code
                    else {
                        "reason": excerpt(error, 180),
                        "reason_is_excerpt": True,
                    }
                )
            self.emit(row, "STOP", by=by, **details)

    def inspect_init(self, row, *, prior=False):
        fields = context_fields(row, self.scope.rules_md)
        self.emit(row, "CONTEXT", prior=prior, **fields)
        if row is self.inits[0]:
            task = row.data.get("task") or ""
            task = re.sub(r"^Complete assignment thoroughly:\s+", "", task)
            parent = self.scope.parent_calls.get(row.data.get("parentToolCallId"))
            self.emit(
                row,
                "ASSIGN",
                [parent] if parent else [],
                prior=prior,
                excerpt=excerpt(task, 450),
                parent_call=parent,
            )

    def inspect_message(self, row, *, prior=False):
        msg = row.message
        role = msg.get("role")
        prompt = genuine_prompt(row)
        if role == "assistant":
            self.inspect_assistant(row, msg)
        elif role == "user" or prompt:
            value = prompt or text_of(msg)
            if (
                self.scope.agent != "main"
                and msg.get("attribution") == "agent"
                and not msg.get("steering")
            ):
                return
            self.emit(
                row,
                "USER",
                prior=prior,
                author="user"
                if prompt or msg.get("attribution") in {None, "user"}
                else "harness",
                steer=bool(msg.get("steering")),
                excerpt=excerpt(value, 500),
                **(
                    {"normalized": normalized_instruction(value)}
                    if prompt and not prior
                    else {}
                ),
            )
        elif role == "toolResult":
            self.inspect_result(row)
        elif role == "bashExecution" and not msg.get("excludeFromContext"):
            self.emit(
                row,
                "USER",
                author="user",
                steer=False,
                excerpt=excerpt(msg.get("command", ""), 500),
            )

    def inspect_custom(self, row, custom):
        msg = row.message
        details = msg.get("details") or {}
        if custom == "advisor":
            notes = details.get("notes") or []
            observed = [
                (item.get("severity"), item.get("note"))
                for item in notes
                if item.get("note")
            ]
            if not observed:
                observed = [
                    (dict(ATTR.findall(attrs)).get("severity"), value)
                    for attrs, value in ADVISORY.findall(text_of(msg))
                ]
            for severity, value in observed or [("unknown", text_of(msg))]:
                self.emit(
                    row,
                    "ADVISOR",
                    severity=severity or "unknown",
                    excerpt=excerpt(value),
                    display_only=bool(msg.get("excludeFromContext")),
                )
        elif custom == "irc:incoming":
            parent = details.get("fromParent")
            self.emit(
                row,
                "USER",
                author="parent" if parent else "peer",
                steer=True,
                excerpt=excerpt(details.get("message") or text_of(msg), 500),
            )
        elif custom == "async-result":
            self.inspect_task(row)
            self.inspect_async_jobs(row)

    def inspect_reads(self, row, custom, *, prior=False):
        msg = row.message
        role = msg.get("role")
        if role == "toolResult":
            call = self.results.get(row)
            if call and call.tool == "read":
                outcome, _, _ = classify_result(call, row)
                self.inspect_read(row, call_targets(call), call, outcome, prior=prior)
        elif role == "fileMention":
            for file in msg.get("files", ()):
                path = file.get("path")
                if path and (key := self.guidance_path(path)) is not None:
                    self.emit(
                        row,
                        "READ",
                        prior=prior,
                        target=path,
                        key=key,
                        extent=read_extent(path, key),
                        route="autoload",
                    )
        self.inspect_skill(row, custom, prior=prior)

    def inspect_skill(self, row, custom, *, prior):
        msg = row.message
        if (
            custom == "skill-prompt"
            or msg.get("role") == "developer"
            or msg.get("synthetic")
        ):
            name = (
                (msg.get("details") or {}).get("name")
                if custom == "skill-prompt"
                else None
            )
            hit = SKILL_BODY.search(text_of(msg)) if name is None else None
            if name or hit:
                target = f"skill://{name or hit[1] or hit[2]}"
                self.emit(
                    row,
                    "READ",
                    prior=prior,
                    target=target,
                    key=target,
                    extent="body",
                    route="invoked"
                    if msg.get("attribution") == "user" or (hit and hit[1])
                    else "autoload",
                )

    def inspect_approval(self, row, custom):
        data = row.data.get("data") or {}
        call_id = data.get("toolCallId")
        if custom == "tool_approval_requested":
            self.denials[call_id].append(row)
        elif data.get("approved") is False:
            text = data.get("reason") or ""
            reason = (
                "no-ui"
                if "interactive UI" in text
                else "denied"
                if "denied" in text.lower()
                else "aborted"
            )
            request = next(
                (
                    node
                    for node in reversed(self.denials[call_id])
                    if node.includes(row)
                ),
                None,
            )
            call = enclosing_call(self.calls, call_id, row)
            self.emit(
                row,
                "DENY",
                [node.ref for node in (request, call.row if call else None) if node],
                reason=reason,
                excerpt=excerpt(text),
                tool=data.get("toolName"),
            )

    def inspect(self, row):
        kind = row.kind
        custom = row.data.get("customType") or row.message.get("customType")
        if kind == "session_init":
            self.inspect_init(row)
        if kind == "message" or custom == "skill-prompt":
            self.inspect_message(row)
        if (
            kind == "custom_message"
            or row.message.get("role") in {"developer", "custom"}
            or row.message.get("synthetic")
        ):
            self.inspect_custom(row, custom)
        self.inspect_reads(row, custom)
        if custom in {"tool_approval_requested", "tool_approval_resolved"}:
            self.inspect_approval(row, custom)
        elif custom == "job_result":
            self.inspect_job_result(row)
        boundaries = {
            "compaction": "compaction",
            "reset_boundary": "reset",
            "branch_summary": "branch-switch",
        }
        if kind in boundaries:
            self.emit(
                row,
                "BOUNDARY",
                boundary=boundaries[kind],
                **(
                    {"first_kept": row.data["firstKeptEntryId"]}
                    if "firstKeptEntryId" in row.data
                    else {}
                ),
            )
        if kind == "model_change" and (
            row.data.get("fallback")
            or any(node.message.get("role") == "assistant" for node in row.ancestors())
        ):
            self.emit(
                row, "BOUNDARY", boundary="model-change", model=row.data.get("modelId")
            )

    def emit_branch_boundaries(self):
        branches = {fact["branch"] for _, fact in self.facts}
        for row in self.records:
            parent = row.parent
            if (
                parent
                and row.branch in branches
                and row.branch != parent.branch
                and row.kind != "branch_summary"
            ):
                self.emit(
                    row,
                    "BOUNDARY",
                    [parent.ref],
                    boundary="branch-switch",
                    from_entry=parent.entry,
                )

    def emit_base(self):
        if self.inits:
            for row in self.inits:
                if row.ts < self.since and row.turn not in self.window_turns:
                    self.inspect_init(row, prior=True)
        elif self.scope.agent != "main":
            self.emit(
                self.head,
                "CONTEXT",
                prior=self.head.ts < self.since,
                basis="unknown",
                files=[],
                skills=[],
                rules=[],
            )

    def prior_guidance_nodes(self):
        """Only evidence ancestral to an in-window turn can inform that turn."""
        visited, prior = set(), set()
        for row in self.records:
            if not (
                self.since <= row.ts < self.until
                and row.message.get("role") in {"assistant", "user", "bashExecution"}
            ):
                continue
            for parent in row.ancestors():
                if parent in visited or parent.kind == "reset_boundary":
                    break
                visited.add(parent)
                if parent.ts < self.since:
                    prior.add(parent)
        return prior

    def extract(self):
        self.window_turns = {
            row.turn for row in self.records if self.since <= row.ts < self.until
        }
        prior_guidance = self.prior_guidance_nodes()
        if self.window_turns:
            self.emit_base()
        if self.head.data.get("forkTrigger") not in {
            None,
            "task",
            "linked",
        } or self.head.data.get("continuationOf"):
            self.emit(
                self.head,
                "BOUNDARY",
                boundary="fork",
                from_entry=self.head.data.get("forkedAt"),
                from_session=self.head.data.get("parentSession"),
            )
        self.emit_window(prior_guidance)
        self.emit_tasks()
        self.emit_async_failures()
        for row, fields, refs in deliveries(self.records, self.calls, self.results):
            self.emit(row, "RULE", refs, prior=row in prior_guidance, **fields)
        for (_, reason), (row, instances) in self.guards.items():
            self.emit(
                row,
                "GUARD",
                [ref for refs in instances for ref in refs],
                reason=reason,
                count=len(instances),
            )
        self.emit_branch_boundaries()
        return [fact for _, fact in sorted(self.facts, key=lambda item: item[0])]

    def emit_window(self, prior_guidance):
        by_row = defaultdict(list)
        for options in self.calls.values():
            for call in options:
                by_row[call.row].append(call)
        for row in sorted(self.records, key=lambda item: item.enter):
            if self.since <= row.ts < self.until:
                self.inspect(row)
                for call in by_row.get(row, ()):
                    self.inspect_call(call)
            elif row.ts < self.since:
                self.inspect_prior(row, prior_guidance)

    def inspect_prior(self, row, prior_guidance):
        if row in prior_guidance:
            custom = row.data.get("customType") or row.message.get("customType")
            self.inspect_reads(row, custom, prior=True)
        if row.turn in self.window_turns:
            if row.kind == "session_init":
                self.inspect_init(row, prior=True)
            elif row.message.get("role") == "user":
                self.inspect_message(row, prior=True)


def extract(records, head, scope):
    gaps = tree(records)
    parser = Extractor(records, head, scope)
    facts = parser.extract()
    calls = {
        call_id: options[-1].row.ref
        for call_id, options in parser.calls.items()
        if len(options) == 1
    }
    return facts, calls, gaps
