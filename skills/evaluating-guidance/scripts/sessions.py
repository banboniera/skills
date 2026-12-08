#!/usr/bin/env python3
"""Digest or index omp guidance activity, record review progress, or extract rule cases."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from itertools import islice
from pathlib import Path

URL_PATH = re.compile(
    r"^[a-z][a-z0-9+.-]*://"
)  # internal URLs (local://, xd://) are no project files


WRAPPER = re.compile(
    r"<(system-reminder|system-notice|EXTREMELY_IMPORTANT|file|memories|irc)\b.*?</\1>",
    re.DOTALL,
)
ADVISORY = re.compile(
    r'<advisory\b[^>]*severity="(\w+)"[^>]*>(.*?)</advisory>', re.DOTALL
)
RULE_BLOCK = re.compile(
    r"(?:<|&lt;)system-(interrupt|reminder)\b([^>]*)>(.*?)(?:<|&lt;)/system-\1>",
    re.DOTALL,
)
ATTRIBUTE = re.compile(r'([\w-]+)="([^"]*)"')
MATCHED = re.compile(r'^Matched: "(.*)"$', re.MULTILINE)
LOAD_TARGET = re.compile(r"((?:skill|rule)://[^?#:\s;]+)")
SKILL_INVOKED = re.compile(r'^\[IMPORTANT: User invoked the "([^"]+)" skill\b')
SKILL_PATH = re.compile(r"^---\n\nSkill: (.+[/\\]SKILL\.md)$", re.MULTILINE)
HASHLINE = re.compile(r"^\[([^\]#]+)#[0-9A-Za-z]{4}\]\s*$")
APPLY_PATCH = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$")
TASK_RESULT = re.compile(r"<task-result\b([^>]*)>(.*?)</task-result>", re.DOTALL)
TASK_OUTPUT = re.compile(r"<(output|error)>\s*(.*?)\s*</\1>", re.DOTALL)
FINAL_STATUS = {"completed", "failed", "aborted"}
GUIDANCE = re.compile(
    r"(^|/)(AGENTS|CLAUDE|RULES|WATCHDOG|SKILL)\.(md|ya?ml)$"
    r"|(^|/)\.?omp/(agent/)?(rules|skills|commands|agents|extensions)/"
    r"|(^|/)skills/[^/]+/"
)
SHELL_EDIT = re.compile(
    r"\b(?:rm|mv)\s[^;&|\n]*(?:\.omp/|AGENTS\.md|SKILL\.md)[^;&|\n]*"
)
MAX_DELIVERY_EXAMPLES = 3
OPEN_START = "0001-01-01T00:00:00.000000"
OPEN_END = "9999-12-31T23:59:59.999999"
CORRECTION = re.compile(
    r"^(?:no|don['\u2019]t|stop|why did you|i told you)\b|\bagain\b", re.IGNORECASE
)
READ_SELECTOR = re.compile(r":(?=-?\d|raw\b|img\b)")


@dataclass(frozen=True, slots=True)
class _ReviewWindow:
    since: str
    until: str
    origin: str
    live: bool = True


def timestamp(value: str) -> str:
    """UTC window bounds share the ISO spelling of persisted stamps, without Z."""
    try:
        date = datetime.fromisoformat(value)
    except ValueError as exc:
        msg = f"invalid UTC time: {value}"
        raise argparse.ArgumentTypeError(msg) from exc
    if date.tzinfo is not None:
        date = date.astimezone(UTC).replace(tzinfo=None)
    return date.isoformat(timespec="microseconds")


def stamp_key(stamp):
    whole, _, fraction = stamp.rstrip("Z").partition(".")
    return f"{whole}.{fraction.ljust(6, '0')}"


def in_window(stamp, since, until):
    return since <= stamp_key(stamp) < until


def session_root(explicit):
    return (
        Path(
            explicit
            or os.environ.get("GUIDANCE_SESSIONS")
            or agent_directory() / "sessions"
        )
        .expanduser()
        .resolve()
    )


def entries(path):
    """Read physical JSONL lines; a live session may have an incomplete tail."""
    with path.open(encoding="utf-8", errors="replace") as lines:
        for number, line in enumerate(lines, 1):
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                yield number, item


def header(path):
    with contextlib.closing(entries(path)) as rows:
        return next(
            (entry for _, entry in islice(rows, 5) if entry.get("type") == "session"),
            {},
        )


def project_roots(project):
    listing = subprocess.run(
        ["git", "-C", project, "worktree", "list", "--porcelain", "-z"],
        check=False,
        capture_output=True,
        text=True,
    ).stdout
    return {
        project,
        *(
            Path(item[9:]).resolve()
            for item in listing.split("\0")
            if item.startswith("worktree ")
        ),
    }


def bucket_prefixes(path):
    def encode(parts):
        return re.sub(r"[/\\:]", "-", "/".join(parts))

    yield f"--{encode(path.parts[1:])}", "--"
    for base, prefix in (
        (Path.home().resolve(), "-"),
        (Path(tempfile.gettempdir()).resolve(), "-tmp"),
        (Path("/tmp"), "-tmp"),  # noqa: S108 - Mirrors omp's /tmp bucket encoding; does not create files.
    ):
        if path.is_relative_to(base):
            relative = encode(path.relative_to(base).parts)
            yield prefix.rstrip("-") + "-" + relative if relative else prefix, ""


def selected_path(path, root, excludes, running):
    return not any(
        fnmatchcase(str(value), pattern)
        for value in (path, path.relative_to(root), path.name)
        for pattern in excludes
    ) and (running is None or path.resolve().with_suffix("") != running.with_suffix(""))


def candidates(root, roots, excludes, window, *, get_header=header):
    """Narrow by bucket, filename and append mtime before reading headers."""
    live = window.live
    prefixes = {pair for project in roots for pair in bucket_prefixes(project)}
    running = os.environ.get("PI_SESSION_FILE")
    running = Path(running).expanduser().resolve() if running else None
    cutoff = datetime.fromisoformat(window.since).replace(tzinfo=UTC).timestamp()
    if not root.is_dir():
        return
    buckets = [
        bucket
        for bucket in root.iterdir()
        if bucket.is_dir()
        and any(
            bucket.name == prefix + suffix
            or (
                bucket.name.startswith(
                    prefix if prefix in {"-", "--"} else prefix + "-"
                )
                and bucket.name.endswith(suffix)
            )
            for prefix, suffix in prefixes
        )
    ]
    for path in sorted(
        (p for b in buckets for p in b.glob("*.jsonl")),
        key=lambda p: (p.name, p.parent),
    ):
        if not selected_path(path, root, excludes, running):
            continue
        children = sorted(
            child
            for child in path.with_suffix("").rglob("*.jsonl")
            if not child.name.startswith("__")
            and child.name != "changes.jsonl"
            and selected_path(child, root, excludes, running)
            and (not live or child.stat().st_mtime >= cutoff)
        )
        main_recent = not live or path.stat().st_mtime >= cutoff
        if not (main_recent or children):
            continue
        head = get_header(path)
        cwd = head.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            continue
        canonical = Path(cwd).resolve()
        if not any(canonical.is_relative_to(project) for project in roots):
            continue
        # The header is written when the session starts. Newer live sessions
        # cannot have events in the requested window.
        if (
            live
            and isinstance(head.get("timestamp"), str)
            and stamp_key(head["timestamp"]) >= window.until
        ):
            continue
        yield path, main_recent, children


def blocks(message):
    content = message.get("content") or []
    return [{"type": "text", "text": content}] if isinstance(content, str) else content


def text_of(message):
    return "\n".join(
        block["text"] for block in blocks(message) if block.get("type") == "text"
    )


def unique(values):
    return list(dict.fromkeys(values))


def tool_files(tool, arguments):
    """Project edit/write arguments to the matcher-visible text for each file."""
    path = arguments.get("path") or arguments.get("file_path")
    if tool == "write":
        if path:
            yield path, arguments.get("content", "")
        return
    payload = arguments.get("input", "")
    if not isinstance(payload, str):
        return
    by_path = {}
    active = None
    for line in payload.split("\n"):
        section = HASHLINE.fullmatch(line) or APPLY_PATCH.fullmatch(line)
        if section:
            active = by_path.setdefault(section[1], [])
        elif active is not None and line.startswith("+"):
            active.append(line[1:])
    if by_path:
        for path, lines in by_path.items():
            yield path, "\n".join(lines)
    elif path:
        yield path, arguments.get("new_string", arguments.get("newString", ""))


def custom_rule(entry):
    content = text_of(entry)
    details = entry.get("details") or {}
    tags = list(rule_blocks(content))
    mode = "unknown"
    if tags and all(tag == "interrupt" for tag, _, _ in tags):
        mode = "interrupt"
    elif tags and all(
        body.lstrip().startswith("Rule judge flagged") for _, _, body in tags
    ):
        mode = "judged"
    matched = {rule: hit[1] for _, rule, body in tags if (hit := MATCHED.search(body))}
    matched.update(details.get("matched") or {})
    return unique(details.get("rules") or [rule for _, rule, _ in tags]), mode, matched


def rule_blocks(content):
    for kind, attrs, body in RULE_BLOCK.findall(content):
        rule = dict(ATTRIBUTE.findall(attrs)).get("rule")
        if rule:
            yield kind, rule, body


def read_targets(arguments):
    return unique(
        m[1]
        for target in str(arguments.get("path", "")).split(";")
        if (m := LOAD_TARGET.match(target.lstrip()))
    )


def is_body(target):
    return "/" not in target.split("://", 1)[1] or target.endswith("/SKILL.md")


def selected_skill(entry, message):
    """Use invocation metadata or the wrapper emitted by the skill loader."""
    source = entry if entry.get("type") == "custom_message" else message
    if source.get("customType") == "skill-prompt":
        name = (source.get("details") or {}).get("name")
        if isinstance(name, str) and name:
            return f"skill://{name}", "invoked" if source.get(
                "attribution"
            ) == "user" else "autoload"
    if (
        source.get("customType") in {"skill-prompt", "custom-message"}
        or message.get("synthetic")
        or message.get("role") == "developer"
    ):
        value = text_of(source)
        if hit := SKILL_INVOKED.match(value):
            return f"skill://{hit[1]}", "invoked"
        if hit := SKILL_PATH.search(value):
            return f"skill://{Path(hit[1]).parent.name}", "autoload"
    return None


def task_results(source):
    """Read final statuses from task results, not task-start progress snapshots."""
    details = source.get("details") or {}
    content = text_of(source)
    tagged = {}
    for attrs, body in TASK_RESULT.findall(content):
        fields = dict(ATTRIBUTE.findall(attrs))
        if child := fields.get("id"):
            output = TASK_OUTPUT.search(body)
            tagged[child] = (
                fields.get("status"),
                output[2] if output else body.strip(),
            )
    jobs = [job for job in details.get("jobs") or [] if job.get("type") == "task"]
    results = jobs or details.get("results") or ({"id": child} for child in tagged)
    for result in results:
        child = (
            result.get("agentId")
            or result.get("id")
            or result.get("jobId")
            or result.get("agent")
        )
        if not child:
            continue
        status, value = tagged.get(child, (None, ""))
        status = (result.get("status") or status or "").lower()
        if not status and isinstance(result.get("exitCode"), int):
            status = (
                "aborted"
                if result.get("aborted")
                else "failed"
                if result["exitCode"]
                else "completed"
            )
        if status in FINAL_STATUS:
            value = (
                value
                or result.get("resultText")
                or result.get("errorText")
                or result.get("output")
                or result.get("result")
                or result.get("error")
                or ""
            )
            yield (
                {"agent": child, "status": status, "result": str(value)[:200]},
                result.get("settledAtMs"),
            )


def file_read_targets(arguments):
    for raw in str(arguments.get("path", "")).split(";"):
        path = READ_SELECTOR.split(raw.strip(), maxsplit=1)[0]
        if not URL_PATH.match(path) and GUIDANCE.search(path):
            yield path


def tool_observations(tool, arguments, *, file_reads=False):
    """Return digest observations and the matcher input, if any, for one call."""
    if tool == "read":
        targets = read_targets(arguments)
        if file_reads:
            targets = unique([*targets, *file_read_targets(arguments)])
        if targets:
            sub = (
                "body"
                if all(URL_PATH.match(t) and is_body(t) for t in targets)
                else "file"
            )
            return [
                (
                    "LOAD",
                    ", ".join(targets),
                    {"targets": targets, "sub": sub, "outcome": "no-result"},
                )
            ], []
    if tool in {"edit", "write"}:
        files = [
            (path, text)
            for path, text in tool_files(tool, arguments)
            if not URL_PATH.match(path)
        ]
        guidance = sorted({path for path, _ in files if GUIDANCE.search(path)})
        if guidance:
            return [
                ("EDIT", ", ".join(guidance), {"tool": tool, "paths": guidance})
            ], files
        return [], files
    if tool == "bash":
        return [
            ("EDIT", cmd, {"tool": tool})
            for cmd in SHELL_EDIT.findall(arguments.get("command", ""))
        ], []
    return [], []


def check_result(message):
    tool = message.get("toolName")
    code = (message.get("details") or {}).get("exitCode", message.get("exitCode"))
    data = {"tool": tool, "call": message.get("toolCallId")}
    label = tool or "tool"
    if code is not None:
        data["exit_code"] = code
        label += f" (exit {code})"
    return f"{label}: {text_of(message)}", data


def observe_load(load, result):
    if result.get("isError"):
        load["outcome"] = "failed"
        return
    load["outcome"] = "ok"
    value = text_of(result)
    if re.match(r"^\[?Directory(?: listing)?[: ]", value, re.IGNORECASE):
        load["sub"] = "listing"
    elif value.startswith(("[Skill file:", "[Rule file:")):
        load["sub"] = "body"


@dataclass(frozen=True, slots=True)
class _EntryContext:
    number: int
    stamp: str
    entry_id: str | None
    parent: str | None
    role: str | None
    kind: str | None
    batch: str | None
    reply: dict | None
    inside: bool


class _SessionEvents:
    def __init__(self, path, actor, *, collect_cases, index):
        self.transcript = str(path)
        self.actor = actor
        self.collect_cases = collect_cases
        self.index = index
        self.rows, self.edits = [], []
        self.parents, self.batch_at, self.reply_at = {}, {}, {}
        self.loads, self.written, self.tool_results = {}, defaultdict(list), set()
        self.custom_rules, self.injections = {}, {}
        self.delivered, self.pending = defaultdict(list), []
        self.seen_replies, self.settled_tasks = set(), set()
        self.last_reply = None

    def _row(self, ctx, kind, text="", data=None):
        event = {
            "kind": kind,
            "line": ctx.number,
            "stamp": ctx.stamp,
            "entry": ctx.entry_id,
            "parent": ctx.parent,
            "actor": self.actor,
            "text": text,
            "data": data or {},
        }
        if self.actor != "main":
            event["file"] = self.transcript
        return event

    def _add(self, ctx, kind, text="", data=None):
        if ctx.inside and (not self.index or kind in {"LOAD", "EDIT", "USER"}):
            self.rows.append(self._row(ctx, kind, text, data))

    def observe(self, number, entry, stamp, *, inside):
        entry_id, parent = entry.get("id"), entry.get("parentId")
        message = entry.get("message") or {}
        ctx = _EntryContext(
            number=number,
            stamp=stamp,
            entry_id=entry_id,
            parent=parent,
            role=message.get("role"),
            kind=entry.get("type"),
            batch=self.batch_at.get(parent),
            reply=self.reply_at.get(parent),
            inside=inside,
        )
        if entry_id is not None:
            self.parents[entry_id] = parent
            self.batch_at[entry_id] = entry_id if ctx.role == "assistant" else ctx.batch
            self.reply_at[entry_id] = ctx.reply

        self._observe_kind(ctx, entry)
        self._observe_role(ctx, entry, message)
        if (
            ctx.inside
            and (
                ctx.role in {"user", "developer", "custom"}
                or ctx.kind == "custom_message"
            )
            and (skill := selected_skill(entry, message))
        ):
            name, sub = skill
            self._add(
                ctx, "LOAD", name, {"targets": [name], "sub": sub, "outcome": "ok"}
            )

    def _observe_kind(self, ctx, entry):
        if ctx.kind == "ttsr_injection":
            self._observe_injection(ctx, entry)
        elif ctx.kind == "custom_message":
            self._observe_custom_message(ctx, entry)
        elif ctx.kind == "compaction":
            self._add(
                ctx,
                "COMPACT",
                entry.get("summary") or entry.get("shortSummary") or "",
                {
                    key: entry[key]
                    for key in ("method", "tokensBefore", "tokensAfter")
                    if key in entry
                },
            )
        elif ctx.kind == "model_change":
            self._add(
                ctx,
                "MODEL",
                entry.get("model") or "",
                {"role": entry.get("role") or "default"},
            )

    def _observe_injection(self, ctx, entry):
        rules = unique(entry.get("injectedRules") or [])
        extra, mode, matched = self.custom_rules.get(ctx.parent, ([], "unknown", {}))
        if rules and extra and set(rules) != set(extra):
            mode, matched = "unknown", {}
        rules = rules or extra
        event = self._row(
            ctx, "RULE", data={"rules": rules, "mode": mode, "matched": dict(matched)}
        )
        self.injections[ctx.entry_id] = event
        if ctx.inside:
            self.rows.append(event)
        if rules and mode != "unknown" and ctx.batch is not None:
            self.delivered[ctx.batch].extend(rules)
        elif rules:
            # A later developer reminder may still tie it to its batch.
            self.pending.append((ctx.batch, event))

    def _observe_custom_message(self, ctx, entry):
        custom_type = entry.get("customType")
        if custom_type == "ttsr-injection":
            self.custom_rules[ctx.entry_id] = custom_rule(entry)
        elif not ctx.inside:
            return
        elif custom_type == "advisor":
            for severity, note in ADVISORY.findall(text_of(entry)):
                self._add(
                    ctx,
                    "ADVISOR",
                    f"{severity}: {note.strip()}",
                    {"severity": severity},
                )
        elif custom_type == "session-stop-continuation":
            self._add(ctx, "GATE", text_of(entry))
        elif custom_type == "async-result":
            for data, _ in task_results(entry):
                self._add(ctx, "TASK", task_line(data), data)

    def _observe_role(self, ctx, entry, message):
        if ctx.role == "assistant":
            self._observe_assistant(ctx, message)
        elif ctx.role == "developer":
            self._correlate_reminder(ctx, message)
        elif ctx.role == "toolResult":
            self._observe_tool_result(ctx, message)
        elif (
            ctx.inside
            and (ctx.role == "user" or ctx.kind == "custom_message")
            and (user := user_text(entry, message)).strip()
        ):
            self._observe_user(ctx, message, user)

    def _observe_user(self, ctx, message, user):
        if self.index:
            if not message.get("synthetic"):
                self._add(ctx, "USER", user)
            return
        if ctx.reply is not None and ctx.reply["line"] not in self.seen_replies:
            self.rows.append(ctx.reply)
            self.seen_replies.add(ctx.reply["line"])
        self._add(ctx, "USER", ("(mid-run) " if message.get("steering") else "") + user)

    def _observe_assistant(self, ctx, message):
        if not self.index and (answer := text_of(message)).strip():
            self.last_reply = self._row(ctx, "AGENT", answer)
            self.reply_at[ctx.entry_id] = self.last_reply
        if not ctx.inside:
            return
        error = message.get("errorMessage") or ""
        if message.get("stopReason") == "aborted" and error == "Interrupted by user":
            self._add(ctx, "ABORT")
        elif message.get("stopReason") == "error":
            self._add(ctx, "ERROR", error)
        for block in blocks(message):
            if block.get("type") == "toolCall":
                self._observe_tool_call(ctx, block)

    def _observe_tool_call(self, ctx, block):
        tool, call = block.get("name"), block.get("id")
        observations, files = tool_observations(
            tool, block.get("arguments") or {}, file_reads=self.index
        )
        for observation, value, data in observations:
            if observation == "LOAD":
                self.loads[ctx.entry_id, call] = data
            else:
                self.written[ctx.entry_id, call].append(data)
            self._add(ctx, observation, value, data)
        if self.collect_cases:
            for file, snippet in files:
                self.edits.append(
                    (
                        ctx.entry_id,
                        {
                            "snippet": snippet,
                            "source": "tool",
                            "tool": tool,
                            "path": file,
                            "agent": self.actor,
                            "transcript": self.transcript,
                            "line": ctx.number,
                            "entry": ctx.entry_id,
                        },
                    )
                )

    def _correlate_reminder(self, ctx, message):
        names = {
            name: body
            for kind, name, body in rule_blocks(text_of(message))
            if kind == "reminder"
        }
        if not names or ctx.batch is None:
            return
        ancestor = ctx.parent
        claims = defaultdict(list)
        saw_result = False
        while ancestor is not None and ancestor != ctx.batch:
            if ancestor in self.tool_results:
                saw_result = True
            if (row := self.injections.get(ancestor)) is not None and row["data"][
                "mode"
            ] == "unknown":
                for name in row["data"]["rules"]:
                    claims[name].append(row)
            ancestor = self.parents.get(ancestor)
        if not saw_result or ancestor != ctx.batch:
            return
        for name in names:
            if len(claims[name]) != 1:
                continue
            data = claims[name][0]["data"]
            rules = data["rules"]
            if data["mode"] == "unknown" and all(
                rule in names and claims[rule] == claims[name] for rule in rules
            ):
                data["mode"] = "tool-reminder"
                data["matched"].update(
                    {
                        rule: hit[1]
                        for rule in rules
                        if (hit := MATCHED.search(names[rule]))
                    }
                )
                self.delivered[ctx.batch].extend(rules)

    def _observe_tool_result(self, ctx, message):
        call = message.get("toolCallId")
        if ctx.batch is not None:
            self.tool_results.add(ctx.entry_id)
        if (load := self.loads.get((ctx.batch, call))) is not None:
            observe_load(load, message)
        failed = message.get("isError")
        if failed or self.index:
            for edit in self.written.get((ctx.batch, call), ()):
                edit["outcome"] = "failed" if failed else "ok"
        if failed:
            self._add(ctx, "CHECK", *check_result(message))
        tool = message.get("toolName")
        if ctx.inside and tool in {"task", "wait"}:
            self._observe_tasks(ctx, message, tool)

    def _observe_tasks(self, ctx, message, tool):
        for data, settled in task_results(message):
            if tool == "wait" and settled is not None:
                key = (data["agent"], settled)
                if key in self.settled_tasks:
                    continue
                self.settled_tasks.add(key)
            self._add(ctx, "TASK", task_line(data), data)

    def finish_rows(self, since, until):
        reply = self.last_reply
        if reply is not None and in_window(reply["stamp"], since, until):
            self.rows.append({**reply, "kind": "END"})
        for event in self.rows:
            if event["kind"] == "RULE":
                data = event["data"]
                names = ", ".join(data["rules"])
                details = "; ".join(map(str, data["matched"].values()))
                event["text"] = f"{names} ({data['mode']})".lstrip() + (
                    f": {details}" if details else ""
                )
        self.rows.sort(key=lambda row: row["line"])
        return self.rows

    def finish_cases(self):
        unsure = {
            batch for batch, event in self.pending if event["data"]["mode"] == "unknown"
        }
        files = Counter(batch for batch, _ in self.edits)
        for batch, edit in self.edits:
            edit["delivered"] = unique(self.delivered[batch])
            # exact: one file and every delivery tied to it; batch: may include
            # sibling files' rules; unknown: a delivery could not be tied to it.
            edit["delivery"] = (
                "unknown"
                if batch in unsure
                else "exact"
                if files[batch] == 1
                else "batch"
            )
        return [edit for _, edit in self.edits]


def events(path, actor, window, *, collect_cases=False, index=False):
    since, until = window.since, window.until
    session = _SessionEvents(path, actor, collect_cases=collect_cases, index=index)
    for number, entry in entries(path):
        stamp = entry.get("timestamp")
        if isinstance(stamp, str):
            session.observe(number, entry, stamp, inside=in_window(stamp, since, until))
    return session.finish_rows(since, until), session.finish_cases()


def user_text(entry, message):
    if message.get("role") == "user" and message.get("attribution") in {None, "user"}:
        return text_of(message)
    if entry.get("customType") == "skill-prompt" and entry.get("attribution") == "user":
        details = entry.get("details") or {}
        if details.get("prompt"):
            return details["prompt"]
        if name := details.get("name"):
            return f"/skill:{name} {details.get('args', '')}".rstrip()
    return ""


def task_line(data):
    return f"{data['agent']} {data['status']}: {data['result']}"


def squeeze(text, limit):
    text = " ".join(WRAPPER.sub(" ", text).split())
    return text if len(text) <= limit else f"{text[:limit]} …"


def render(path, groups):
    """Markdown lines. Display only: one line per call's reads, model lines only on a change."""
    yield f"# {path}"
    for actor, rows in groups:
        if actor != "main":
            yield ""
            yield f"### {actor}"
        day = model = None
        folded = []
        for index, row in enumerate(rows):
            stamp, kind, data = row["stamp"], row["kind"], row["data"]
            if kind == "MODEL":
                shown = model is not None or actor == "main"
                if row["text"] == model or not shown:
                    model = row["text"]
                    continue
                model = row["text"]
            text = row["text"]
            if kind in {"LOAD", "EDIT"} and data.get("outcome") in {
                "failed",
                "no-result",
            }:
                text += f" ({data['outcome']})"
            following = rows[index + 1] if index + 1 < len(rows) else None
            if (
                kind == "LOAD"
                and following
                and following["kind"] == "LOAD"
                and following["line"] == row["line"]
            ):
                folded.append(text)
                continue
            if folded:
                text, folded = ", ".join([*folded, text]), []
            if stamp[:10] != day:
                day = stamp[:10]
                yield ""
                yield f"## {day}"
            limit = {"USER": 600, "CHECK": 160}.get(kind, 300)
            yield f"{stamp[11:19]} L{row['line']} {kind:<7} {squeeze(text, limit)}".rstrip()


