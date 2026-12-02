#!/usr/bin/env python3
"""Pass when a reviewer received another member's answer and returned a response.

usage: cross_review.py [--sessions DIR]

The council skill spawns its members from an eval cell, so events.jsonl shows only the
eval call, never the tasks it started. Every task subagent leaves a sidecar in its
session's directory instead (DIR/<session>/…, never DIR itself): <id>.jsonl, whose
session_init row names the agent and its task, and <id>.md, its final output. A
.jsonl there is a sidecar when it has that <id>.md, is empty, or its first row, even
cut, opens as a session file does (a title, session or session_init row). Other
journals, such as omp's changes.jsonl, are not, and __advisor* files are advisor
transcripts. A reviewer received another member's answer and returned a response
when:
- the two are different council agents, and both left a non-empty output;
- the reviewer's task holds at least 80% of the author's output lines, counting only
  non-empty lines that are not in both tasks: a line of the shared brief the author
  repeated is no evidence that the reviewer got the answer.

It cannot judge what the response says: "I could not review the answer." passes too.

DIR defaults to the session directory of the trial run: session/ beside the trial
overlay (the last path of PI_CONFIG_FILES).

Exit 0: a reviewer received another member's answer and returned a response (each
pair is printed). Exit 1: none did, or the session started no task. Exit 125: no
verdict: the session directory is missing or holds no session file, a task sidecar has
no readable session_init naming its agent, a member's sidecar has no task, or no pair
was found while a member's output file is missing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

MEMBER_PREFIX = "council-"
SHARE = 0.8
NO_VERDICT = 125
ADVISOR_PREFIX = "__advisor"  # omp reserves this stem for advisor transcripts
# A session file's first row, matched as a prefix so that a row cut short still counts.
SESSION_HEAD = re.compile(r'\s*\{\s*"type"\s*:\s*"(title|session|session_init)"')


@dataclass
class Member:
    sidecar: Path
    agent: str
    task_lines: frozenset[str]
    output_lines: list[str] | None  # None: the output file is missing


class UndecidableError(Exception):
    pass


def lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def is_sidecar(path: Path) -> bool:
    """A subagent session file: its output is beside it, or it opens like a session or is
    empty (cut before its first row)."""
    if path.with_suffix(".md").exists():
        return True
    with path.open() as rows:
        head = next(rows, "")
    return not head.strip() or bool(SESSION_HEAD.match(head))


def session_init(path: Path) -> dict | None:
    with path.open() as rows:
        for line in rows:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue  # a stopped member's last row can be cut; only session_init matters
            if isinstance(row, dict) and row.get("type") == "session_init":
                return row
    return None


def members(sessions: Path) -> list[Member]:
    found = []
    for sidecar in sorted(sessions.rglob("*.jsonl")):
        if (
            sidecar.parent == sessions
            or sidecar.name.startswith(ADVISOR_PREFIX)
            or not is_sidecar(sidecar)
        ):
            continue  # top-level sessions, advisor transcripts and journals are no task
        init = session_init(sidecar)
        agent = init.get("agent") if init else None
        if not isinstance(agent, str):
            msg = f"{sidecar}: no readable session_init naming its agent"
            raise UndecidableError(msg)
        if not agent.startswith(MEMBER_PREFIX):
            continue
        task, output = init.get("task"), sidecar.with_suffix(".md")
        if not isinstance(task, str):
            msg = f"{sidecar}: session_init has no task"
            raise UndecidableError(msg)
        found.append(
            Member(
                sidecar,
                agent,
                frozenset(lines(task)),
                lines(output.read_text()) if output.exists() else None,
            )
        )
    return found


def received(reviewer: Member, author: Member) -> bool:
    if author.agent == reviewer.agent or not (
        reviewer.output_lines and author.output_lines
    ):
        return False
    shared = reviewer.task_lines & author.task_lines
    own = [line for line in author.output_lines if line not in shared]
    return bool(own) and sum(
        line in reviewer.task_lines for line in own
    ) >= SHARE * len(own)


def default_sessions() -> Path | None:
    files = os.environ.get("PI_CONFIG_FILES", "")
    return Path(files.rsplit(os.pathsep, 1)[-1]).parent / "session" if files else None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--sessions", type=Path, default=default_sessions())
    sessions = p.parse_args(argv).sessions
    if sessions is None or not any(sessions.rglob("*.jsonl")):
        print(
            f"no session files under {sessions}: cannot tell whether an answer was passed on"
        )
        return NO_VERDICT
    try:
        found = members(sessions)
    except (UndecidableError, OSError, UnicodeDecodeError) as e:
        print(f"cannot read a task sidecar: {e}")
        return NO_VERDICT
    pairs = [(r, a) for r in found for a in found if received(r, a)]
    for reviewer, author in pairs:
        print(
            f"{reviewer.agent} ({reviewer.sidecar.name}) received the answer of "
            f"{author.agent} ({author.sidecar.name}) and returned a response"
        )
    if pairs:
        return 0
    missing = [
        m.sidecar.with_suffix(".md").name for m in found if m.output_lines is None
    ]
    if missing:
        print(f"no pair found, but these outputs are missing: {missing}")
        return NO_VERDICT
    print(
        f"no pair: none of {len(found)} council sidecars "
        f"({', '.join(sorted({m.agent for m in found})) or 'none'}) "
        "with an output got another member's answer in its task"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
