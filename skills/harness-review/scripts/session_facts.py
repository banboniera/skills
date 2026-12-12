"""Project journal entries onto a bounded vocabulary of observable metadata."""

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import PurePath

from session_sources import records, source_id

LARGE_RESULT = 16 * 1024
SAMPLES = 3
IDENTIFIER = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.:+-]{0,95}")
CORRECTION = re.compile(
    r"(?:^\s*(?:no\b|stop\b|wrong\b|actually\b)|\b(?:i (?:asked|said|told you|meant)|you (?:missed|forgot|ignored)|not what i|don't do that|do not do that)\b)",
    re.IGNORECASE | re.MULTILINE,
)
INVOKED = re.compile(r'^\[IMPORTANT: User invoked the "([^"]+)" skill')
AUTOLOAD = re.compile(r"^Skill: .+[/\\]([^/\\]+)[/\\]SKILL\.md$", re.MULTILINE)
CUSTOM_SIGNALS = {
    "tool-call-loop-redirect": "loop-redirect",
    "unexpected-stop-retry": "stop-retry",
    "provider-refusal": "provider-refusal",
}


def label(value):
    if (
        not isinstance(value, str)
        or not IDENTIFIER.fullmatch(value)
        or value.startswith(("sk-", "ghp_", "github_pat_"))
    ):
        return "?"
    return value


def mapping(value):
    return value if isinstance(value, dict) else {}


def items(value):
    return value if isinstance(value, list) else ()


def labels(value):
    return sorted({label(item) for item in items(value)})


def blocks(msg):
    return (block for block in items(msg.get("content")) if isinstance(block, dict))


def body(msg):
    content = msg.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(
        block["text"]
        for block in blocks(msg)
        if block.get("type") == "text" and isinstance(block.get("text"), str)
    )


def nbytes(value):
    return len(value) if value.isascii() else len(value.encode(errors="replace"))


def sample(row, ref):
    refs = row.setdefault("refs", [])
    if len(refs) < SAMPLES and ref not in refs:
        refs.append(ref)


def context(row):
    prompt = row.get("systemPrompt")
    text = (
        prompt
        if isinstance(prompt, str)
        else "\n".join(s for s in items(prompt) if isinstance(s, str))
    )
    listing = re.search(r"<skills>(.*?)</skills>", text, re.DOTALL)
    result = {"agent": label(row.get("agent"))}
    for key in (
        "readOnly",
        "restrictToolNames",
        "readSummarize",
        "perCallModel",
        "advisor",
    ):
        if isinstance(row.get(key), bool):
            result[key] = row[key]
    for key in ("modelRole", "perCallThinkingLevel"):
        if row.get(key):
            result[key] = label(row[key])
    for key, name in (
        ("tools", "tools"),
        ("mountedTools", "mounted"),
        ("skills", "skills"),
        ("hiddenSkills", "hidden_skills"),
    ):
        if key in row:
            result[name] = labels(row[key])
    if text:
        result["base_prompt_bytes"] = nbytes(text)
    if listing:
        result["listed_skills"] = labels(
            re.findall(r"^- ([^:\n]+):", listing[1], re.MULTILINE)
        )
    return result


def load_key(path, resolved=None):
    if path.startswith("rule://"):
        return "rule:" + label(path[7:])
    if path.startswith("skill://"):
        head = path[8:].removesuffix("/SKILL.md")
        if not head or re.search(r":-?\d|:raw|\?", head):
            return None
        if "/" in head and (
            not isinstance(resolved, str)
            or PurePath(resolved).name != "SKILL.md"
            or head.count("/") != 1
        ):
            return None
        return "skill:" + "/".join(label(part) for part in head.split("/"))
    if path.endswith("/SKILL.md"):
        return "skill:" + label(PurePath(path).parent.name)
    return None


def read_keys(path, msg):
    if not isinstance(path, str) or body(msg).startswith(
        ("[Skills]", "[Rules]", "Available skills:", "Available rules:")
    ):
        return
    paths = [part.strip() for part in path.split(";") if part.strip()]
    details = mapping(msg.get("details"))
    displayed = items(details.get("displayReadTargets"))
    links = items(details.get("displayReadTargetLinks"))
    notes = items(details.get("notes"))
    for target in paths:
        if any(
            isinstance(note, str) and note.startswith(f"Could not read {target}:")
            for note in notes
        ):
            continue
        if (
            len(paths) > 1
            and displayed != paths
            and not any(
                actual == target and link
                for actual, link in zip(displayed, links, strict=False)
            )
        ):
            continue
        resolved = details.get("resolvedPath") if len(paths) == 1 else None
        if key := load_key(target, resolved):
            yield key