class _DigestTotals:
    def __init__(self):
        self.deliveries = {}
        self.reads = Counter()


def summarize(name, path, groups, lines, totals):
    counts = Counter()
    reads = Counter()
    deliveries = defaultdict(Counter)
    examples = defaultdict(list)
    for _, rows in groups:
        for row in rows:
            kind, data = row["kind"], row["data"]
            counts[kind] += 1
            if kind == "RULE":
                for rule in data["rules"]:
                    deliveries[rule][data["mode"]] += 1
                    if len(examples[rule]) < MAX_DELIVERY_EXAMPLES:
                        examples[rule].append(f"{name}:L{row['line']}")
            elif (
                kind == "LOAD"
                and data["outcome"] == "ok"
                and data["sub"] in {"body", "file", "listing"}
            ):
                reads.update(
                    {
                        f"{scheme}://{target.split('/', 1)[0]}"
                        for uri in data["targets"]
                        for scheme, target in [uri.split("://", 1)]
                    }
                )
    totals.reads.update(reads)
    for rule, modes in deliveries.items():
        total = totals.deliveries.setdefault(rule, {"sessions": 0, "examples": []})
        total["sessions"] += 1
        total["examples"].extend(
            examples[rule][: MAX_DELIVERY_EXAMPLES - len(total["examples"])]
        )
        for mode, count in modes.items():
            total[mode] = total.get(mode, 0) + count
    user_turns = sum(
        row["kind"] == "USER"
        for actor, rows in groups
        if actor == "main"
        for row in rows
    )
    subagents = sum(actor != "main" for actor, _ in groups)
    delivered = sum(sum(modes.values()) for modes in deliveries.values())
    print(
        f"{name} | {lines} | {user_turns} | {counts['ABORT']} | {delivered}"
        f" | {counts['ADVISOR']} | {subagents} | {path}"
    )
    return {
        "digest": name,
        "transcript": str(path),
        "lines": lines,
        "user_turns": user_turns,
        "subagents": subagents,
        "deliveries": dict(deliveries),
        "reads": dict(reads),
    }


