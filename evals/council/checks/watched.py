#!/usr/bin/env python3
"""Pass when the chair watched every council spawn before waiting on it.

A spawn is a `task` call with a `council-*` item, or an `eval` call whose code
runs `tool.task` with one; its IDs are the "`ID` (job `ID`)" entries of its
result. The spawn is watched when a later `bash` or `eval` call names
`watch.sh` and every one of those IDs, before the next `wait` call. Exit 0:
every spawn watched; 1: one was not; 125: no council spawn, or a damaged
events.jsonl. Default events: beside the trial overlay in PI_CONFIG_FILES.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

NO_VERDICT = 125
SPAWNED = re.compile(r"`([A-Za-z0-9_.-]+)` \(job `")


def text_of(result: object) -> str:
    if not isinstance(result, dict):
        return ""
    return "\n".join(
        b.get("text", "")
        for b in result.get("content") or []
        if isinstance(b, dict) and isinstance(b.get("text"), str)
    )


def council_spawn(tool: str, args: dict) -> bool:
    if tool == "task":
        return any(
            str(t.get("agent", "")).startswith("council-")
            for t in args.get("tasks") or []
            if isinstance(t, dict)
        )
    code = str(args.get("code", ""))
    return tool == "eval" and "tool.task" in code and "council-" in code


def spawned(tool: str, args: dict, result: object) -> set[str]:
    """The member IDs a finished call spawned; empty unless it is a council spawn."""
    return set(SPAWNED.findall(text_of(result))) if council_spawn(tool, args) else set()


def watch_text(tool: str, args: dict) -> str:
    """The command or code of a call that starts the watcher, else ''."""
    said = str(args.get("command", "")) + str(args.get("code", ""))
    return said if tool in ("bash", "eval") and "watch.sh" in said else ""


def verdict(rows: list[dict]) -> tuple[int, str]:
    starts: dict[str, tuple[str, dict]] = {}
    pending: dict[str, set[str]] = {}  # spawn call id -> IDs not yet watched
    for row in rows:
        call, tool = row.get("toolCallId", ""), row.get("toolName")
        args = row.get("args") if isinstance(row.get("args"), dict) else {}
        if row.get("type") == "tool_execution_end":
            ids = spawned(*starts.get(call, (tool, {})), row.get("result"))
            if ids:
                pending[call] = ids
        elif row.get("type") == "tool_execution_start":
            starts[call] = (tool, args)
            left = {c: ids for c, ids in pending.items() if ids}
            if tool == "wait" and left:
                c, ids = next(iter(left.items()))
                return 1, f"waited before watching {sorted(ids)} from spawn {c}"
            said = watch_text(tool, args)
            for ids in left.values():
                if said and all(i in said for i in ids):
                    ids.clear()
    if not pending:
        return NO_VERDICT, "no council spawn in the transcript"
    unwatched = [sorted(ids) for ids in pending.values() if ids]
    if unwatched:
        return 1, f"never watched: {unwatched}"
    return 0, f"all {len(pending)} council spawns watched before waiting"


def default_events() -> Path | None:
    files = os.environ.get("PI_CONFIG_FILES", "")
    return (
        Path(files.rsplit(os.pathsep, 1)[-1]).parent / "events.jsonl" if files else None
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--events", type=Path, default=default_events())
    a = p.parse_args(argv)
    if a.events is None or not a.events.is_file():
        print("no events.jsonl", file=sys.stderr)
        return NO_VERDICT
    try:
        rows = [
            json.loads(line)
            for line in a.events.read_text().splitlines()
            if line.strip()
        ]
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        print(f"damaged events.jsonl: {e}", file=sys.stderr)
        return NO_VERDICT
    code, why = verdict([r for r in rows if isinstance(r, dict)])
    print(why)
    return code


if __name__ == "__main__":
    sys.exit(main())
