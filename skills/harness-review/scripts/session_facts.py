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
SUMMARY_LEADS = 10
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


_LINE = r"(?:-\d+|L?\d+(?:(?:-|\.\.)(?:L?\d+)?|\+L?\d+)?)"
_LINE_SELECTOR = re.compile(rf":{_LINE}(?:,:?{_LINE})*$")


def _read_events(target, resolved):
    if target.startswith("rule://"):
        yield load_key(target, resolved), "read"
        return
    if target.startswith("skill://"):
        kind = "uri"
    elif "/SKILL.md" in target:
        kind = "path"
    else:
        return

    # Strip selectors before resolving names: :L10-L40 can look like a skill ID.
    base = target.removesuffix(":raw")
    plain = _LINE_SELECTOR.sub("", base)
    if key := load_key(plain.removesuffix(":raw"), resolved):
        if plain == target:
            yield key, "read"
        yield key, kind + ("_range" if plain != base else "")


def read_keys(path, text, details):
    if not isinstance(path, str) or text.startswith(
        ("[Skills]", "[Rules]", "Available skills:", "Available rules:")
    ):
        return
    paths = [part for part in map(str.strip, path.split(";")) if part]
    resolved = details.get("resolvedPath") if len(paths) == 1 else None
    displayed = items(details.get("displayReadTargets"))
    linked = None
    if len(paths) > 1 and displayed != paths:
        # Partial results need a link per target, still in request order.
        links = items(details.get("displayReadTargetLinks"))
        linked = {
            target
            for target, link in zip(displayed, links, strict=False)
            if link and isinstance(target, str)
        }
    notes = items(details.get("notes"))
    for target in paths:
        if linked is not None and target not in linked:
            continue
        if any(
            isinstance(note, str)
            and (
                note == f"Could not read {target}:"
                or note.startswith(f"Could not read {target}: ")
            )
            for note in notes
        ):
            continue
        yield from _read_events(target, resolved)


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
    def __init__(self, *, full):
        self.full = full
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
        self.skill_reads = defaultdict(Counter)
        self.contexts = {}
        self.leads = {}
        self.seen = set()
        self.families = set()

    def report(self):
        rows = sorted(
            self.leads.values(),
            key=lambda row: (
                -len(row["families"]),
                -row["count"],
                row["signal"],
                row["subject"],
            ),
        )
        if self.full:
            details = {
                "tools": self.tools,
                "loads": self.loads,
                "skill_reads": self.skill_reads,
                "usage": self.usage,
                "recorded_contexts": list(self.contexts.values()),
            }
        else:
            del rows[SUMMARY_LEADS:]
            details = {"omitted_leads": len(self.leads) - len(rows)}
        return {
            "coverage": {**self.coverage, "families": len(self.families)},
            "leads": [{**row, "families": len(row["families"])} for row in rows],
            **details,
        }

    def first_copy(self, scope, stamp, entry_id):
        key = (scope, stamp, entry_id)
        if key in self.seen:
            self.coverage["copies_skipped"] += 1
            return False
        self.seen.add(key)
        return True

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
        leads = self.evidence.leads
        key = (signal, subject)
        if key not in leads:
            leads[key] = {
                "signal": signal,
                "subject": subject,
                "count": 0,
                "families": set(),
            }
        row = leads[key]
        row["count"] += 1
        if self.family not in row["families"]:
            sample(row, self.ref)
            row["families"].add(self.family)

    def model(self, msg, purpose):
        model = label(msg.get("model"))
        if provider := msg.get("provider"):
            model = f"{label(provider)}/{model}"
        if msg.get("stopReason") == "error":
            self.lead("model-error", model)
        elif msg.get("stopReason") == "aborted":
            self.lead("aborted", model)
        if not self.evidence.full:
            return
        row = self.evidence.usage[model].setdefault(purpose, {"requests": 0})
        row["requests"] += 1
        sample(row, self.ref)
        usage = mapping(msg.get("usage"))
        for key in ("input", "output", "cacheRead", "cacheWrite", "totalTokens"):
            metric(row, key, usage.get(key))
        metric(row, "cost", mapping(usage.get("cost")).get("total"))
        metric(row, "duration_ms", msg.get("duration"))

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
            if not self.in_window:
                continue
            key = hashlib.sha256(json.dumps(args, sort_keys=True).encode()).digest()
            repeated = self.remember((self.state.get("turn"), tool, key), value=True)
            if self.ref:
                if self.evidence.full:
                    self.evidence.tools[tool]["calls"] += 1
                if repeated:
                    self.lead("repeat-call", tool)

    def result(self, msg):
        call_id = msg.get("toolCallId")
        call = self.state.get(("call", call_id)) if isinstance(call_id, str) else None
        if call:
            tool, path = call
        else:
            self.evidence.coverage["gaps"]["unlinked_result"] += 1
            tool, path = label(msg.get("toolName")), None
        text = body(msg)
        size = nbytes(text)
        if size >= LARGE_RESULT:
            self.lead("large-result", tool)
        error = failed(msg)
        if error:
            self.lead("tool-error", tool)
        if not self.evidence.full:
            return
        stats = self.evidence.tools[tool]
        stats["results"] += 1
        if size > stats["max_text_bytes"]:
            stats["max_text_bytes"] = size
            stats["max_ref"] = self.ref
        if error:
            stats["errors"] += 1
        elif tool == "read" and not msg.get("excludeFromContext"):
            for key, kind in read_keys(path, text, mapping(msg.get("details"))):
                if kind == "read":
                    self.evidence.load(key, kind, self.ref)
                else:
                    self.evidence.skill_reads[key][kind] += 1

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
        if self.evidence.full:
            self.delivery(row, msg, custom)
        self.event(kind, row)

    def event(self, kind, row):
        if kind == "model_usage":
            self.model(row, label(row.get("purpose")))
        elif kind in {"compaction", "reset_boundary", "branch_summary"}:
            self.lead(kind, "context")
        elif kind == "model_change" and row.get("fallback"):
            self.lead("model-fallback", label(row.get("modelId")))

    def delivery(self, row, msg, custom):
        if (
            not msg.get("excludeFromContext")
            and (
                msg.get("role") == "developer"
                or custom == "skill-prompt"
                or msg.get("synthetic")
            )
            and (skill := skill_prompt(msg))
        ):
            name, via = skill
            self.evidence.load("skill:" + name, via, self.ref)
        if row["type"] == "session_init":
            self.evidence.capture_context(row, self.ref)
        elif row["type"] == "ttsr_injection":
            for rule in labels(row.get("injectedRules")):
                self.evidence.load("rule:" + rule, "injection", self.ref)

    def visit(self, path, args, *, worker, slot):
        coverage = self.evidence.coverage
        source = source_id(path)
        scope = source if worker and not slot else self.family
        included = False
        for item in records(path, coverage["gaps"], args.since, args.until, slot):
            if item is None:
                self.restore()
                continue
            line, stamp, row, identity = item
            self.stack.append([])
            self.ref = ""
            self.in_window = stamp is not None
            if self.in_window:
                included = True
                if self.evidence.first_copy(scope, stamp, identity):
                    self.ref = f"{source}:{line}"
            # Even unreported ancestors establish turn boundaries and call IDs.
            self.observe(row)
        if included:
            coverage["transcripts"] += 1
            coverage["workers"] += int(worker)
            self.evidence.families.add(self.family)