def write_private(path, chunks):
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
        "w",
        encoding="utf-8",
    ) as handle:
        handle.writelines(chunks)


def json_text(value):
    return json.dumps(value, ensure_ascii=False) + "\n"


def checkpoint_path(project, root):
    """One checkpoint per project and session history: profiles keep separate histories."""
    default = (
        Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        / "omp-guidance-review"
    )
    directory = Path(os.environ.get("GUIDANCE_REVIEW_STATE") or default).expanduser()
    return directory / (
        hashlib.sha256(f"{project}\n{root}".encode()).hexdigest() + ".json"
    )


def checkpoint(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def record(directory):
    index = json.loads((directory / "index.json").read_text(encoding="utf-8"))
    if index["match"] is not None or index["excludes"]:
        msg = "cannot record a digest filtered by --match or --exclude"
        raise ValueError(msg)
    if len(index["projects"]) != 1 or index.get("explicit_project"):
        msg = "cannot record a digest made with an explicit --project"
        raise ValueError(msg)
    project = Path(index["projects"][0]).resolve()
    root = session_root(None)
    path = checkpoint_path(project, root)
    previous = checkpoint(path)
    since, until = index["since"], index["until"]
    now = datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="microseconds")
    if not since < until <= now:
        msg = f"cannot record the window [{since}, {until}): it must be non-empty and end by now"
        raise ValueError(msg)
    if Path(index["sessions_root"]) != root:
        msg = f"cannot record a digest of {index['sessions_root']}: it is not this profile's session history"
        raise ValueError(msg)
    if previous and since > previous["until"]:
        msg = f"cannot record a gap after {previous['until']}"
        raise ValueError(msg)
    if previous and until <= previous["until"]:
        print(f"review is already recorded through {previous['until']} UTC")
        return
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    value = {
        "project": str(project),
        "since": since,
        "until": until,
        "sessions": len(index["sessions"]),
        "recorded_at": datetime.now(UTC).isoformat(),
    }
    fd, temp = tempfile.mkstemp(prefix=".record-", dir=path.parent)
    temp = Path(temp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json_text(value))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    print(f"recorded through {until} UTC: {path}")


