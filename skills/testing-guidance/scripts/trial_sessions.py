"""Read session events and aggregate trial metrics."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import TYPE_CHECKING

from common import dollars
from guidance import guidance_read

if TYPE_CHECKING:
    import re
    from collections.abc import Iterable, Iterator
    from pathlib import Path


def successful_read(
    message: dict, pending: dict[str, tuple[str, str]]
) -> tuple[str, str] | None:
    read = pending.pop(message.get("toolCallId"), None)
    return None if message.get("isError") else read


def assistant_model(message: dict) -> str | None:
    if message.get("provider") and message.get("model"):
        return f"{message['provider']}/{message['model']}"
    return None


def observed_models(runs: list[dict]) -> list[str]:
    return sorted(
        {model for run in runs for model in (run.get("models") or ("unknown",))}
    )


def has_one_known_model(models: list[str]) -> bool:
    return len(models) == 1 and models[0] != "unknown"


def metric_blocker(runs: list[dict]) -> str | None:
    if not runs or any(run["status"] != "done" for run in runs):
        return "not all planned runs finished"
    if any(run.get("exit_code") for run in runs):
        return "a session exited nonzero"
    if any(run.get("undecided") for run in runs):
        return "a check could not decide (exit 125 or a timeout)"
    models = observed_models(runs)
    if not has_one_known_model(models):
        return f"mixed/unknown models ({', '.join(models)})"
    return None


def json_events(lines: Iterable[str]) -> Iterator[dict]:
    for line in lines:
        try:
            yield json.loads(line)
        except json.JSONDecodeError:  # Partial writes and text diagnostics.
            continue


class SessionMetrics:
    def __init__(
        self,
        markers: re.Pattern[str] | None,
        by_path: tuple[re.Pattern[str], str] | None = None,
    ) -> None:
        self.markers = markers
        self.by_path = by_path
        self.tokens = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
        self.cost = Decimal(0)
        self.tools: dict[str, int] = {}
        self.loads: dict[str, set[str]] = {"skill": set(), "rule": set()}
        self.models: set[str] = set()
        self.final = ""
        self.users: list[str] = []
        self.touched = False

    def record_session(self, file: Path, *, main: bool) -> None:
        pending: dict[str, tuple[str, str]] = {}
        for entry in json_events(file.read_text().splitlines()):
            event_type = entry.get("type")
            if event_type == "model_usage":
                self.cost += dollars(
                    ((entry.get("usage") or {}).get("cost") or {}).get("total") or 0
                )
                continue
            if event_type != "message":
                continue
            message = entry.get("message")
            if not isinstance(message, dict):
                continue
            raw = message.get("content")
            content = raw if isinstance(raw, list) else []
            role = message.get("role")
            if role == "assistant":
                self.record_assistant(message, content, pending, main=main)
            elif main:
                if role == "user":
                    self.users.append(
                        "".join(
                            c.get("text", "") for c in content if c.get("type") == "text"
                        )
                    )
                elif role == "toolResult" and (read := successful_read(message, pending)):
                    scheme, loaded = read
                    self.loads[scheme].add(loaded)

    def record_assistant(
        self, message: dict, content: list[dict], pending: dict, *, main: bool
    ) -> None:
        usage = message.get("usage") or {}
        for key in self.tokens:
            self.tokens[key] += int(usage.get(key) or 0)
        self.cost += dollars((usage.get("cost") or {}).get("total") or 0)
        has_calls = False
        for call in content:
            if call.get("type") != "toolCall":
                continue
            has_calls = True
            tool = call.get("name", "?")
            self.tools[tool] = self.tools.get(tool, 0) + 1
            if read := guidance_read(call, self.by_path):
                pending[call["id"]] = read
            if self.markers is not None and self.markers.search(
                json.dumps(call.get("arguments") or {})
            ):
                self.touched = True
        if main:
            if model := assistant_model(message):
                self.models.add(model)
            text = "\n".join(
                c.get("text", "") for c in content if c.get("type") == "text"
            ).strip()
            if text and not has_calls:
                self.final = text


def session_metrics(
    session_dir: Path,
    prompt: str,
    markers: re.Pattern[str] | None = None,
    turn: int = 0,
    by_path: tuple[re.Pattern[str], str] | None = None,
) -> dict:
    """Cost, tokens, tool calls, successful guidance reads, models and the final answer.

    Cost covers every session file under the directory, subagents and side requests
    (model_usage) included. Models, the final answer, guidance reads and command expansion
    are from main sessions; expansion is judged on user message `turn` (0-based), the scored
    prompt after any prior_prompts. `touched_target` includes direct paths in any tool call.
    A guidance read is skill:// or rule://, or a read `by_path` matches (project_read).
    """
    metrics = SessionMetrics(markers, by_path)
    for file in sorted(session_dir.rglob("*.jsonl")):
        metrics.record_session(file, main=file.parent == session_dir)
    scored = metrics.users[turn] if turn < len(metrics.users) else None
    expanded = (
        prompt.startswith("/")
        and scored is not None
        and scored.strip() != prompt.strip()
    )
    return {
        "cost": metrics.cost,  # exact Decimal: charged as summed; JSON writers convert
        "models": sorted(metrics.models),
        "tokens": metrics.tokens,
        "tool_calls": metrics.tools,
        "loads": {
            "skills": sorted(metrics.loads["skill"]),
            "rules": sorted(metrics.loads["rule"]),
            "command_expanded": expanded,
        },
        "touched_target": metrics.touched,
        "final": metrics.final,
    }
