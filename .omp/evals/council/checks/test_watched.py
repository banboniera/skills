"""Unit tests for watched.py: python3 -m unittest test_watched (from this directory)."""

import importlib.util
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("watched", HERE / "watched.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)

WATCH = 'source "$(realpath skill://council/scripts/watch.sh)"'


def call(n, tool, args, result=""):
    return [
        {
            "type": "tool_execution_start",
            "toolCallId": f"c{n}",
            "toolName": tool,
            "args": args,
        },
        {
            "type": "tool_execution_end",
            "toolCallId": f"c{n}",
            "toolName": tool,
            "result": {"content": [{"type": "text", "text": result}]},
        },
    ]


def answers(n=1):
    tasks = [
        {"agent": f"council-{m}", "task": "Answer the request."}
        for m in ("opus", "sol")
    ]
    spawned = "Spawned 2 background agents\n- `CouncilOpus` (job `CouncilOpus`)\n- `CouncilSol` (job `CouncilSol`)"
    return call(n, "task", {"context": "brief", "tasks": tasks}, spawned)


def reviews(n):
    code = 'tasks.append({"agent": m}) ... await tool.task({"context": BRIEF, "tasks": tasks})  # council-opus'
    printed = "{'text': 'Spawned 2 background agents\\n- `ReviewOpus` (job `ReviewOpus`)\\n- `ReviewSol` (job `ReviewSol`)'}"
    return call(n, "eval", {"language": "py", "code": code}, printed)


def bash(n, command):
    return call(n, "bash", {"command": command, "async": True})


def wait(n):
    return call(n, "wait", {})


class Watched(unittest.TestCase):
    def test_watcher_before_each_wait_passes(self):
        rows = answers(1) + bash(2, f"{WATCH} CouncilOpus CouncilSol") + wait(3)
        rows += reviews(4) + bash(5, f"{WATCH} ReviewOpus ReviewSol") + wait(6)
        self.assertEqual(checker.verdict(rows)[0], 0)

    def test_wait_before_watcher_fails(self):
        rows = answers(1) + wait(2) + bash(3, f"{WATCH} CouncilOpus CouncilSol")
        self.assertEqual(checker.verdict(rows)[0], 1)

    def test_watcher_missing_a_member_fails(self):
        rows = answers(1) + bash(2, f"{WATCH} CouncilOpus") + wait(3)
        self.assertEqual(checker.verdict(rows)[0], 1)

    def test_unwatched_review_round_fails(self):
        rows = (
            answers(1)
            + bash(2, f"{WATCH} CouncilOpus CouncilSol")
            + wait(3)
            + reviews(4)
            + wait(5)
        )
        self.assertEqual(checker.verdict(rows)[0], 1)

    def test_never_watched_without_waiting_fails(self):
        self.assertEqual(checker.verdict(answers(1))[0], 1)

    def test_other_subagents_need_no_watcher(self):
        rows = call(
            1, "task", {"tasks": [{"agent": "scout"}]}, "- `Scout` (job `Scout`)"
        ) + wait(2)
        self.assertEqual(checker.verdict(rows)[0], checker.NO_VERDICT)


if __name__ == "__main__":
    unittest.main()