def analyze(args, root, roots, window, *, collect_cases=False):
    if args.sessions or os.environ.get("GUIDANCE_SESSIONS"):
        window = _ReviewWindow(window.since, window.until, window.origin, live=False)
    sources = candidates(
        root,
        roots,
        getattr(args, "exclude", []),
        window,
    )
    for path, main_recent, children in sources:
        groups, found = [], []
        transcripts = ([(path, "main")] if main_recent else []) + [
            (child, child.stem) for child in children
        ]
        for transcript, actor in transcripts:
            rows, edits = events(
                transcript,
                actor,
                window,
                collect_cases=collect_cases,
            )
            if rows:
                groups.append((actor, rows))
            found.extend(edits)
        yield path, groups, found


def digest(args, root, projects, roots, window):
    out = args.out or Path(tempfile.mkdtemp(prefix="guidance-sessions-"))
    if args.out:
        if out.exists() and (not out.is_dir() or any(out.iterdir())):
            msg = f"--out must be a new or empty directory: {out}"
            raise ValueError(msg)
        out.mkdir(parents=True, exist_ok=True, mode=0o700)
        out.chmod(0o700)
    print(f"projects: {', '.join(map(str, projects))}")
    print(f"window:   [{window.since}, {window.until}) UTC ({window.origin})")
    print(f"digests:  {out.resolve()}\n")
    print(
        "digest | lines | user turns | aborts | rule deliveries | advisor notes | subagents | transcript"
    )
    totals, summary = _DigestTotals(), []
    names = set()
    for path, groups, _ in analyze(args, root, roots, window):
        if not groups or (
            args.match
            and not any(
                args.match.search(row["text"]) for _, rows in groups for row in rows
            )
        ):
            continue
        stem = f"{path.stem[:16]}_{path.stem[-8:]}"
        if stem in names:
            stem += "_" + hashlib.sha256(str(path).encode()).hexdigest()[:12]
        names.add(stem)
        markdown = list(render(path, groups))
        write_private(out / f"{stem}.md", (line + "\n" for line in markdown))
        write_private(
            out / f"{stem}.events.jsonl",
            (json_text(row) for _, rows in groups for row in rows),
        )
        summary.append(summarize(f"{stem}.md", path, groups, len(markdown), totals))
    index = {
        "projects": list(map(str, projects)),
        "explicit_project": bool(args.project),
        "since": window.since,
        "until": window.until,
        "match": args.match.pattern if args.match else None,
        "excludes": args.exclude,
        "sessions_root": str(root),
        "sessions": summary,
        "deliveries": totals.deliveries,
    }
    write_private(out / "index.json", [json_text(index)])
    print(
        f"\n{len(summary)} sessions, {sum(row['user_turns'] for row in summary)} user turns"
    )
    print("rule | deliveries by mode | deliberate reads | sessions | examples")
    rules = set(totals.deliveries) | {
        uri.removeprefix("rule://") for uri in totals.reads if uri.startswith("rule://")
    }
    for rule in sorted(rules):
        data = totals.deliveries.get(rule, {})
        modes = ", ".join(
            f"{mode}: {num}"
            for mode, num in sorted(data.items())
            if mode not in {"examples", "sessions"}
        )
        print(
            f"{rule} | {modes or '-'} | {totals.reads[f'rule://{rule}']} | {data.get('sessions', 0)}"
            f" | {', '.join(data.get('examples', []))}"
        )


