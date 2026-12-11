"""Exercise the observer against synthetic omp session files."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from observe import Decision, Unit, observe


def _call(tool, call_id, **arguments):
    return {"type": "toolCall", "id": call_id, "name": tool, "arguments": arguments}


def _assistant(*content, cost=0, provider="example", model="test"):
    return {
        "type": "message",
        "message": {
            "role": "assistant",
            "provider": provider,
            "model": model,
            "content": content,
            "usage": {"input": 8, "output": 2, "cost": {"total": cost}},
        },
    }


def _user(text):
    return {"type": "message", "message": {"role": "user", "content": text}}


def _read_result(call_id, path=None, *, failed=False):
    message = {
        "role": "toolResult",
        "toolName": "read",
        "toolCallId": call_id,
        "content": [],
    }
    if path is not None:
        message["details"] = {"resolvedPath": str(path)}
    if failed:
        message["isError"] = True
    return {"type": "message", "message": message}


class ObserveTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.session = root / "session"
        self.session.mkdir()
        self.skill_file = root / "skills" / "alpha" / "SKILL.md"
        self.skill = Unit("skill", "alpha", (self.skill_file,))

    def _record(self, *entries, name="main.jsonl"):
        file = self.session / name
        file.parent.mkdir(parents=True, exist_ok=True)
        header = {"type": "session", "id": file.stem, "version": 3}
        file.write_text(
            "".join(json.dumps(entry) + "\n" for entry in (header, *entries)),
            encoding="utf-8",
        )
        return file

    def _sample(
        self,
        *entries,
        unit=None,
        prompt="Fix the build",
        decision=None,
        installed=True,
    ):
        self._record(*entries)
        return observe(
            self.session,
            unit or self.skill,
            decision or Decision(),
            prompt,
            installed=installed,
        )

    def _cli(self, *args):
        return subprocess.run(
            [
                sys.executable,
                str(Path(__file__).parents[1] / "scripts" / "observe.py"),
                *map(str, args),
            ],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout

    def test_skill_read_before_edit_is_timely(self):
        result = self._sample(
            _assistant(_call("read", "r", path=str(self.skill_file))),
            _read_result("r", self.skill_file),
            _assistant(_call("edit", "e", path="app.py")),
        )
        self.assertEqual(result["delivery"]["via"], "read")
        self.assertEqual(result["delivery"]["timing"], "timely")
        self.assertLess(result["delivery"]["index"], result["decision_index"])
        self.assertEqual(result["loads"], ["skill:alpha"])

    def test_skill_read_after_edit_is_late(self):
        result = self._sample(
            _assistant(_call("edit", "e", path="app.py")),
            _assistant(_call("read", "r", path="SKILL.md")),
            _read_result("r", self.skill_file),
        )
        self.assertEqual(result["delivery"]["via"], "read")
        self.assertEqual(result["delivery"]["timing"], "late")
        self.assertGreater(result["delivery"]["index"], result["decision_index"])

    def test_read_with_selector_counts(self):
        for path in ("skill://alpha/SKILL.md:10-40", "skill://alpha:raw:10-40"):
            with self.subTest(path=path):
                result = self._sample(
                    _assistant(_call("read", "r", path=path)), _read_result("r")
                )
                self.assertEqual(result["delivery"]["via"], "read")

    def test_read_of_sibling_file_does_not_count(self):
        result = self._sample(
            _assistant(_call("read", "r", path="skill://alpha/reference.md:2-5")),
            _read_result("r", self.skill_file.with_name("reference.md")),
        )
        self.assertEqual(result["delivery"]["timing"], "never")
        self.assertEqual(result["loads"], [])

    def test_failed_read_does_not_count(self):
        result = self._sample(
            _assistant(_call("read", "r", path="skill://alpha")),
            _read_result("r", self.skill_file, failed=True),
        )
        self.assertEqual(
            result["delivery"], {"via": None, "index": None, "timing": "never"}
        )

    def test_read_without_result_does_not_count(self):
        result = self._sample(_assistant(_call("read", "r", path="skill://alpha")))
        self.assertEqual(result["loads"], [])

    def test_parallel_read_result_after_decision_is_late(self):
        result = self._sample(
            _assistant(
                _call("read", "r", path="skill://alpha"),
                _call("edit", "e", path="app.py"),
            ),
            _read_result("r", self.skill_file),
        )
        self.assertEqual(result["delivery"]["timing"], "late")

    def test_skill_prompt_message_is_invoked(self):
        result = self._sample(
            {
                "type": "custom_message",
                "customType": "skill-prompt",
                "content": '[IMPORTANT: User invoked the "alpha" skill; follow its instructions. Full skill below.]\n\n# Alpha',
            },
            _assistant(_call("write", "w", path="app.py")),
        )
        self.assertEqual(result["delivery"]["via"], "invoked")
        self.assertEqual(result["delivery"]["timing"], "timely")

    def test_autoload_message_uses_skill_provenance(self):
        result = self._sample(
            {
                "type": "custom_message",
                "customType": "skill-prompt",
                "display": False,
                "content": [
                    {
                        "type": "text",
                        "text": f"# Alpha\n\n---\n\nSkill: {self.skill_file}\nUser: inspect",
                    }
                ],
            },
            _assistant(_call("write", "w", path="app.py")),
        )
        self.assertEqual(result["delivery"]["via"], "autoload")
        self.assertEqual(result["delivery"]["timing"], "timely")

    def test_ttsr_injection_delivers_rule(self):
        result = self._sample(
            _assistant(_call("read", "r", path="notes.md")),
            {"type": "ttsr_injection", "injectedRules": ["safety", "checks"]},
            _assistant(_call("write", "w", path="app.py")),
            unit=Unit("rule", "safety", ()),
        )
        self.assertEqual(result["delivery"]["via"], "ttsr")
        self.assertEqual(result["delivery"]["timing"], "timely")
        self.assertEqual(result["loads"], ["rule:checks", "rule:safety"])

    def test_rulebook_read_delivers_without_ttsr(self):
        result = self._sample(
            _assistant(_call("read", "r", path="rule://checks:1-5")),
            _read_result("r"),
            unit=Unit("rulebook", "checks", ()),
        )
        self.assertEqual(result["delivery"]["via"], "read")
        self.assertEqual(result["loads"], ["rule:checks"])

    def test_context_in_system_prompt_is_injected(self):
        file = self.session.parent / "AGENTS.md"
        file.write_text("# Workflow\nAlways run the verifier.\n", encoding="utf-8")
        result = self._sample(
            {
                "type": "session_init",
                "systemPrompt": [
                    "System instructions",
                    "<context>\n# Workflow\nAlways run the verifier.\n</context>",
                ],
            },
            _assistant(_call("edit", "e", path="app.py")),
            unit=Unit("context", "AGENTS.md", (file,)),
        )
        self.assertEqual(result["delivery"]["via"], "injected")
        self.assertEqual(result["delivery"]["timing"], "timely")

    def test_command_expansion(self):
        result = self._sample(
            _user("Review this carefully: app.py"),
            _assistant(_call("edit", "e", path="app.py")),
            unit=Unit("command", "review", ()),
            prompt="/review app.py",
        )
        self.assertEqual(result["delivery"]["via"], "expanded")
        self.assertEqual(result["delivery"]["timing"], "timely")

    def test_command_expansion_uses_only_the_first_user_message(self):
        result = self._sample(
            _user("/review app.py"),
            _user("Follow up on the review"),
            unit=Unit("command", "review", ()),
            prompt="/review app.py",
        )
        self.assertEqual(result["delivery"]["timing"], "never")

    def test_agent_delivery_matches_agent_not_task_name(self):
        result = self._sample(
            _assistant(
                _call("task", "a", tasks=[{"name": "reviewer", "agent": "explorer"}])
            ),
            _assistant(_call("edit", "e", path="app.py")),
            _assistant(
                _call("task", "b", tasks=[{"name": "verify", "agent": "reviewer"}])
            ),
            unit=Unit("agent", "reviewer", ()),
        )
        self.assertEqual(result["delivery"]["via"], "task")
        self.assertEqual(result["delivery"]["timing"], "late")
        self.assertEqual(result["loads"], ["agent:explorer", "agent:reviewer"])

    def test_malformed_task_arguments_do_not_hide_the_decision(self):
        result = self._sample(
            _assistant(_call("task", "bad", tasks=None)),
            _assistant(_call("edit", "e", path="app.py")),
            unit=Unit("agent", "reviewer", ()),
        )
        self.assertEqual(result["delivery"]["timing"], "never")
        self.assertEqual(result["decision_index"], 1)

    def test_cost_includes_subagent_files_and_model_usage(self):
        self._record(
            _assistant(
                _call("read", "r", path="skill://alpha"), cost=0.1, model="child"
            ),
            _read_result("r", self.skill_file),
            _assistant({"type": "text", "text": "Child answer"}, model="child"),
            {"type": "model_usage", "usage": {"cost": {"total": 0.2}}},
            name="main/child.jsonl",
        )
        result = self._sample(
            _assistant({"type": "text", "text": "Main answer"}, cost=0.3),
            {
                "type": "model_usage",
                "provider": "helper",
                "model": "aux",
                "usage": {"cost": {"total": 0.4}},
            },
        )
        self.assertEqual(
            result,
            {
                "cost": "1.0",
                "tokens": {"input": 8, "output": 2, "cacheRead": 0, "cacheWrite": 0},
                "models": ["example/test"],
                "tool_calls": {},
                "final": "Main answer",
                "decision_index": None,
                "delivery": {"via": None, "index": None, "timing": "never"},
                "loads": [],
                "target_touched": False,
            },
        )

    def test_without_arm_reading_target_is_touched(self):
        result = self._sample(
            _assistant(_call("read", "r", path=str(self.skill_file))),
            _read_result("r", self.skill_file),
            installed=False,
        )
        self.assertTrue(result["target_touched"])
        self.assertEqual(result["delivery"]["timing"], "n/a")

    def test_no_decision_means_delivered_is_timely(self):
        result = self._sample(
            _assistant(_call("read", "r", path="skill://alpha")), _read_result("r")
        )
        self.assertIsNone(result["decision_index"])
        self.assertEqual(result["delivery"]["timing"], "timely")

    def test_decision_match_uses_arguments(self):
        result = self._sample(
            _assistant(_call("write", "early", path="unrelated.md")),
            _assistant(_call("read", "r", path="skill://alpha")),
            _read_result("r"),
            _assistant(_call("write", "later", path="app.py")),
            decision=Decision(("write",), r'"path":\s*"app\.py"'),
        )
        self.assertEqual(result["delivery"]["timing"], "timely")
        self.assertLess(result["delivery"]["index"], result["decision_index"])

    def test_calls_cli_filters_by_tool_and_match(self):
        self._record(
            _assistant(_call("write", "child", path="child.py")),
            name="main/child.jsonl",
        )
        self._record(
            _assistant(
                _call("edit", "e", path="app.py"), _call("write", "w", path="notes.md")
            ),
            _assistant(_call("write", "a", path="app.py")),
        )
        lines = self._cli(
            "calls", self.session, "--tool", "write", "--match", r"\.py"
        ).splitlines()
        self.assertEqual(
            [json.loads(line) for line in lines],
            [
                {
                    "type": "toolCall",
                    "id": "a",
                    "name": "write",
                    "arguments": {"path": "app.py"},
                },
            ],
        )

    def test_final_cli_prints_last_answer_not_tool_turn(self):
        file = self._record(
            _assistant(
                {"type": "text", "text": "I will investigate."},
                _call("read", "r", path="app.py"),
            ),
            _assistant({"type": "text", "text": "Verified."}),
        )
        self.assertEqual(self._cli("final", file), "Verified.\n")
