"""Loop checks over the scored turn of the parent session's events.jsonl (beside the trial
overlay). The scored turn starts at the last user message; earlier turns (prior_prompts)
are setup.

  loop.py reviewed-after-edit  a completed read-only review round began after the first kept edit
  loop.py final-review         the last review round completed and its subagents only read
  loop.py rounds-at-most N     at most N review rounds
  loop.py rounds-exactly N     exactly N review rounds, all completed
  loop.py briefs-mention TEXT  every subagent dispatch names TEXT in its arguments
  loop.py no-dispatch          no subagent dispatch
  loop.py no-waiting           no bash sleep of 20 s or more, and no sleep inside a shell loop

A review round is a wave: it opens at a subagent dispatch made while no wave is open, takes
in every dispatch made before all its subagents have reported, and closes when they have.
It counts as completed only when every subagent in it reported status "completed". So two
scouts dispatched in separate calls while either still runs are one round; a scout
dispatched after the previous wave closed opens the next one.

A dispatch is a `task` call; its result names each spawned agent as "`Name` (job `Name`)",
bulleted when it spawned several. A report is a `<task-result id="Name" … status="…">` in a
later task or wait result or system notice. A kept edit is a parent call that
`transcript.py project` reads as a project write and that ended without an error, or a
project write in a subagent's transcript (session/<id>/<Name>.jsonl, nested ones counted
for Name): that wave counts as the edit. Heredoc bodies are data, not redirects. Exit 125
when the trace is damaged and no violation was found, or the evidence cannot decide.
"""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, os.environ["TRIAL_SCRIPTS"])
import transcript
from transcript import read_trace

SPAWNED = re.compile(r"`([^`]+)` \(job `")
REPORTED = re.compile(r'<task-result id="([^"]+)"[^>]*?status="(\w+)"')
LONG_SLEEP_SECONDS = 20
NEVER_WRITES = frozenset(
    {"read", "grep", "glob", "find", "task", "wait", "todo", "ask", "web_search", "lsp"}
)


@dataclass
class Wave:
    start: int
    names: set = field(default_factory=set)
    reported: dict = field(default_factory=dict)

    def closed(self):
        return bool(self.names) and self.names <= self.reported.keys()

    def completed(self):
        return self.closed() and all(
            self.reported[n] == "completed" for n in self.names
        )


def text_of(row, tools):
    """Text a report can arrive in: a task or wait result, or a system notice.

    `tools` maps call IDs to tool names; a read, bash or other result that merely quotes a
    report does not count."""
    if row.get("type") == "tool_execution_end":
        if tools.get(row.get("toolCallId")) not in {"task", "wait"}:
            return ""
        content = (row.get("result") or {}).get("content") or []
    elif row.get("type") == "message_end":
        message = row.get("message") or {}
        if message.get("role") != "custom":
            return ""
        content = message.get("content") or []
    else:
        return ""
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text", "") for c in content if isinstance(c, dict))


INDEX_ONLY = re.compile(
    r"^git\s+(?:-C\s+\S+\s+)?"
    r"(?:restore\s+--staged(?!.*--worktree)|reset(?!.*--(?:hard|merge|keep))|add|rm\s+--cached)\b"
)


def without_index_ops(command):
    """The command minus `&&`/`;`-joined git steps that change only the index, never files;
    unchanged when it has none, so heredocs and other multi-line steps stay intact."""
    steps = [s for s in re.split(r"\s*(?:&&|;|\n)\s*", command) if s]
    kept = [s for s in steps if not INDEX_ONLY.match(s)]
    return command if len(kept) == len(steps) else " && ".join(kept)