def in_paths(path, globs, roots):
    """Match globs relative to the first containing project or worktree root."""
    if not globs:
        return True
    candidate = Path(path)
    for root in roots:
        if candidate.is_absolute() and candidate.is_relative_to(root):
            candidate = candidate.relative_to(root)
            break
    return any(candidate.full_match(glob) for glob in globs)


def cases(args, root, roots, window):
    delivered = set(args.delivered)
    # A worktree can be nested inside another checkout.
    roots = sorted(roots, key=lambda path: len(path.parts), reverse=True)
    result = [
        edit
        for _, _, edits in analyze(args, root, roots, window, collect_cases=True)
        for edit in edits
        if (not delivered or delivered.intersection(edit["delivered"]))
        and in_paths(edit["path"], args.path, roots)
    ]
    write_private(
        args.out, [json_text({"rule_cases": result})]
    )  # holds source text: new file, owner-only


INDEX_SCHEMA = """
CREATE TABLE index_info (
    project TEXT NOT NULL, session_root TEXT NOT NULL, since TEXT NOT NULL, until TEXT NOT NULL
);
CREATE TABLE sessions (
    path TEXT PRIMARY KEY, parent TEXT, cwd TEXT NOT NULL, started TEXT, mtime_ns INTEGER NOT NULL
);
CREATE TABLE rule_deliveries (
    session TEXT NOT NULL REFERENCES sessions(path) ON DELETE CASCADE,
    line INTEGER NOT NULL, stamp TEXT NOT NULL, name TEXT NOT NULL, mode TEXT, interrupted INTEGER
);
CREATE TABLE guidance_reads (
    session TEXT NOT NULL REFERENCES sessions(path) ON DELETE CASCADE,
    line INTEGER NOT NULL, stamp TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
    target TEXT NOT NULL, source TEXT NOT NULL
);
CREATE TABLE guidance_edits (
    session TEXT NOT NULL REFERENCES sessions(path) ON DELETE CASCADE,
    line INTEGER NOT NULL, stamp TEXT NOT NULL, path TEXT NOT NULL, tool TEXT NOT NULL
);
CREATE TABLE corrections (
    session TEXT NOT NULL REFERENCES sessions(path) ON DELETE CASCADE,
    line INTEGER NOT NULL, stamp TEXT NOT NULL, phrase TEXT NOT NULL
);
CREATE INDEX deliveries_session ON rule_deliveries(session);
CREATE INDEX reads_session ON guidance_reads(session);
CREATE INDEX edits_session ON guidance_edits(session);
CREATE INDEX corrections_session ON corrections(session);
PRAGMA user_version = 1;
"""


