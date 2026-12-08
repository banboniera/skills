"""Placement eval checks. No test calls a model."""

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

import placement


class TaskTests(unittest.TestCase):
    def test_load_text_and_json_prompts(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = Path(tmp) / "tasks.txt"
            data = Path(tmp) / "tasks.json"
            text.write_text("Fix checkout\n \nUpdate help\n", encoding="utf-8")
            data.write_text(
                '["Fix checkout\\nKeep the API", "Update help"]', encoding="utf-8"
            )
            self.assertEqual(
                placement.read_tasks(text), ["Fix checkout", "Update help"]
            )
            self.assertEqual(
                placement.read_tasks(data),
                ["Fix checkout\nKeep the API", "Update help"],
            )

    def test_invalid_or_empty_task_source_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.json"
            for contents in ('"one task"', '["a", 7]', '[" "]', "[]", "["):
                with self.subTest(contents=contents), self.assertRaises(ValueError):
                    path.write_text(contents, encoding="utf-8")
                    placement.read_tasks(path)

    def test_git_tasks_are_recent_subjects_not_bodies(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)

            def git(*args):
                subprocess.run(
                    ["git", "-C", tmp, *args], check=True, capture_output=True
                )

            git("init", "-q")
            for subject in ("Install", "Fix receipt", "Clarify help"):
                git(
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.com",
                    "-c",
                    "commit.gpgsign=false",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "commit",
                    "--allow-empty",
                    "-m",
                    subject,
                    "-m",
                    "ignored body",
                )
            self.assertEqual(
                placement.tasks_from_git(project, 2), ["Clarify help", "Fix receipt"]
            )

    def test_session_tasks_are_first_user_text_from_selected_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            project = base / "project"
            root = base / "sessions"

            def session(cwd, name, first):
                bucket = root / ("--" + str(cwd).strip("/").replace("/", "-") + "--")
                bucket.mkdir(parents=True, exist_ok=True)
                rows = [
                    {"type": "session", "cwd": str(cwd)},
                    {
                        "type": "message",
                        "message": {
                            "role": "user",
                            "attribution": "system",
                            "content": "injected",
                        },
                    },
                    {
                        "type": "message",
                        "message": {
                            "role": "user",
                            "content": [{"type": "text", "text": first}],
                        },
                    },
                    {
                        "type": "message",
                        "message": {"role": "user", "content": "follow-up"},
                    },
                ]
                (bucket / f"{name}.jsonl").write_text(
                    "\n".join(json.dumps(row) for row in rows), encoding="utf-8"
                )

            project.mkdir()
            session(project, "2026-01-01", "older task")
            session(project / "src", "2026-02-01", "recent task")
            session(base / "other", "2026-03-01", "unrelated project")
            with patch.dict("os.environ", {"GUIDANCE_SESSIONS": str(root)}):
                self.assertEqual(
                    placement.tasks_from_sessions(project, 1), ["recent task"]
                )


class AnswerTests(unittest.TestCase):
    def test_prompt_preserves_line_numbers_and_separates_task_from_guidance(self):
        task = 'Fix the "new" screen\nKeep the API'
        self.assertEqual(
            json.loads(
                placement.build_prompt(["# Instructions", "", "  - Confirm €"], task)
            ),
            {
                "task": task,
                "guidance": [[1, "# Instructions"], [2, ""], [3, "  - Confirm €"]],
            },
        )

    def test_parse_exact_schema_and_empty_selection(self):
        citation = {"line": 3, "why": "Names the first check to run"}
        lines = ["A", "", "B"]
        self.assertEqual(
            placement.parse_answer(json.dumps([citation]), lines), [citation]
        )
        self.assertEqual(placement.parse_answer("[]", lines), [])

    def test_reject_malformed_or_ambiguous_answers(self):
        for text in (
            "```json\n[]\n```",
            '{"lines": []}',
            '[{"line": 1}]',
            '[{"line": true, "why": "a"}]',
            '[{"line": 1.0, "why": "a"}]',
            '[{"line": 1, "why": " "}]',
            '[{"line": 1, "why": "a", "extra": 0}]',
            '[{"line": 1, "line": 2, "why": "a"}]',
            '[{"line": 1, "why": "a"}, {"line": 1, "why": "b"}]',
        ):
            with self.subTest(text=text), self.assertRaises((ValueError, TypeError)):
                placement.parse_answer(text, ["A", "", "B"])

    def test_reject_out_of_range_lines(self):
        for num in (0, -1, 4):
            with self.subTest(num=num), self.assertRaises(ValueError):
                placement.parse_answer(
                    json.dumps([{"line": num, "why": "x"}]), ["A", "", "B"]
                )

    def test_blank_lines_cannot_be_cited(self):
        with self.assertRaisesRegex(ValueError, "blank line 2"):
            placement.parse_answer('[{"line": 2, "why": "x"}]', ["A", "", "B"])

    def test_reply_uses_the_selected_models_final_text_not_stream_deltas(self):
        response = {
            "type": "message_end",
            "message": {
                "provider": "test-provider",
                "model": "chosen-model",
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "draft"},
                    {"type": "text", "text": "[]"},
                ],
                "usage": {"totalTokens": 123},
            },
        }
        stream = '{"type": "message_update"}\n' + json.dumps(response)
        self.assertEqual(
            placement.read_reply(stream, "test-provider/chosen-model"), ("[]", 123)
        )
        with self.assertRaises(ValueError):
            placement.read_reply(stream, "test-provider/different-model")
        response["message"]["content"].append({"type": "toolCall", "name": "read"})
        with self.assertRaises(ValueError):
            placement.read_reply(json.dumps(response), "test-provider/chosen-model")


