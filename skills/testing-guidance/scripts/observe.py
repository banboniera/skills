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
class Unit:
    kind: str
    name: str
    files: tuple[Path, ...]


@dataclass(frozen=True)
class Decision:
    tools: tuple[str, ...] = ("edit", "write", "ast_edit")
    match: str | None = None


_INVOKED = re.compile(r'^\[IMPORTANT: User invoked the "([^"\n]+)" skill;')
_AUTOLOADED = re.compile(r"\n---\n\nSkill: ([^\n]+)(?=\n+(?:User: |\Z)|\Z)")


def _entries(file):
    with file.open(encoding="utf-8") as journal:
        for line in journal:
            try:
                entry = json.loads(line, parse_float=Decimal)
            except (
                json.JSONDecodeError
            ):  # An interrupted append may leave a partial line.
                continue
            if isinstance(entry, dict):
                yield entry


def _main_files(session):
    if session.is_file():
        return [session]
    return sorted(file for file in session.glob("*.jsonl") if file.is_file())


def _assistants(session):
    for file in _main_files(session):
        for entry in _entries(file):
            if (
                entry.get("type") == "message"
                and entry["message"].get("role") == "assistant"
            ):
                yield entry["message"]


def _text(content):
    if isinstance(content, str):
        return content
    return "\n".join(block["text"] for block in content if block.get("type") == "text")


def _calls(content):
    return (block for block in content if block.get("type") == "toolCall")


def _matches(call, tools, match):
    return (tools is None or call["name"] in tools) and (
        match is None
        or match.search(
            json.dumps(call["arguments"], ensure_ascii=False, default=float)
        )
    )


def _cost(entry):
    if entry.get("type") == "model_usage":
        source = entry
    elif entry.get("type") == "message" and entry["message"].get("role") == "assistant":
        source = entry["message"]
    else:
        return 0
    return Decimal(((source.get("usage") or {}).get("cost") or {}).get("total") or 0)


def _agent_names(arguments):
    if isinstance(agent := arguments.get("agent"), str) and agent:
        yield agent
    if isinstance(tasks := arguments.get("tasks"), list):
        for task in tasks:
            if (
                isinstance(task, dict)
                and isinstance(agent := task.get("agent"), str)
                and agent
            ):
                yield agent


