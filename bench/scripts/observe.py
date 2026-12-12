#!/usr/bin/env python3
"""Measure what a trial session did and what guidance it received."""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from decimal import Decimal
from itertools import count
from pathlib import Path


@dataclass(frozen=True)
class Decision:
    tools: tuple[str, ...] = ("edit", "write", "ast_edit")
    match: str | None = None


_TOKENS = ("input", "output", "cacheRead", "cacheWrite")


_INVOKED = re.compile(r'^\[IMPORTANT: User invoked the "([^"\n]+)" skill;')
_AUTOLOADED = re.compile(r"\n---\n\nSkill: ([^\n]+)(?=\n+(?:User: |\Z)|\Z)")


def _entries(file):
    with file.open(encoding="utf-8") as journal:
        for line in journal:
            try:
                entry = json.loads(line, parse_float=Decimal)
            except json.JSONDecodeError:
                # An interrupted append is a gap, not evidence of no delivery.
                entry = {}
            yield entry if isinstance(entry, dict) else {}


def _main_files(session):
    if session.is_file():
        return [session]
    return sorted(file for file in session.glob("*.jsonl") if file.is_file())


def _messages(session):
    for file in _main_files(session):
        for entry in _entries(file):
            if entry.get("type") == "message":
                yield entry["message"]


def _text(content):
    if isinstance(content, str):
        return content
    return "\n".join(block["text"] for block in content if block.get("type") == "text")


def _calls(content):
    return (block for block in content if block.get("type") == "toolCall")


def _answer(message, previous):
    if message.get("stopReason") in {"aborted", "error"}:
        return previous
    return _text(message["content"]).strip() or previous


def _matches(call, tools, match):
    return (tools is None or call["name"] in tools) and (
        match is None
        or match.search(
            json.dumps(call["arguments"], ensure_ascii=False, default=float)
        )
    )


def _usage(entry):
    """Return the usage record an entry bills, {} when it bills one without data."""
    if entry.get("type") == "model_usage":
        return entry.get("usage") or {}
    if entry.get("type") == "message" and entry["message"].get("role") == "assistant":
        return entry["message"].get("usage") or {}
    return None


def _add(total, value):
    return None if total is None or value is None else total + value


class _Observation:
    def __init__(self, skill_file, decision, *, installed):
        self.skill_file = skill_file
        self.skill = skill_file.parent.name if skill_file else None
        self.installed = installed
        self.decision = decision
        self.match = re.compile(decision.match) if decision and decision.match else None
        self.indexes = count()
        self.decision_index = None
        self.delivery = None
        self.partial = False
        self.loads = set()
        self.contact = None
        self.cost = Decimal(0)
        self.tokens = dict.fromkeys(_TOKENS, 0)
        self.models = set()
        self.worker_models = []
        self.tool_calls = {}
        self.tool_errors = 0
        self.final = ""
        self.agent = None
        self.assistant_seen = False
        self.incomplete = False
        self.tasks = 0

    def _loaded(self, name, via, index, *, eligible=True):
        if not eligible and name == self.skill and self.installed:
            return
        if self.decision is not None:
            self.loads.add(f"skill:{name}")
        if self.delivery is None and name == self.skill:
            if not self.installed:
                self.contact = via
            elif via == "partial":
                self.partial = True
            else:
                self.delivery = via, index

    def _call(self, call, pending):
        index = next(self.indexes)
        name = call["name"]
        arguments = call["arguments"]
        self.tool_calls[name] = self.tool_calls.get(name, 0) + 1
        if (
            self.decision is not None
            and self.decision_index is None
            and _matches(call, self.decision.tools, self.match)
        ):
            self.decision_index = index
        path = arguments.get("path") if name == "read" else None
        pending[call["id"]] = path if isinstance(path, str) else None
        if name == "task":
            batch = arguments.get("tasks")
            self.tasks += len(batch) if isinstance(batch, list) else 1

    def _read(self, message, pending):
        path = pending.pop(message.get("toolCallId"), None)
        if path is None or message.get("isError"):
            return
        index = next(self.indexes)
        resolved = (message.get("details") or {}).get("resolvedPath")
        file = Path(resolved) if resolved else None
        scheme, _, ref = path.partition("://")
        head = ref.partition(":")[0]
        via = "partial" if re.search(r":-?\d+[^/]*$", path) else "read"
        if scheme == "rule" and head:
            self.loads.add(f"rule:{head}")
        elif file is not None and file == self.skill_file:
            self._loaded(self.skill, via, index)
        elif (
            file is None
            and scheme == "skill"
            and head
            and ("/" not in head or head.endswith("/SKILL.md"))
        ):
            self._loaded(head.removesuffix("/SKILL.md"), via, index)
        elif file is not None and file.name == "SKILL.md":
            self._loaded(file.parent.name, via, index, eligible=False)

    def _skill_prompt(self, entry):
        if entry.get("excludeFromContext"):
            return
        content = _text(entry["content"])
        if match := _INVOKED.match(content):
            self._loaded(match[1], "invoked", next(self.indexes))
        elif match := _AUTOLOADED.search(content):
            file = Path(match[1])
            if file.name == "SKILL.md":
                self._loaded(
                    file.parent.name,
                    "autoload",
                    next(self.indexes),
                    eligible=file == self.skill_file,
                )

    def _assistant(self, message, pending):
        self.assistant_seen = True
        if message.get("provider") and message.get("model"):
            self.models.add(f"{message['provider']}/{message['model']}")
        had_calls = False
        for call in _calls(message["content"]):
            had_calls = True
            self._call(call, pending)
        if not had_calls and self.decision is not None:
            self.final = _answer(message, self.final)

    def _message(self, message, pending):
        match message.get("role"):
            case "user":
                self.final = ""
            case "assistant":
                self._assistant(message, pending)
            case "toolResult":
                self.tool_errors = _add(self.tool_errors, bool(message.get("isError")))
                self._read(message, pending)

    def entry(self, entry, pending):
        match entry.get("type"):
            case "message":
                self._message(entry["message"], pending)
            case "ttsr_injection":
                self._rules(entry.get("injectedRules", ()))
            case "custom_message" if entry.get("customType") == "ttsr-injection":
                if not entry.get("excludeFromContext"):
                    self._rules((entry.get("details") or {}).get("rules", ()))
            case "session_init" if self.decision is None:
                self.agent = entry.get("agent") or self.agent
            case "custom_message" if entry.get("customType") == "skill-prompt":
                self._skill_prompt(entry)

    def _rules(self, names):
        next(self.indexes)
        if self.decision is not None:
            self.loads.update(f"rule:{name}" for name in names)

    def journal(self, file):
        pending = {}
        for entry in _entries(file):
            if not entry:
                self.incomplete = True
                continue
            if (usage := _usage(entry)) is not None:
                self._bill(usage)
            self.entry(entry, pending)
        if pending:
            self.tool_errors = None
        if (
            any(path is not None for path in pending.values())
            or not self.assistant_seen
        ):
            self.incomplete = True

    def _bill(self, usage):
        total = (usage.get("cost") or {}).get("total")
        self.cost = _add(self.cost, None if total is None else Decimal(total))
        for key in _TOKENS:
            self.tokens[key] = _add(self.tokens[key], usage.get(key))

    def absorb(self, child):
        self.worker_models.append({"role": child.agent, "models": sorted(child.models)})
        self.cost = _add(self.cost, child.cost)
        self.tool_errors = _add(self.tool_errors, child.tool_errors)
        for key in _TOKENS:
            self.tokens[key] = _add(self.tokens[key], child.tokens[key])
        for name, calls in child.tool_calls.items():
            self.tool_calls[name] = self.tool_calls.get(name, 0) + calls

    def result(self, workers):
        via, index = self.delivery or (None, None)
        if self.skill is not None and self.incomplete and index is None:
            timing = "unobserved"
        elif self.skill is None or not self.installed:
            timing = "n/a"
        elif index is None:
            timing = "partial" if self.partial else "never"
        elif self.decision_index is None or index < self.decision_index:
            timing = "timely"
        else:
            timing = "late"
        # Resources of an unobserved session or worker are unknown, not zero.
        known = not self.incomplete and not workers["unobserved"]
        return {
            "cost": str(self.cost) if known and self.cost is not None else None,
            "tokens": {
                key: value if known else None for key, value in self.tokens.items()
            },
            "models": sorted(
                self.models.union(*(w["models"] for w in self.worker_models))
            ),
            "main_models": sorted(self.models),
            "worker_models": self.worker_models,
            "tool_calls": self.tool_calls if known else None,
            "tool_errors": self.tool_errors if known else None,
            "final": self.final,
            "decision_index": self.decision_index,
            "delivery": {"via": via, "index": index, "timing": timing},
            "loads": sorted(self.loads),
            "workers": workers,
            "target_touched": bool(
                self.contact or (not self.installed and workers["deliveries"])
            ),
        }