def skill_prompt(msg):
    text = body(msg)
    if invoked := INVOKED.match(text):
        return label(invoked[1]), "invoked"
    if auto := AUTOLOAD.search(text):
        return label(auto[1]), "autoload"
    if msg.get("customType") == "skill-prompt" and (
        name := mapping(msg.get("details")).get("name")
    ):
        return label(name), "invoked" if msg.get(
            "attribution"
        ) == "user" else "autoload"
    return None


def failed(result):
    code = mapping(result.get("details")).get("exitCode", result.get("exitCode"))
    return (
        result.get("isError") is True
        or (type(code) is int and code != 0)
        or result.get("status") == "failed"
    )


def metric(row, key, value):
    if not (
        (type(value) is int or (type(value) is float and math.isfinite(value)))
        and value >= 0
    ):
        return
    data = row.setdefault(key, {"sum": 0, "observations": 0})
    data["sum"] += value
    data["observations"] += 1


def tool_stats():
    return {"calls": 0, "results": 0, "errors": 0, "max_text_bytes": 0}


class Evidence:
    def __init__(self):
        self.coverage = {
            "transcripts": 0,
            "workers": 0,
            "live_skipped": 0,
            "excluded": 0,
            "copies_skipped": 0,
            "gaps": Counter(),
        }
        self.tools = defaultdict(tool_stats)
        self.usage = defaultdict(dict)
        self.loads = defaultdict(dict)
        self.contexts = {}
        self.leads = {}
        self.seen = set()
        self.families = set()

    def report(self):
        rows = [
            {**row, "families": len(row["families"])} for row in self.leads.values()
        ]
        rows.sort(
            key=lambda row: (
                -row["families"],
                -row["count"],
                row["signal"],
                row["subject"],
            )
        )
        return {
            "coverage": {**self.coverage, "families": len(self.families)},
            "leads": rows,
            "tools": self.tools,
            "loads": self.loads,
            "usage": self.usage,
            "recorded_contexts": list(self.contexts.values()),
        }

    def load(self, key, via, ref):
        row = self.loads[key]
        row[via] = row.get(via, 0) + 1
        sample(row, ref)

    def capture_context(self, row, ref):
        info = context(row)
        entry = self.contexts.setdefault(json.dumps(info), info)
        sample(entry, ref)


