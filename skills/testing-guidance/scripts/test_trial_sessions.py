"""Tests for trial_sessions.py."""

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import evalfile
import guidance
import trial_sessions
from test_support import assistant, jsonl


def call(name: str, call_id: str = "", **args: str) -> dict:
    return {"type": "toolCall", "id": call_id, "name": name, "arguments": args}


def result(call_id: str, *, error: bool = False) -> dict:
    return {
        "type": "message",
        "message": {
            "role": "toolResult",
            "toolCallId": call_id,
            "isError": error,
            "content": [],
        },
    }


class Session(unittest.TestCase):
    def test_a_read_of_the_project_skill_by_its_path_is_a_load(self) -> None:
        by_path = guidance.project_read(Path(".omp/skills/pdf"), "pdf")
        paths = {
            "a": ".omp/skills/pdf/SKILL.md",
            "b": "/trials/omp-trial-x/project/.omp/skills/pdf/SKILL.md:10-40",
            "c": ".omp/skills/pdf/SKILL.md",  # failed: not loaded
            "d": ".omp/skills/pdf-forms/SKILL.md",
            "e": "docs/.omp/skills/pdf/README.md",
        }
        for ids, wanted in (
            (("a",), ["pdf"]),
            (("b",), ["pdf"]),
            (("c", "d", "e"), []),
        ):
            with self.subTest(ids=ids), tempfile.TemporaryDirectory() as d:
                jsonl(
                    Path(d) / "main.jsonl",
                    [
                        assistant([call("read", i, path=paths[i]) for i in ids]),
                        *(result(i, error=i == "c") for i in ids),
                    ],
                )
                m = trial_sessions.session_metrics(Path(d), "go", by_path=by_path)
                self.assertEqual(m["loads"]["skills"], wanted)
        self.assertIsNone(guidance.project_read(None, "pdf"))

    def test_metrics_and_final_answer(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            session = Path(d)
            jsonl(
                session / "2026_main.jsonl",
                [
                    {"type": "session"},
                    {
                        "type": "message",
                        "message": {
                            "role": "user",
                            "content": [{"type": "text", "text": "expanded body"}],
                        },
                    },
                    assistant(
                        [
                            call("read", "a", path="skill://pdf/refs.md"),
                            call("read", "b", path="rule://no-any"),
                            call("read", "c", path="skill://gone"),
                            call("grep", "g", path="skill://not-read"),
                        ],
                        0.5,
                        100,
                    ),
                    result("a"),
                    result("b"),
                    result("c", error=True),
                    result("g"),
                    result("missing"),
                    {"type": "ttsr_injection", "injectedRules": ["guidance-edits"]},
                    {
                        "type": "model_usage",
                        "purpose": "ttsr",
                        "usage": {"cost": {"total": 0.125}},
                    },
                    assistant(
                        [{"type": "text", "text": "Draft"}, call("bash", command="ls")],
                        0.25,
                        50,
                    ),
                    assistant([{"type": "text", "text": "Done."}], 0.25, 50),
                ],
            )
            jsonl(
                session / "sub/child.jsonl",
                [
                    assistant([call("read", "d", path="skill://other")], 1.0, 10),
                    result("d"),
                ],
            )
            m = trial_sessions.session_metrics(session, prompt="/verify src")
            self.assertEqual(m["cost"], 2.125)
            self.assertEqual(m["tokens"]["input"], 210)
            self.assertEqual(m["tool_calls"], {"read": 4, "grep": 1, "bash": 1})
            self.assertEqual(
                m["loads"],
                {"skills": ["pdf"], "rules": ["no-any"], "command_expanded": True},
            )
            self.assertEqual(m["models"], [])
            self.assertEqual(m["final"], "Done.")
            self.assertFalse(m["touched_target"])

    def test_expansion_is_judged_on_the_scored_turn(self) -> None:
        def user(text):
            return {
                "type": "message",
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": text}],
                },
            }

        with tempfile.TemporaryDirectory() as d:
            session = Path(d)
            jsonl(
                session / "main.jsonl",
                [{"type": "session"}, user("# Simplify body"), user("/repeat")],
            )
            self.assertTrue(
                trial_sessions.session_metrics(session, "/simplify x")["loads"][
                    "command_expanded"
                ]
            )
            self.assertFalse(
                trial_sessions.session_metrics(session, "/repeat", turn=1)["loads"][
                    "command_expanded"
                ]
            )

    def test_prior_prompts_must_be_nonempty_strings(self) -> None:
        base = {
            "id": "a",
            "prompt": "/repeat",
            "checks": [{"name": "n", "run": "true"}],
        }
        self.assertEqual(
            evalfile.eval_errors({**base, "prior_prompts": ["/simplify x"]}), []
        )
        self.assertTrue(evalfile.eval_errors({**base, "prior_prompts": "/simplify x"}))
        self.assertTrue(evalfile.eval_errors({**base, "prior_prompts": [""]}))

    def test_touching_the_target_by_path_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            markers = guidance.target_markers(
                "skill", "pdf", Path(d) / "repo/skills/pdf"
            )
            jsonl(
                Path(d) / "s/main.jsonl",
                [
                    assistant(
                        [call("bash", command="cat ~/.omp/agent/skills/pdf/SKILL.md")]
                    )
                ],
            )
            self.assertTrue(
                trial_sessions.session_metrics(Path(d) / "s", "x", markers)[
                    "touched_target"
                ]
            )
            jsonl(
                Path(d) / "t/main.jsonl",
                [assistant([call("bash", command="cat skills/pdf-forms/SKILL.md")])],
            )
            self.assertFalse(
                trial_sessions.session_metrics(Path(d) / "t", "x", markers)[
                    "touched_target"
                ]
            )

    def test_models_include_all_distinct_main_assistant_models_and_ignore_children(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as d:
            main = assistant([{"type": "text", "text": "Done."}])
            main["message"].update(provider="openai-codex", model="gpt-6.2-sol")
            switched = assistant([])
            switched["message"].update(provider="test", model="fallback")
            sub = assistant([{"type": "text", "text": "ok"}])
            sub["message"].update(provider="anthropic", model="claude-opus-5-5")
            jsonl(Path(d) / "s/a/child.jsonl", [sub])
            jsonl(Path(d) / "s/main.jsonl", [main, switched, main])
            self.assertEqual(
                trial_sessions.session_metrics(Path(d) / "s", "x")["models"],
                ["openai-codex/gpt-6.2-sol", "test/fallback"],
            )

    def test_costs_add_up_exactly(self) -> None:
        for costs, total in (
            ((0.01, 0.05), "0.06"),
            ((4e-7, 4e-7), "8E-7"),
            ((0.009000000000000001, 0.05), "0.059000000000000001"),
        ):
            with self.subTest(costs=costs), tempfile.TemporaryDirectory() as d:
                jsonl(Path(d) / "main.jsonl", [assistant([], cost=c) for c in costs])
                cost = trial_sessions.session_metrics(Path(d), "go")["cost"]
                self.assertEqual(cost, Decimal(total))


if __name__ == "__main__":
    unittest.main()