class RunTests(unittest.TestCase):
    def test_aggregate_uses_only_valid_answers_and_reports_unused_lines(self):
        call = Mock(
            side_effect=[
                placement.Sample(
                    '[{"line": 1, "why": "First check"}]', Decimal("0.01")
                ),
                placement.Sample("not JSON", Decimal("0.01")),
                placement.Sample("[]", Decimal("0.01")),
            ]
        )
        result = placement.evaluate(
            ["Check | test", "", "Do database reset manually"],
            ["a", "b", "c"],
            Decimal("0.10"),
            call,
        )
        self.assertEqual(result["answered"], 2)
        self.assertEqual(result["never_used"], [3])
        self.assertEqual(
            result["lines"],
            [
                {"line": 1, "text": "Check | test", "used": 1, "share": 0.5},
                {
                    "line": 3,
                    "text": "Do database reset manually",
                    "used": 0,
                    "share": 0.0,
                },
            ],
        )
        self.assertEqual(result["cost_usd"], "0.03")
        self.assertEqual(result["samples"][1]["status"], "invalid")
        self.assertIn("| 1 | 1 | 50.0% |", placement.markdown(result))
        self.assertIn("Check &#124; test", placement.markdown(result))

    def test_budget_counts_invalid_answers_and_never_starts_an_extra_call(self):
        call = Mock(
            side_effect=[
                placement.Sample("broken", Decimal("0.07")),
                placement.Sample("[]", Decimal("0.03")),
            ]
        )
        result = placement.evaluate(["Rule"], ["a", "b", "c"], Decimal("0.10"), call)
        self.assertEqual(
            [args[1] for args, _ in call.call_args_list],
            [Decimal("0.10"), Decimal("0.03")],
        )
        self.assertEqual(result["remaining_tasks"], 1)
        self.assertEqual(result["stop"], "cost cap")
        self.assertEqual(result["cost_usd"], "0.10")

    def test_broker_cannot_fit_a_call_and_no_line_is_reported_as_unused(self):
        call = Mock(return_value=placement.Sample(None, Decimal(0), capped=True))
        result = placement.evaluate(["Rule"], ["a", "b"], Decimal("0.02"), call)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(result["stop"], "cost cap")
        self.assertIsNone(result["never_used"])
        self.assertIsNone(result["lines"][0]["share"])

    def test_dry_plan_does_not_make_model_calls_or_create_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "AGENTS.md"
            target.write_text("# Instructions\nCheck first\n", encoding="utf-8")
            tasks = base / "tasks.txt"
            tasks.write_text("Fix a bug\n", encoding="utf-8")
            out = base / "results"
            stdout = io.StringIO()
            price = placement.sandbox.Price(
                Decimal("0.000002"), Decimal(0), Decimal("0.000004"), 1024
            )
            model = "test/vendor"
            with (
                patch.object(
                    placement, "run_paid", side_effect=AssertionError("dry run spent")
                ),
                patch.object(placement, "model_price", return_value=price),
                redirect_stdout(stdout),
            ):
                self.assertEqual(
                    placement.main(
                        [
                            str(target),
                            "--tasks",
                            str(tasks),
                            "--model",
                            model,
                            "--out",
                            str(out),
                        ]
                    ),
                    0,
                )
            self.assertFalse(out.exists())
            self.assertIn("Fix a bug", stdout.getvalue())
            self.assertIn("1 planned model call", stdout.getvalue())
            self.assertIn("Estimated cost", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