class Transcript:
    """Track calls and retries per ancestry, but count each failed job only once."""

    def __init__(self, evidence, family):
        self.evidence = evidence
        self.family = family
        self.failed_jobs = set()
        self.state = {}
        self.stack = []
        self.ref = ""

    def remember(self, key, value):
        previous = self.state.get(key)
        self.stack[-1].append((key, previous))
        self.state[key] = value
        return previous

    def restore(self):
        for key, old in reversed(self.stack.pop()):
            if old is None:
                self.state.pop(key)
            else:
                self.state[key] = old

    def lead(self, signal, subject):
        row = self.evidence.leads.setdefault(
            (signal, subject),
            {"signal": signal, "subject": subject, "count": 0, "families": set()},
        )
        row["count"] += 1
        if self.family not in row["families"]:
            sample(row, self.ref)
            row["families"].add(self.family)

    def model(self, msg, purpose):
        model = label(msg.get("model"))
        if provider := msg.get("provider"):
            model = f"{label(provider)}/{model}"
        row = self.evidence.usage[model].setdefault(purpose, {"requests": 0})
        row["requests"] += 1
        sample(row, self.ref)
        usage = mapping(msg.get("usage"))
        for key in ("input", "output", "cacheRead", "cacheWrite", "totalTokens"):
            metric(row, key, usage.get(key))
        metric(row, "cost", mapping(usage.get("cost")).get("total"))
        metric(row, "duration_ms", msg.get("duration"))
        if msg.get("stopReason") == "error":
            self.lead("model-error", model)
        elif msg.get("stopReason") == "aborted":
            self.lead("aborted", model)

    def assistant(self, msg):
        self.remember("assistant", value=True)
        if self.ref:
            self.model(msg, "assistant")
        for block in blocks(msg):
            if block.get("type") != "toolCall":
                continue
            tool = label(block.get("name"))
            args = block.get("arguments")
            if isinstance(call_id := block.get("id"), str):
                self.remember(("call", call_id), (tool, mapping(args).get("path")))
            if not self.ref:
                continue
            self.evidence.tools[tool]["calls"] += 1
            key = hashlib.sha256(json.dumps(args, sort_keys=True).encode()).digest()
            if self.remember((self.state.get("turn"), tool, key), value=True):
                self.lead("repeat-call", tool)

    def result(self, msg):
        call_id = msg.get("toolCallId")
        call = self.state.get(("call", call_id)) if isinstance(call_id, str) else None
        if not call:
            self.evidence.coverage["gaps"]["unlinked_result"] += 1
        tool = label(msg.get("toolName")) if not call else call[0]
        stats = self.evidence.tools[tool]
        stats["results"] += 1
        size = nbytes(body(msg))
        if size > stats["max_text_bytes"]:
            stats["max_text_bytes"] = size
            stats["max_ref"] = self.ref
        if size >= LARGE_RESULT:
            self.lead("large-result", tool)
        if failed(msg):
            stats["errors"] += 1
            self.lead("tool-error", tool)
        elif tool == "read" and call and not msg.get("excludeFromContext"):
            for key in read_keys(call[1], msg):
                self.evidence.load(key, "read", self.ref)

    def job(self, result, tool):
        if not failed(result):
            return
        job = mapping(mapping(result.get("details")).get("async")).get(
            "jobId", result.get("jobId")
        )
        if isinstance(job, str):
            if job in self.failed_jobs:
                return
            self.failed_jobs.add(job)
        self.lead("job-error", label(tool))

    def custom(self, kind, row, msg):
        data = mapping(row.get("data"))
        if kind in CUSTOM_SIGNALS:
            self.lead(CUSTOM_SIGNALS[kind], "harness")
        elif kind == "tool_approval_resolved" and data.get("approved") is False:
            self.lead("approval-block", label(data.get("toolName")))
        elif kind == "job_result":
            self.job(mapping(data.get("result")), data.get("toolName"))
        elif kind == "async-result" or msg.get("toolName") == "wait":
            for job in items(mapping(msg.get("details")).get("jobs")):
                if isinstance(job, dict):
                    self.job(job, job.get("type"))

    def observe(self, row):
        kind = row["type"]
        msg = row if kind == "custom_message" else mapping(row.get("message"))
        role = msg.get("role")
        custom = row.get("customType") or msg.get("customType")
        if (
            role == "user"
            or kind in {"session_init", "reset_boundary"}
            or custom == "skill-prompt"
        ):
            self.remember("turn", row["id"])
        if role == "assistant":
            self.assistant(msg)
        if not self.ref:
            return
        if role == "toolResult":
            self.result(msg)
        if isinstance(custom, str) or msg.get("toolName") == "wait":
            self.custom(custom, row, msg)
        if (
            role == "user"
            and msg.get("attribution") in (None, "user")
            and self.state.get("assistant")
            and not msg.get("synthetic")
            and (msg.get("steering") or CORRECTION.search(body(msg)))
        ):
            self.lead("possible-correction", "user")
        if (
            not msg.get("excludeFromContext")
            and (
                role == "developer" or custom == "skill-prompt" or msg.get("synthetic")
            )
            and (skill := skill_prompt(msg))
        ):
            self.evidence.load("skill:" + skill[0], skill[1], self.ref)
        self.event(kind, row)

    def event(self, kind, row):
        if kind == "model_usage":
            self.model(row, label(row.get("purpose")))
        elif kind == "session_init":
            self.evidence.capture_context(row, self.ref)
        elif kind == "ttsr_injection":
            for rule in labels(row.get("injectedRules")):
                self.evidence.load("rule:" + rule, "injection", self.ref)
        elif kind in {"compaction", "reset_boundary", "branch_summary"}:
            self.lead(kind, "context")
        elif kind == "model_change" and row.get("fallback"):
            self.lead("model-fallback", label(row.get("modelId")))

    def visit(self, path, args, *, worker):
        coverage = self.evidence.coverage
        source = source_id(path)
        included = False
        for item in records(path, coverage["gaps"]):
            if item is None:
                self.restore()
                continue
            line, stamp, row = item
            self.stack.append([])
            self.ref = ""
            if args.since <= stamp < args.until:
                included = True
                key = (source if worker else self.family, stamp, row["id"])
                if key in self.evidence.seen:
                    coverage["copies_skipped"] += 1
                else:
                    self.evidence.seen.add(key)
                    self.ref = f"{source}:{line}"
            self.observe(row)
        if included:
            coverage["transcripts"] += 1
            coverage["workers"] += int(worker)
            self.evidence.families.add(self.family)
