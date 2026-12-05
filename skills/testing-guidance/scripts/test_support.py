"""Shared fixture and event builders for the trial tests."""

import json
import os
from pathlib import Path

import sandbox
import workspace


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def jsonl(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))


def assistant(content: list[dict], cost: float = 0.0, tokens: int = 0) -> dict:
    usage = {
        "input": tokens,
        "output": 0,
        "cacheRead": 0,
        "cacheWrite": 0,
        "totalTokens": tokens,
        "cost": {"total": cost},
    }
    return {
        "type": "message",
        "message": {"role": "assistant", "content": content, "usage": usage},
    }


def fixture_copy() -> Path:
    """A trial copy of an empty fixture, committed as run_one's preflight leaves it."""
    work = workspace.prepare_work({}, Path())
    workspace.setup_work(
        workspace.Box(sandbox.View(dict(os.environ), work)), {}, Path()
    )
    return work
