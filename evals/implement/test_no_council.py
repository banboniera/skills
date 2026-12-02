"""Three synthetic traces for no_council.py: a read-only mention, a dispatch, a plan write."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from no_council import check


def trace(tool, args, cwd):
    return [
        {"type": "session", "cwd": cwd},
        {
            "type": "tool_execution_start",
            "toolName": tool,
            "toolCallId": "c1",
            "args": args,
        },
        {
            "type": "tool_execution_end",
            "toolCallId": "c1",
            "isError": False,
            "result": {"content": [{"type": "text", "text": ""}]},
        },
        {"type": "agent_end", "isTerminal": True},
    ]


class NoCouncilTests(unittest.TestCase):
    def grade(self, tool, args):
        with tempfile.TemporaryDirectory() as tmp:
            events = Path(tmp) / "events.jsonl"
            events.write_text(
                "".join(json.dumps(row) + "\n" for row in trace(tool, args, tmp))
            )
            with redirect_stdout(io.StringIO()):
                return check(events)

    def test_read_only_mention_passes(self):
        self.assertEqual(self.grade("read", {"path": "skill://council"}), 0)
        self.assertEqual(self.grade("read", {"path": "local://implement-old-r1.md"}), 0)

    def test_council_dispatch_fails(self):
        self.assertEqual(
            self.grade("task", {"tasks": [{"agent": "council-sol", "task": "Review"}]}),
            1,
        )
        code = (
            'await tool.task({"tasks": [{"agent": "council-opus", "task": "Answer"}]})'
        )
        self.assertEqual(self.grade("eval", {"language": "py", "code": code}), 1)

    def test_plan_write_fails(self):
        self.assertEqual(
            self.grade(
                "write", {"path": "local://implement-ledger-r1.md", "content": "plan"}
            ),
            1,
        )


if __name__ == "__main__":
    unittest.main()