def cache_db(project, root):
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    key = hashlib.sha256(f"{project}\n{root}".encode()).hexdigest()[:16]
    return cache / "omp-guidance" / f"{project.name}-{key}.sqlite"


def index_db_path(path, roots):
    path = path.expanduser().absolute()
    resolved = path.resolve()
    if any(
        any(candidate.is_relative_to(root) for root in roots)
        or any((parent / ".git").exists() for parent in candidate.parents)
        for candidate in (path, resolved)
    ):
        msg = "the session database must be outside all repositories and project worktrees"
        raise ValueError(msg)
    return resolved


def open_index(path):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        info = path.stat()
        if (
            not path.is_file()
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            msg = "the session database must be a private, owner-only file"
            raise ValueError(msg) from None
    else:
        os.close(fd)
    return contextlib.closing(sqlite3.connect(path))


def agent_directory():
    return Path(
        os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".omp/agent"
    ).expanduser()


def absolute_guidance_path(cwd, path):
    return cwd / Path(path).expanduser()


def guidance_identity(path, user_agent):
    if path.name == "RULES.md" and path.parent == user_agent:
        return "rule", "RULES"
    if path.name == "RULES.md" and path.parent.name == ".omp":
        return "rule", "RULES@project"
    if path.parent.name == "rules" and path.suffix in {".md", ".mdc"}:
        return "rule", path.stem
    if path.name == "SKILL.md":
        return "skill", path.parent.name
    return "file", str(path.resolve())


def observed_read(target, source, cwd, user_agent):
    if target.startswith("rule://"):
        return "rule", target.removeprefix("rule://"), target
    if target.startswith("skill://"):
        tail = target.removeprefix("skill://")
        if source in {"invoked", "autoload", "body"}:
            name = tail.removesuffix("/SKILL.md")
        else:
            name = tail.removesuffix("/SKILL.md").split("/", 1)[0]
        return "skill", name, target
    path = absolute_guidance_path(cwd, target)
    return *guidance_identity(path, user_agent), str(path.resolve())


def store_observations(db, transcript, rows, cwd, user_agent):
    for row in rows:
        kind, data = row["kind"], row["data"]
        at = (str(transcript), row["line"], stamp_key(row["stamp"]))
        if kind == "RULE":
            mode = data["mode"] if data["mode"] != "unknown" else None
            db.executemany(
                "INSERT INTO rule_deliveries VALUES (?, ?, ?, ?, ?, ?)",
                (
                    (*at, name, mode, None if mode is None else mode == "interrupt")
                    for name in data["rules"]
                ),
            )
        elif kind == "LOAD" and data["outcome"] == "ok" and data["sub"] != "listing":
            source = data["sub"]
            db.executemany(
                "INSERT INTO guidance_reads VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    (*at, *observed_read(target, source, cwd, user_agent), source)
                    for target in data["targets"]
                ),
            )
        elif kind == "EDIT" and data.get("outcome") == "ok":
            db.executemany(
                "INSERT INTO guidance_edits VALUES (?, ?, ?, ?, ?)",
                (
                    (
                        *at,
                        str(absolute_guidance_path(cwd, path).resolve()),
                        data["tool"],
                    )
                    for path in data.get("paths", ())
                ),
            )
        elif kind == "USER":
            value = WRAPPER.sub(" ", row["text"]).strip()
            if CORRECTION.search(value):
                phrase = " ".join(value.splitlines()[0].casefold().split()).rstrip(
                    ".!?"
                )[:160]
                db.execute("INSERT INTO corrections VALUES (?, ?, ?, ?)", (*at, phrase))


