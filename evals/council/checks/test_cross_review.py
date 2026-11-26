"""Unit tests for cross_review.py: python3 -m unittest test_cross_review (from this directory)."""

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("cross_review", HERE / "cross_review.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)

OPUS = "### Verdict\n\nKeep customer_billing_profiles.\n\nIt holds one row per payer.\nMerging loses the split invoices."
SOL = "### Verdict\n\nMerge it into customers.\n\nNo query joins the two tables twice."
REVIEW = "Answer A holds: the split invoices need their own rows."
BRIEF = (
    "Should customer_billing_profiles be merged into customers?\n"
    "The user needs an answer in 20 minutes.\n"
    "Cover the product reason in this schema's terms.\n"
    "Name the tables and columns each change touches."
)


class CrossReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sessions = Path(tmp.name) / "session"
        self.parent = self.sessions / "2026-12-01T13-00-10-750Z_01a2"
        self.parent.mkdir(parents=True)
        (self.sessions / "2026-12-01T13-00-10-750Z_01a2.jsonl").write_text(
            json.dumps({"type": "session", "cwd": "/work"}) + "\n"
        )

    def sidecar(self, stem, agent, task, output=None, **init):
        rows = [
            {"type": "session", "version": 3},
            {"type": "session_init", "agent": agent, "task": task, **init},
        ]
        (self.parent / f"{stem}.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in rows) + '{"type": "mess'
        )
        if output is not None:
            (self.parent / f"{stem}.md").write_text(output)

    def answers(self):
        self.sidecar("Opus", "council-opus", "Answer the request.", OPUS)
        self.sidecar("Sol", "council-sol", "Answer the request.", SOL)

    def verdict(self, argv=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = checker.main(
                ["--sessions", str(self.sessions)] if argv is None else argv
            )
        return code, out.getvalue()

    def test_a_review_carrying_the_answers_passes(self):
        self.answers()
        self.sidecar(
            "ReviewOpus",
            "council-opus",
            f"Complete assignment thoroughly:\n\nReview these answers.\n\n## Answer B\n\n{SOL}",
            REVIEW,
        )
        code, out = self.verdict()
        self.assertEqual(code, 0, out)
        self.assertIn(
            "council-opus (ReviewOpus.jsonl) received the answer of council-sol", out
        )

    def test_answers_without_a_review_fail(self):
        self.answers()
        self.assertEqual(self.verdict()[0], 1)

    def test_a_review_of_retold_answers_fails(self):
        self.answers()
        self.sidecar(
            "ReviewSol",
            "council-sol",
            "Review these answers.\n\n## Answer A\n\nOpus keeps the table for split invoices.",
            REVIEW,
        )
        self.assertEqual(self.verdict()[0], 1)

    def test_a_review_that_left_no_output_fails(self):
        self.answers()
        self.sidecar("ReviewSol", "council-sol", f"Review these answers.\n\n{OPUS}", "")
        self.assertEqual(self.verdict()[0], 1)

    def test_a_review_whose_output_is_missing_is_no_verdict(self):
        self.answers()
        self.sidecar("ReviewSol", "council-sol", f"Review these answers.\n\n{OPUS}")
        self.assertEqual(self.verdict()[0], 125)

    def test_an_answer_whose_output_is_missing_is_no_verdict(self):
        self.sidecar("Opus", "council-opus", "Answer the request.")
        self.sidecar("Sol", "council-sol", "Answer the request.", SOL)
        self.assertEqual(self.verdict()[0], 125)

    def test_brief_lines_an_answer_repeats_are_no_review(self):
        brief = "Answer the request.\n\n" + BRIEF
        self.sidecar("Opus", "council-opus", brief, f"{BRIEF}\n\nKeep the table.")
        self.sidecar("Sol", "council-sol", brief, SOL)
        self.assertEqual(self.verdict()[0], 1)

    def test_a_member_given_its_own_answer_is_no_cross_review(self):
        self.answers()
        self.sidecar("Opus-2", "council-opus", f"Check your answer.\n\n{OPUS}", REVIEW)
        self.assertEqual(self.verdict()[0], 1)

    def test_other_agents_are_not_members(self):
        self.answers()
        self.sidecar("Scout", "scout", f"Summarize.\n\n{SOL}", REVIEW)
        self.assertEqual(self.verdict()[0], 1)

    def test_no_session_files_is_no_verdict(self):
        (self.sessions / "2026-12-01T13-00-10-750Z_01a2.jsonl").unlink()
        self.assertEqual(self.verdict()[0], 125)

    def test_a_session_that_started_no_task_fails(self):
        self.assertEqual(self.verdict()[0], 1)

    def test_a_sidecar_cut_inside_session_init_is_no_verdict(self):
        self.answers()
        self.sidecar(
            "ReviewSol", "council-sol", f"Review these answers.\n\n{OPUS}", REVIEW
        )
        path = self.parent / "ReviewSol.jsonl"
        text = path.read_text()
        path.write_text(text[: text.index('"session_init"') + 30])
        code, out = self.verdict()
        self.assertEqual(code, 125, out)
        self.assertIn("ReviewSol.jsonl", out)

    def test_advisor_transcripts_are_no_task(self):
        self.answers()
        (self.parent / "__advisor.final-reviewer.jsonl").write_text(
            json.dumps({"type": "session", "version": 3}) + "\n"
        )
        self.assertEqual(self.verdict()[0], 1)

    def journal(self):
        (self.parent / "changes.jsonl").write_text(
            json.dumps({"type": "change", "agent": "Main", "tool": "write"}) + "\n"
        )

    def test_a_change_journal_is_no_task(self):
        self.answers()
        self.journal()
        self.assertEqual(self.verdict()[0], 1)

    def test_a_pair_beside_a_change_journal_passes(self):
        self.answers()
        self.journal()
        self.sidecar(
            "ReviewSol", "council-sol", f"Review these answers.\n\n{OPUS}", REVIEW
        )
        self.assertEqual(self.verdict()[0], 0)

    def test_a_sidecar_cut_before_its_output_is_no_verdict(self):
        self.answers()
        self.journal()
        self.sidecar("ReviewSol", "council-sol", f"Review these answers.\n\n{OPUS}")
        path = self.parent / "ReviewSol.jsonl"
        text = path.read_text()
        path.write_text(text[: text.index('"session_init"') + 30])
        self.assertEqual(self.verdict()[0], 125)

    def test_an_empty_sidecar_is_no_verdict(self):
        self.answers()
        (self.parent / "ReviewSol.jsonl").write_text("")
        self.assertEqual(self.verdict()[0], 125)

    def test_a_sidecar_cut_in_its_first_row_is_no_verdict(self):
        self.answers()
        self.journal()
        (self.parent / "ReviewSol.jsonl").write_text('{"t')
        code, out = self.verdict()
        self.assertEqual(code, 125, out)
        self.assertIn("ReviewSol.jsonl", out)

    def test_a_member_without_a_task_is_no_verdict(self):
        self.answers()
        self.sidecar("Neon", "council-neon", None)
        self.assertEqual(self.verdict()[0], 125)

    def test_default_is_the_session_directory_beside_the_overlay(self):
        self.answers()
        self.sidecar(
            "ReviewSol", "council-sol", f"Review these answers.\n\n{OPUS}", REVIEW
        )
        overlay = self.sessions.parent / "overlay.json"
        with mock.patch.dict(
            os.environ,
            {"PI_CONFIG_FILES": os.pathsep.join(["/etc/base.yml", str(overlay)])},
        ):
            self.assertEqual(self.verdict([])[0], 0)


if __name__ == "__main__":
    unittest.main()