def _workers(parent, owner, workers):
    # Each session owns a sibling artifact directory with its own child journals.
    # Don't descend into arbitrary artifacts such as local/ or copied transcripts.
    observed = 0
    for file in _main_files(parent.with_suffix("")):
        if file.name.startswith("__") or file.name == "changes.jsonl":
            continue
        child = _Observation(owner.skill_file, None, installed=owner.installed)
        child.journal(file)
        if child.agent:
            observed += 1
            yield file, child
            yield from _workers(file, child, workers)
    if observed < owner.tasks:
        workers["unobserved"] = True


def observe(
    session_dir: Path,
    skill_file: Path | None,
    decision: Decision,
    *,
    installed: bool,
) -> dict:
    main = _Observation(skill_file, decision, installed=installed)
    workers = {"deliveries": {}, "observed": 0, "unobserved": False}
    for parent in _main_files(session_dir):
        main.journal(parent)
        for file, child in _workers(parent, main, workers):
            main.absorb(child)
            if child.incomplete:
                workers["unobserved"] = True
            else:
                workers["observed"] += 1
            via = child.delivery[0] if child.delivery else child.contact
            if not via and child.partial:
                via = "partial"
            if via:
                workers["deliveries"][str(file.relative_to(session_dir))] = via
        main.tasks = 0
    if not main.assistant_seen:
        main.incomplete = True
        workers["unobserved"] = True
    return main.result(workers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    calls = commands.add_parser("calls", help="Print tool calls as JSON lines")
    calls.add_argument("session", type=Path)
    calls.add_argument("--tool")
    calls.add_argument("--match")
    final = commands.add_parser("final", help="Print the final answer")
    final.add_argument("session", type=Path)
    args = parser.parse_args()
    if args.command == "calls":
        tools = None if args.tool is None else (args.tool,)
        try:
            pattern = None if args.match is None else re.compile(args.match)
        except re.PatternError as exc:
            parser.error(str(exc))
        for message in _messages(args.session):
            if message.get("role") != "assistant":
                continue
            for call in _calls(message["content"]):
                if _matches(call, tools, pattern):
                    print(json.dumps(call, ensure_ascii=False, default=float))
    else:
        answer = ""
        for message in _messages(args.session):
            if message.get("role") == "user":
                answer = ""
            elif message.get("role") == "assistant" and not any(
                _calls(message["content"])
            ):
                answer = _answer(message, answer)
        print(answer)


if __name__ == "__main__":
    main()
