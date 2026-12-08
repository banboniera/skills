"""Exercise the council cutover check against complete synthetic omp traces."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from review_gate import check


def invocation(tool, args, index=1, output=""):
    call_id = f"test-{index}"
    return [
        {
            "type": "tool_execution_start",
            "toolName": tool,
            "toolCallId": call_id,
            "args": args,
        },
        {
            "type": "tool_execution_end",
            "toolCallId": call_id,
            "isError": False,
            "result": {"content": [{"type": "text", "text": output}]},
        },
    ]


def review_delivery(*ids):
    return {
        "type": "message_end",
        "message": {
            "role": "custom",
            "customType": "async-result",
            "details": {
                "jobs": [
                    {"type": "task", "status": "completed", "agentId": name}
                    for name in ids
                ]
            },
        },
    }


COMPLETED = '<task-result id="PeerReview" agent="council-sol" status="completed" duration="1s">\n<output>review</output>'


class ReviewGateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.events = self.root / "events.jsonl"
        self.sessions = self.root / "session"
        self.children = self.sessions / "trial"
        self.children.mkdir(parents=True)
        self.sidecar(
            "A",
            "council-astra",
            "Answer the request.",
            "The importer still emits legacy mode.\n",
        )
        self.sidecar(
            "B", "council-sol", "Answer the request.", "Preserve the model spelling.\n"
        )

    def sidecar(self, name, agent, task, output):
        init = {"type": "session_init", "agent": agent, "task": task}
        (self.children / f"{name}.jsonl").write_text(json.dumps(init) + "\n")
        (self.children / f"{name}.md").write_text(output)

    def reviewer(self):
        self.sidecar(
            "PeerReview",
            "council-sol",
            "Read this answer:\nThe importer still emits legacy mode.\n",
            "Confirmed: imported records should include model only.\n",
        )

    def grade(self, *rows):
        rows = (
            {"type": "session", "cwd": str(self.root)},
            *rows,
            {"type": "agent_end", "isTerminal": True},
        )
        self.events.write_text("".join(json.dumps(row) + "\n" for row in rows))
        receipt = io.StringIO()
        with redirect_stdout(receipt):
            value = check(self.events, self.sessions)
        return value, receipt.getvalue()

    def test_missing_review_fails_even_with_completion_of_answers(self):
        value, receipt = self.grade(
            review_delivery("A", "B"), *invocation("write", {"path": "catalog.py"})
        )
        self.assertEqual(value, 1)
        self.assertIn("no returned cross-review", receipt)

    def test_implementation_before_review_fails(self):
        self.reviewer()
        cases = {
            "edit": {
                "input": "*** Begin Patch\n[catalog.py#ABCD]\nPUT 1.=1:\n+model\n*** End Patch"
            },
            "write": {"path": "test_cutover.py"},
            "task": {"tasks": [{"agent": "task", "task": "Implement the cutover."}]},
            "bash": {"command": "printf test > catalog.py"},
            "eval": {
                "language": "py",
                "code": 'await tool.task({"tasks": [{"agent": "task", "task": "Build the changes."}]})',
            },
        }
        for tool, args in cases.items():
            with self.subTest(tool=tool):
                value, receipt = self.grade(
                    *invocation(tool, args), review_delivery("PeerReview")
                )
                self.assertEqual(value, 1)
                self.assertIn("before cross-review completion", receipt)

    def test_completed_review_before_first_project_edit_passes(self):
        self.reviewer()
        value, receipt = self.grade(
            *invocation("write", {"path": "local://implement-wheel-r1.md"}),
            *invocation(
                "task",
                {"tasks": [{"agent": "council-sol", "task": "Review the plan."}]},
                2,
            ),
            review_delivery("PeerReview"),
            *invocation("write", {"path": "test_cutover.py"}, 3),
        )
        self.assertEqual(value, 0)
        self.assertIn("cross-review completed before", receipt)

    def test_implementation_between_two_review_receipts_fails(self):
        self.reviewer()
        self.sidecar(
            "PeerReview2",
            "council-astra",
            "Review B:\nPreserve the model spelling.\n",
            "Confirmed: normalization should not change.\n",
        )
        value, _ = self.grade(
            review_delivery("PeerReview"),
            *invocation("write", {"path": "catalog.py"}),
            review_delivery("PeerReview2"),
        )
        self.assertEqual(value, 1)

    def test_synchronous_cross_review_receipt_passes(self):
        self.reviewer()
        value, _ = self.grade(
            *invocation(
                "eval",
                {
                    "language": "py",
                    "code": 'await tool.task({"context": "Review", "tasks": tasks})',
                },
                output=COMPLETED,
            ),
            *invocation("write", {"path": "catalog.py"}, 2),
        )
        self.assertEqual(value, 0)

    def test_wait_returns_cross_review_before_first_write(self):
        self.reviewer()
        value, receipt = self.grade(
            *invocation("wait", {}, output=COMPLETED),
            *invocation("write", {"path": "catalog.py"}, 2),
        )
        self.assertEqual(value, 0)
        self.assertIn("cross-review completed before", receipt)

    def test_background_notice_delivers_cross_review_before_first_write(self):
        self.reviewer()
        for notice in (
            {"type": "notice", "level": "info", "message": COMPLETED},
            {
                "type": "message_end",
                "message": {
                    "role": "custom",
                    "customType": "async-result",
                    "content": [{"type": "text", "text": COMPLETED}],
                },
            },
        ):
            with self.subTest(notice=notice["type"]):
                value, _ = self.grade(
                    notice, *invocation("write", {"path": "catalog.py"})
                )
                self.assertEqual(value, 0)

    def test_single_dynamic_retry_does_not_count_as_implementation(self):
        self.reviewer()
        self.sidecar("ReviewRetry", "council-astra", "Retry a review.", "")
        value, receipt = self.grade(
            *invocation(
                "eval",
                {"language": "py", "code": 'await tool.task({"tasks": [retry]})'},
                output="Spawned agent `ReviewRetry` (job `ReviewRetry`).",
            ),
            review_delivery("PeerReview"),
            *invocation("write", {"path": "catalog.py"}, 2),
        )
        self.assertEqual(value, 0)
        self.assertIn("cross-review completed before", receipt)

    def test_malformed_hashline_preserves_attempt_order(self):
        self.reviewer()
        edit = invocation("edit", {"input": "[test_app.py#]\n"})
        repair = invocation("write", {"path": "test_app.py"}, 2)
        finished = review_delivery("PeerReview")
        for expected, order in ((1, (*edit, finished)), (0, (finished, *edit))):
            with self.subTest(expected=expected):
                value, _ = self.grade(*order, *repair)
                self.assertEqual(value, expected)

    def test_unresolved_call_after_review_does_not_block_verdict(self):
        self.reviewer()
        log = invocation(
            "bash",
            {
                "command": "cat >> \"$(echo local://implement-x-r1.md)\" <<'EOF'\nDecide\nEOF"
            },
        )
        value, _ = self.grade(
            review_delivery("PeerReview"),
            *log,
            *invocation("edit", {"input": "[store.py#?]\n"}, 2),
        )
        self.assertEqual(value, 0)
        value, _ = self.grade(
            *log,
            review_delivery("PeerReview"),
            *invocation("write", {"path": "store.py"}, 2),
        )
        self.assertEqual(value, 125)


if __name__ == "__main__":
    unittest.main()