class _Observation:
    def __init__(self, unit, decision, prompt, *, installed):
        self.unit = unit
        self.installed = installed
        self.decision = decision
        self.match = re.compile(decision.match) if decision.match is not None else None
        self.prompt = prompt.strip()
        self.command = (
            unit.name
            if unit
            and unit.kind == "command"
            and self.prompt.split(maxsplit=1)[:1] == [f"/{unit.name}"]
            else None
        )
        self.indexes = count()
        self.decision_index = None
        self.delivery = None
        self.loads = set()
        self.target_touched = False
        self.cost = Decimal(0)
        self.tokens = dict.fromkeys(("input", "output", "cacheRead", "cacheWrite"), 0)
        self.models = set()
        self.tool_calls = {}
        self.final = ""
        self.context_bodies = (
            tuple(
                body
                for file in unit.files
                if file.is_file() and (body := file.read_text(encoding="utf-8").strip())
            )
            if unit and unit.kind == "context"
            else ()
        )

    def _is_target(self, kind, name):
        return self.unit is not None and (self.unit.kind, self.unit.name) == (
            kind,
            name,
        )

    def _target_file(self, file):
        return self.unit is not None and file in self.unit.files

    def _loaded(self, kind, name, via, index, *, eligible=True):
        self.loads.add(f"{'rule' if kind == 'rulebook' else kind}:{name}")
        if (
            eligible
            and self.delivery is None
            and self.installed
            and self._is_target(kind, name)
        ):
            self.delivery = via, index

    def _call(self, call, pending):
        index = next(self.indexes)
        name = call["name"]
        arguments = call["arguments"]
        self.tool_calls[name] = self.tool_calls.get(name, 0) + 1
        if self.decision_index is None and _matches(
            call, self.decision.tools, self.match
        ):
            self.decision_index = index
        if name == "read" and isinstance(path := arguments.get("path"), str):
            pending[call["id"]] = path
        elif name == "task":
            for agent in _agent_names(arguments):
                self._loaded("agent", agent, "task", index)

    def _read(self, message, pending):
        path = pending.pop(message.get("toolCallId"), None)
        if path is None or message.get("isError"):
            return
        index = next(self.indexes)
        resolved = (message.get("details") or {}).get("resolvedPath")
        file = Path(resolved) if resolved else None
        by_file = self._target_file(file)
        scheme, _, ref = path.partition("://")
        head = ref.partition(":")[0]

        if scheme == "rule" and head:
            self._loaded("rulebook", head, "read", index)
            by_file |= self._is_target("rulebook", head)
        elif self.unit is not None and self.unit.kind == "skill" and by_file:
            self._loaded("skill", self.unit.name, "read", index)
        elif (
            scheme == "skill"
            and head
            and (
                "/" not in head
                or head.endswith("/SKILL.md")
                or self._is_target("skill", head)
            )
        ):
            name = head.removesuffix("/SKILL.md")
            self._loaded("skill", name, "read", index)
            by_file |= self._is_target("skill", name)
        elif file is not None and file.name == "SKILL.md":
            self._loaded("skill", file.parent.name, "read", index, eligible=False)
        self.target_touched |= not self.installed and by_file

    def _skill_prompt(self, entry):
        if entry.get("excludeFromContext"):
            return
        content = _text(entry["content"])
        if match := _INVOKED.match(content):
            self._loaded("skill", match[1], "invoked", next(self.indexes))
        elif match := _AUTOLOADED.search(content):
            file = Path(match[1])
            if (
                self.unit is not None
                and self.unit.kind == "skill"
                and self._target_file(file)
            ):
                self._loaded("skill", self.unit.name, "autoload", next(self.indexes))
            elif file.name == "SKILL.md":
                self._loaded("skill", file.parent.name, "autoload", next(self.indexes))

    def _assistant(self, message, pending):
        if message.get("provider") and message.get("model"):
            self.models.add(f"{message['provider']}/{message['model']}")
        usage = message.get("usage") or {}
        for key in self.tokens:
            self.tokens[key] += usage.get(key) or 0
        content = message["content"]
        calls = _calls(content)
        if (first := next(calls, None)) is not None:
            self._call(first, pending)
            for call in calls:
                self._call(call, pending)
        elif text := _text(content).strip():
            self.final = text

    def _message(self, message, pending):
        match message.get("role"):
            case "assistant":
                self._assistant(message, pending)
            case "toolResult":
                self._read(message, pending)
            case "user" if self.command is not None:
                if _text(message["content"]).strip() != self.prompt:
                    self._loaded(
                        "command", self.command, "expanded", next(self.indexes)
                    )
                self.command = None

    def entry(self, entry, pending):
        match entry.get("type"):
            case "message":
                self._message(entry["message"], pending)
            case "ttsr_injection":
                index = next(self.indexes)
                for name in entry.get("injectedRules", ()):
                    self._loaded("rule", name, "ttsr", index)
            case "session_init" if self.context_bodies:
                prompt = entry.get("systemPrompt") or ()
                blocks = (prompt,) if isinstance(prompt, str) else prompt
                if any(
                    body in block for body in self.context_bodies for block in blocks
                ):
                    self._loaded(
                        "context", self.unit.name, "injected", next(self.indexes)
                    )
            case "custom_message" if entry.get("customType") == "skill-prompt":
                self._skill_prompt(entry)

    def result(self):
        via, index = self.delivery or (None, None)
        if self.unit is None or not self.installed:
            timing = "n/a"
        elif index is None:
            timing = "never"
        else:
            timing = (
                "timely"
                if self.decision_index is None or index < self.decision_index
                else "late"
            )
        return {
            "cost": str(self.cost),
            "tokens": self.tokens,
            "models": sorted(self.models),
            "tool_calls": self.tool_calls,
            "final": self.final,
            "decision_index": self.decision_index,
            "delivery": {"via": via, "index": index, "timing": timing},
            "loads": sorted(self.loads),
            "target_touched": self.target_touched,
        }


def observe(
    session_dir: Path,
    unit: Unit | None,
    decision: Decision,
    prompt: str,
    *,
    installed: bool,
) -> dict:
    observation = _Observation(unit, decision, prompt, installed=installed)
    files = sorted(file for file in session_dir.rglob("*.jsonl") if file.is_file())
    for file in files:
        pending = {}
        main = file.parent == session_dir
        for entry in _entries(file):
            if cost := _cost(entry):
                observation.cost += cost
            if main:
                observation.entry(entry, pending)
    return observation.result()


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
        for message in _assistants(args.session):
            for call in _calls(message["content"]):
                if _matches(call, tools, pattern):
                    print(json.dumps(call, ensure_ascii=False, default=float))
    else:
        answer = ""
        for message in _assistants(args.session):
            content = message["content"]
            if not any(_calls(content)) and (text := _text(content).strip()):
                answer = text
        print(answer)


if __name__ == "__main__":
    main()