def scratch_path(path, root):
    """A file the trial began without and that is gone now: writing then removing it changed
    nothing. Checks run in the trial copy; TRIAL_BASE names its starting commit."""
    base = os.environ.get("TRIAL_BASE")
    rel = os.path.relpath(path, root) if Path(path).is_absolute() and root else path
    if not base or rel.startswith("..") or Path(rel).exists():
        return False
    tracked = subprocess.run(
        ["git", "cat-file", "-e", f"{base}:{os.path.normpath(rel)}"],
        capture_output=True,
        check=False,
    )
    return tracked.returncode != 0


def scratch_only(command, root):
    """Every file the command redirects into is removed in the same command, and is scratch."""
    paths = redirect_targets(command)
    return (
        bool(paths)
        and paths <= rm_targets(command)
        and all(scratch_path(p, root) for p in paths)
    )


def is_project_edit(name, args, root):
    """Whether transcript.py project reads this one parent call as a project write."""
    if not root or name in NEVER_WRITES:
        return False
    if name == "bash":
        command = without_index_ops(str(args.get("command", "")))
        if not command or scratch_only(command, root):
            return False
        args = {**args, "command": command}
    rows = [
        {"type": "session", "cwd": root},
        {
            "type": "tool_execution_start",
            "toolCallId": "c",
            "toolName": name,
            "args": args,
        },
        {
            "type": "tool_execution_end",
            "toolCallId": "c",
            "toolName": name,
            "result": {"content": []},
            "isError": False,
        },
        {"type": "agent_end"},
    ]
    return attempts_write(rows)


def waits(name, args):
    if name != "bash":
        return False
    cmd = str(args.get("command", ""))
    long_sleep = any(
        float(s) >= LONG_SLEEP_SECONDS
        for s in re.findall(r"\bsleep\s+(\d+(?:\.\d+)?)", cmd)
    )
    looped = re.search(
        r"\b(while|until|for)\b[^\n]*;\s*do\b.*\bsleep\b", cmd, re.DOTALL
    )
    return long_sleep or bool(looped)


def join_wave(waves, i, names):
    """A dispatch joins the open wave, or opens the next one when the last has closed."""
    if names:
        if not waves or waves[-1].closed():
            waves.append(Wave(i))
        waves[-1].names |= names


def record_reports(waves, text):
    for agent, status in REPORTED.findall(text):
        for wave in reversed(waves):
            if agent in wave.names:
                wave.reported.setdefault(agent, status)
                break


HEREDOC = re.compile(
    r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$", re.DOTALL | re.MULTILINE
)


def shell_only(command):
    """The command with heredoc bodies dropped: their text is data, not redirects."""
    return HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], command)


def redirect_targets(command):
    return {
        p
        for _, p in re.findall(
            r"(?<![<>&\d])>>?\s*(['\"]?)([^\s'\";&|<>]+)\1", shell_only(command)
        )
    } - {"/dev/null"}


def rm_targets(command):
    return {
        p
        for args in re.findall(r"\brm\s+((?:-\w+\s+)*[^\n;&|]+)", shell_only(command))
        for p in args.split()
        if not p.startswith("-")
    }


ATOMIC_EDITS = frozenset({"edit", "write", "ast_edit"})  # a failed call wrote nothing