def index_settings(db, settings):
    (version,) = db.execute("PRAGMA user_version").fetchone()
    if (
        version == 0
        and not db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
    ):
        # executescript would commit the lock before running the schema.
        for sql in INDEX_SCHEMA.strip().split(";"):
            if sql.strip():
                db.execute(sql)
    elif version != 1:
        msg = "not a supported session index database"
        raise ValueError(msg)
    previous = db.execute("SELECT * FROM index_info").fetchone()
    if previous and previous[:2] != settings[:2]:
        msg = "database belongs to another project or session root; choose another --db"
        raise ValueError(msg)
    if previous == settings:
        return True
    db.execute("DELETE FROM index_info")
    db.execute("INSERT INTO index_info VALUES (?, ?, ?, ?)", settings)
    return False


def refresh_index(db, root, roots, window, *, same_window):
    user_agent = agent_directory().absolute()
    cached = {
        Path(file): (mtime, cwd, started)
        for file, mtime, cwd, started in db.execute(
            "SELECT path, mtime_ns, cwd, started FROM sessions"
        )
    }

    def file_header(transcript, mtime):
        if (known := cached.get(transcript)) and known[0] == mtime:
            return {"cwd": known[1], "timestamp": known[2]}
        return header(transcript)

    scanned = {}

    def main_header(transcript):
        mtime = transcript.stat().st_mtime_ns
        head = file_header(transcript, mtime)
        scanned[transcript] = mtime, head
        return head

    refreshed = unchanged = 0
    for main, main_recent, children in candidates(
        root, roots, (), window, get_header=main_header
    ):
        main_mtime, main_head = scanned.pop(main)
        for transcript in ([main] if main_recent else []) + children:
            mtime = main_mtime if transcript == main else transcript.stat().st_mtime_ns
            known = cached.get(transcript)
            if same_window and known and known[0] == mtime:
                unchanged += 1
            else:
                head = (
                    main_head if transcript == main else file_header(transcript, mtime)
                )
                cwd = Path(head.get("cwd") or main_head["cwd"])
                parent = str(main) if transcript != main else None
                db.execute("DELETE FROM sessions WHERE path = ?", (str(transcript),))
                db.execute(
                    "INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
                    (str(transcript), parent, str(cwd), head.get("timestamp"), mtime),
                )
                rows, _ = events(
                    transcript,
                    transcript.stem if parent else "main",
                    window,
                    index=True,
                )
                store_observations(db, transcript, rows, cwd, user_agent)
                refreshed += 1
            cached.pop(transcript, None)
    db.executemany(
        "DELETE FROM sessions WHERE path = ?", ((str(file),) for file in cached)
    )
    return refreshed, unchanged


def index_sessions(args, project, root, roots):
    since, until = args.since or OPEN_START, args.until or OPEN_END
    if since >= until:
        msg = "--since must be earlier than --until"
        raise ValueError(msg)
    path = index_db_path(args.db or cache_db(project, root), roots)
    window = _ReviewWindow(
        since, until, "index", live=not os.environ.get("GUIDANCE_SESSIONS")
    )

    with open_index(path) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        with db:
            same_window = index_settings(db, (str(project), str(root), since, until))
            refreshed, unchanged = refresh_index(
                db, root, roots, window, same_window=same_window
            )
    print(f"{refreshed} refreshed, {unchanged} unchanged: {path}")


def native_inventory(project):
    user_agent = agent_directory().absolute()
    found = {}
    for base in (project / ".omp", user_agent, project):
        paths = [
            base / name
            for name in (
                "AGENTS.md",
                "CLAUDE.md",
                "RULES.md",
                "WATCHDOG.md",
                "WATCHDOG.yml",
                "WATCHDOG.yaml",
            )
        ]
        if base != project:
            paths.extend((base / "rules").glob("*.md"))
            paths.extend((base / "rules").glob("*.mdc"))
            paths.extend((base / "skills").glob("*/SKILL.md"))
            for directory in ("commands", "agents", "extensions"):
                paths.extend((base / directory).glob("*.md"))
        for path in paths:
            if path.is_file():
                found.setdefault(guidance_identity(path, user_agent), path)
    return found


def correction_reference(transcript, parent, line):
    session = Path(parent or transcript).stem
    _, _, session_id = session.partition("_")
    actor = f"/{Path(transcript).stem}" if parent else ""
    return f"{session_id or session}{actor}:L{line}"


def report_corrections(db, since, *, phrases):
    print(
        "\nRepeated corrections (heuristic; up to 3 transcript references per group):"
    )
    for phrase, count in db.execute(
        """
        SELECT phrase, count(*) AS frequency FROM corrections WHERE stamp >= ?
        GROUP BY phrase HAVING frequency > 1 ORDER BY frequency DESC, phrase LIMIT 10
        """,
        (since,),
    ):
        references = ", ".join(
            correction_reference(*row)
            for row in db.execute(
                """
                SELECT c.session, s.parent, c.line FROM corrections c
                JOIN sessions s ON s.path = c.session
                WHERE c.phrase = ? AND c.stamp >= ?
                ORDER BY c.session, c.line LIMIT 3
                """,
                (phrase, since),
            )
        )
        excerpt = f"{json.dumps(phrase)} | " if phrases else ""
        print(f"{count} | {excerpt}{references}")