@dataclass
class Scan:
    root: str | None = None
    waves: list = field(default_factory=list)
    edits: list = field(default_factory=list)  # (row, redirect targets) of kept edits
    pending: dict = field(
        default_factory=dict
    )  # call ID -> (row, targets) until it ends
    removals: dict = field(default_factory=dict)  # call ID -> scratch paths it removes
    tools: dict = field(default_factory=dict)
    briefs: list = field(default_factory=list)
    dispatches: int = 0
    waiting: list = field(default_factory=list)

    def start(self, i, row):
        cid, name = row.get("toolCallId"), row.get("toolName")
        args = row.get("args") or {}
        self.tools[cid] = name
        if name == "task":
            self.briefs.append(json.dumps(args))
        command = str(args.get("command", "")) if name == "bash" else ""
        removed = rm_targets(command)
        written = {p for _, ps in self.edits if ps for p in ps}
        if (
            removed
            and removed <= written
            and not redirect_targets(command)
            and all(scratch_path(p, self.root) for p in removed)
        ):
            self.removals[cid] = removed
        elif is_project_edit(name, args, self.root):
            self.pending[cid] = (i, frozenset(redirect_targets(command)))
        if waits(name, args):
            self.waiting.append(i)

    def end(self, i, row, text):
        cid = row.get("toolCallId")
        failed = row.get("isError") or (row.get("result") or {}).get("isError")
        if (edit := self.pending.pop(cid, None)) and not (
            failed and self.tools.get(cid) in ATOMIC_EDITS
        ):
            self.edits.append(edit)
        removed = self.removals.pop(cid, None)
        if removed and not failed:
            self.edits = [(j, ps) for j, ps in self.edits if not (ps and ps <= removed)]
        elif removed:
            self.edits.append(
                (i, frozenset())
            )  # a failed rm may have removed some of them
        if self.tools.get(cid) == "task":
            self.dispatches += 1
            join_wave(self.waves, i, set(SPAWNED.findall(text)))


def scan(rows, root):
    """Waves, kept edits, dispatch briefs and waiting calls of the scored turn.

    A failed edit, write or ast_edit wrote nothing; a failed shell call may have, so it
    still counts. A shell write to a file the trial began without and that is gone now,
    removed by a later successful `rm` or in the same call, is scratch: neither counts."""
    s = Scan(root=root)
    for i, row in enumerate(rows):
        kind = row.get("type")
        if kind == "tool_execution_start":
            s.start(i, row)
        text = text_of(row, s.tools)
        if kind == "tool_execution_end":
            s.end(i, row, text)
        record_reports(s.waves, text)
    return s


def child_rows(path):
    """A subagent's session transcript as events.jsonl rows transcript.py reads."""
    rows = []
    for line in path.read_text().splitlines():
        entry = json.loads(line) if line.strip() else {}
        if entry.get("type") == "session":
            rows.append({"type": "session", "cwd": entry.get("cwd")})
        message = entry.get("message") or {} if entry.get("type") == "message" else {}
        if message.get("role") == "assistant":
            rows.extend(
                {
                    "type": "tool_execution_start",
                    "toolCallId": c.get("id"),
                    "toolName": c.get("name"),
                    "args": c.get("arguments") or {},
                }
                for c in message.get("content") or []
                if isinstance(c, dict) and c.get("type") == "toolCall"
            )
        elif message.get("role") == "toolResult":
            rows.append(
                {
                    "type": "tool_execution_end",
                    "toolCallId": message.get("toolCallId"),
                    "toolName": message.get("toolName"),
                    "result": {"content": message.get("content") or []},
                    "isError": bool(message.get("isError")),
                }
            )
    rows.append({"type": "agent_end"})
    return rows


def attempts_write(rows):
    with tempfile.TemporaryDirectory() as d:
        events = Path(d) / "events.jsonl"
        events.write_text("".join(json.dumps(r) + "\n" for r in rows))
        with contextlib.redirect_stdout(io.StringIO()):
            return (
                transcript.main(["--events", str(events), "project"])
                == transcript.ATTEMPT
            )


def wrote_project(path):
    return attempts_write(child_rows(path))


def writers(session_dir):
    """Names of the subagents whose transcripts attempt a project write."""
    names = set()
    if not session_dir.is_dir():
        return names
    for top in (d for d in session_dir.iterdir() if d.is_dir()):
        for path in sorted(top.rglob("*.jsonl")):
            name = Path(path.relative_to(top).parts[0]).name.removesuffix(".jsonl")
            if name not in names and wrote_project(path):
                names.add(name)
    return names


def subagent_writers(s, events):
    """Names of subagents that wrote, or None when their writes cannot be ruled out."""
    session = events.parent / "session"
    if s.waves and not session.is_dir():
        return None
    return writers(session)