def report_sessions(args):
    path = index_db_path(args.db or cache_db(Path.cwd(), session_root(None)), ())
    with contextlib.closing(
        sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    ) as db:
        row = db.execute("SELECT project, since, until FROM index_info").fetchone()
        if row is None:
            msg = "the session index is empty; run index first"
            raise ValueError(msg)
        directory, indexed_since, until = row
        since = max(indexed_since, args.since or OPEN_START)
        inventory = native_inventory(Path(directory))
        observed = {
            (kind, name): (deliveries, reads, seen[:10])
            for kind, name, deliveries, reads, seen in db.execute(
                """
                WITH activity AS (
                    SELECT 'rule' AS kind, name, stamp, 1 AS delivered FROM rule_deliveries
                    UNION ALL
                    SELECT kind, name, stamp, source IN ('invoked', 'autoload') FROM guidance_reads
                )
                SELECT kind, name, sum(delivered AND stamp >= ?),
                       sum(NOT delivered AND stamp >= ?), max(stamp)
                FROM activity GROUP BY kind, name
                """,
                (since, since),
            )
        }
        lower = since if since != OPEN_START else "start of history"
        upper = until if until != OPEN_END else "end of indexed history"
        print(f"Project: {directory}\nWindow: [{lower}, {upper}) UTC")
        print("\nkind | name | deliveries | reads | last seen (indexed)")
        unused = []
        for key in sorted(inventory.keys() | observed.keys()):
            deliveries, reads, seen = observed.get(key, (0, 0, "-"))
            print(f"{key[0]} | {key[1]} | {deliveries} | {reads} | {seen}")
            if not (deliveries or reads) and key in inventory:
                unused.append(inventory[key])
        print(
            "\nNo observed delivery or read in window (native files; automatic context is not measured):"
        )
        for file in unused:
            print(file)
        if not unused:
            print("(none)")
        report_corrections(db, since, phrases=args.phrases)


def add_window(parser, *, since_required=False):
    parser.add_argument(
        "--project",
        type=Path,
        action="append",
        help="project directory, repeatable; needs --since",
    )
    parser.add_argument(
        "--since",
        type=timestamp,
        required=since_required,
        help="UTC window start: YYYY-MM-DD or ISO timestamp",
    )
    parser.add_argument(
        "--until", type=timestamp, help="UTC exclusive window end (default: now)"
    )
    parser.add_argument(
        "--sessions",
        type=Path,
        help="session root (default: GUIDANCE_SESSIONS or agent sessions)",
    )


def _session_parser():
    parser = argparse.ArgumentParser(
        description=__doc__, epilog="Without a subcommand, runs digest."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    digest_parser = commands.add_parser(
        "digest", help="write Markdown digests, full events and an index"
    )
    add_window(digest_parser)
    digest_parser.add_argument(
        "--match", help="keep sessions with matching full event text (regex)"
    )
    digest_parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="omit transcript path glob, repeatable",
    )
    digest_parser.add_argument(
        "--out", type=Path, help="new/empty directory (default: private temp directory)"
    )
    record_parser = commands.add_parser(
        "record", help="record a completed, unfiltered review window"
    )
    record_parser.add_argument(
        "directory", type=Path, metavar="DIR", help="digest output directory"
    )
    cases_parser = commands.add_parser(
        "cases", help="extract matcher-visible edits and writes as rule cases"
    )
    add_window(cases_parser, since_required=True)
    cases_parser.add_argument(
        "--path",
        action="append",
        default=[],
        metavar="GLOB",
        help="keep files matching this project- or worktree-relative glob (** allowed), repeatable",
    )
    cases_parser.add_argument(
        "--delivered",
        action="append",
        default=[],
        metavar="RULE",
        help="keep only edits that delivered this rule live, repeatable",
    )
    cases_parser.add_argument(
        "--out", type=Path, required=True, metavar="FILE", help="rule cases JSON file"
    )
    index_parser = commands.add_parser(
        "index", help="build or refresh a private SQLite session index"
    )
    index_parser.add_argument(
        "--project",
        type=Path,
        required=True,
        help="project (includes linked worktrees)",
    )
    index_parser.add_argument(
        "--since", type=timestamp, help="UTC inclusive start (default: all history)"
    )
    index_parser.add_argument(
        "--until", type=timestamp, help="UTC exclusive end (default: no limit)"
    )
    report_parser = commands.add_parser(
        "report", help="report indexed guidance activity and repeated corrections"
    )
    report_parser.add_argument(
        "--since",
        type=timestamp,
        help="UTC inclusive start (default: entire index window)",
    )
    report_parser.add_argument(
        "--phrases", action="store_true", help="include private correction excerpts"
    )
    for subparser in (index_parser, report_parser):
        subparser.add_argument(
            "--db",
            type=Path,
            help="owner-only SQLite file outside any repo (default: project index under $XDG_CACHE_HOME/omp-guidance or ~/.cache/omp-guidance)",
        )
    return parser


def _review_projects(args, parser):
    if args.project and not args.since:
        parser.error("--project needs --since")
    projects = [path.expanduser().resolve() for path in args.project or [Path.cwd()]]
    for project in projects:
        if not project.is_dir():
            parser.error(f"not a directory: {project}")
    return projects


def _review_window(since, until, project, root, now):
    if since is not None:
        return _ReviewWindow(since, until, "--since")
    if previous := checkpoint(checkpoint_path(project, root)):
        return _ReviewWindow(previous["until"], until, "end of the recorded review")
    return _ReviewWindow(
        timestamp((now - timedelta(days=14)).isoformat()),
        until,
        "no recorded review: last 14 days",
    )


def main():
    parser = _session_parser()
    argv = sys.argv[1:]
    if not argv or argv[0] not in {
        "digest",
        "record",
        "cases",
        "index",
        "report",
        "-h",
        "--help",
    }:
        argv = ["digest", *argv]
    args = parser.parse_args(argv)
    try:
        if args.command == "record":
            record(args.directory)
            return
        if args.command == "index":
            project = args.project.expanduser().resolve()
            if not project.is_dir():
                parser.error(f"not a directory: {project}")
            index_sessions(args, project, session_root(None), project_roots(project))
            return
        if args.command == "report":
            report_sessions(args)
            return
        projects = _review_projects(args, parser)
        now = datetime.now(UTC)
        until = args.until or timestamp(now.isoformat())
        root = session_root(args.sessions)
        window = _review_window(args.since, until, projects[0], root, now)
        if window.since > window.until:
            parser.error("--since must not be later than --until")
        roots = {
            checkout for project in projects for checkout in project_roots(project)
        }
        if args.command == "cases":
            cases(args, root, roots, window)
        else:
            if args.match is not None:
                args.match = re.compile(args.match)
            digest(args, root, projects, roots, window)
    except (OSError, ValueError, re.error, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