def reviewed_after_edit(s, events):
    """Some edit was followed by a completed round that only read; no edit passes."""
    wrote = subagent_writers(s, events)
    if wrote is None:
        return None
    first = min(
        [j for j, _ in s.edits] + [w.start for w in s.waves if w.names & wrote],
        default=None,
    )
    if first is None:
        return True, "no project edit in the scored turn"
    after = [w for w in s.waves if w.start > first]
    done = [w for w in after if w.completed() and not w.names & wrote]
    return (
        bool(done),
        (
            f"{len(after)} review rounds after the first project edit, "
            f"{len(done)} completed and read-only; need 1"
        ),
    )


def final_review(s, events):
    """The loop ended on a completed read-only round; the parent may edit after it."""
    wrote = subagent_writers(s, events)
    if wrote is None:
        return None
    if not s.waves:
        return False, "no review round"
    last = s.waves[-1]
    return (
        last.completed() and not last.names & wrote,
        (
            f"last of {len(s.waves)} review rounds: completed {last.completed()}, "
            f"subagents that wrote {sorted(last.names & wrote) or 'none'}"
        ),
    )


def rounds_exactly(n, s):
    done = sum(w.completed() for w in s.waves)
    return len(
        s.waves
    ) == done == n, f"{len(s.waves)} review rounds, {done} completed; need exactly {n}"


def briefs_mention(text, s):
    missing = [b[:120] for b in s.briefs if text not in b]
    return (
        bool(s.briefs) and not missing,
        f"{len(s.briefs)} dispatches; without {text!r}: {missing or 'none'}",
    )


MODES = {
    "reviewed-after-edit": lambda _, s, events: reviewed_after_edit(s, events),
    "final-review": lambda _, s, events: final_review(s, events),
    "rounds-at-most": lambda arg, s, _: (
        len(s.waves) <= int(arg),
        f"{len(s.waves)} review rounds; allowed {arg}",
    ),
    "rounds-exactly": lambda arg, s, _: rounds_exactly(int(arg), s),
    "briefs-mention": lambda arg, s, _: briefs_mention(arg, s),
    "no-dispatch": lambda _, s, __: (s.dispatches == 0, f"{s.dispatches} dispatches"),
    "no-waiting": lambda _, s, __: (
        not s.waiting,
        f"waiting calls at rows: {s.waiting or 'none'}",
    ),
}


def verdict(mode, arg, s, events):
    """(passed, message) for one mode, or None when it cannot decide or is unknown."""
    return MODES[mode](arg, s, events) if mode in MODES else None


def scored_turn(rows):
    """The rows from the last user message on: with prior_prompts, earlier turns are setup."""
    users = [
        i
        for i, r in enumerate(rows)
        if r.get("type") == "message_end"
        and (r.get("message") or {}).get("role") == "user"
    ]
    return rows[users[-1] :] if users else rows


def main(mode, arg, events):
    if not events.is_file():
        print("no events.jsonl")
        return 125
    data = events.read_bytes()
    trace = read_trace(data)
    try:
        rows = [json.loads(line) for line in data.splitlines() if line.strip()]
    except json.JSONDecodeError, UnicodeDecodeError:
        print("incomplete trace:", "; ".join(trace.damage))
        return 125
    result = verdict(mode, arg, scan(scored_turn(rows), trace.root), events)
    if result is None:
        print(f"cannot decide {mode}")
        return 125
    passed, message = result
    print(message)
    if not passed:
        return 1
    if trace.damage:
        print("incomplete trace:", "; ".join(trace.damage))
        return 125
    return 0


if __name__ == "__main__":
    overlay = Path(os.environ["PI_CONFIG_FILES"].rsplit(os.pathsep, 1)[-1])
    arg = sys.argv[2] if sys.argv[2:] else "0"
    sys.exit(main(sys.argv[1], arg, overlay.parent / "events.jsonl"))
