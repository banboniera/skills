"""Exercise the observer against synthetic omp session files."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from observe import Decision, observe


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

    def _record(self, *entries, name="main.jsonl"):
        file = self.session / name
        file.parent.mkdir(parents=True, exist_ok=True)
        header = {"type": "session", "id": file.stem, "version": 3}
        if file.parent != self.session and not any(
            entry["type"] == "session_init" for entry in entries
        ):
            entries = ({"type": "session_init", "agent": "worker"}, *entries)
        file.write_text(
            "".join(json.dumps(entry) + "\n" for entry in (header, *entries)),
            encoding="utf-8",
        )
        return file

    def _sample(self, *entries, decision=None, installed=True):
        self._record(*entries)
        return observe(
            self.session, self.skill_file, decision or Decision(), installed=installed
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

    def test_excerpt_counts_as_selection_but_not_full_delivery(self):
        for path in ("skill://alpha/SKILL.md:10-40", "skill://alpha:raw:10-40"):
            with self.subTest(path=path):
                result = self._sample(
                    _assistant(_call("read", "r", path=path)), _read_result("r")
                )
                self.assertEqual(result["loads"], ["skill:alpha"])
                self.assertEqual(result["delivery"]["timing"], "partial")

    def test_excerpt_cannot_make_a_late_full_read_timely(self):
        result = self._sample(
            _assistant(_call("read", "a", path="skill://alpha:1-3")),
            _read_result("a", self.skill_file),
            _assistant(_call("edit", "b", path="app.py")),
            _assistant(_call("read", "c", path="skill://alpha:raw")),
            _read_result("c", self.skill_file),
        )
        self.assertEqual(result["delivery"]["timing"], "late")

    def test_read_of_sibling_file_does_not_count(self):
        result = self._sample(
            _assistant(_call("read", "r", path="skill://alpha/reference.md:2-5")),
            _read_result("r", self.skill_file.with_name("reference.md")),
        )
        self.assertEqual(result["delivery"]["timing"], "never")
        self.assertEqual(result["loads"], [])

    def test_conflicting_file_provenance_cannot_supply_target_skill(self):
        other = self.session / "other/alpha/SKILL.md"
        result = self._sample(
            _assistant(_call("read", "r", path="skill://alpha")),
            _read_result("r", other),
            {
                "type": "custom_message",
                "customType": "skill-prompt",
                "content": f"# Alpha\n\n---\n\nSkill: {other}",
            },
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

    def test_only_delivered_rules_count_and_cannot_supply_a_skill(self):
        result = self._sample(
            {"type": "ttsr_triggered", "rules": ["filtered"]},
            {"type": "ttsr_injection", "injectedRules": ["alpha"]},
            {
                "type": "custom_message",
                "customType": "ttsr-injection",
                "details": {"rules": ["checks"]},
            },
            _assistant(_call("read", "r", path="rule://safety:1-5")),
            _read_result("r"),
        )
        self.assertEqual(result["delivery"]["timing"], "never")
        self.assertEqual(result["loads"], ["rule:alpha", "rule:checks", "rule:safety"])

    def test_nested_worker_needs_its_own_journal(self):
        self._record(
            _assistant(_call("task", "b", tasks=[{"agent": "reviewer"}])),
            name="main/explorer.jsonl",
        )
        task = _assistant(_call("task", "a", agent="explorer"))
        self.assertTrue(self._sample(task)["workers"]["unobserved"])
        self._record(
            _assistant(_call("read", "r", path="skill://alpha")),
            _read_result("r"),
            name="main/explorer/verify.jsonl",
        )
        result = self._sample(task)
        self.assertFalse(result["workers"]["unobserved"])
        self.assertEqual(result["delivery"]["timing"], "never")
        self.assertEqual(
            result["workers"]["deliveries"], {"main/explorer/verify.jsonl": "read"}
        )

    def test_saved_transcripts_are_not_worker_evidence(self):
        for name in ("main/local/example.jsonl", "other/agent.jsonl"):
            self._record(
                _assistant(_call("read", "r", path="skill://alpha"), cost=1),
                _read_result("r"),
                name=name,
            )
        result = self._sample(
            _assistant({"type": "text", "text": "Done."}), installed=False
        )
        self.assertFalse(result["target_touched"])
        self.assertEqual(result["cost"], "0")
        self.assertEqual(result["workers"]["observed"], 0)

    def test_malformed_task_arguments_do_not_hide_the_decision(self):
        result = self._sample(
            _assistant(_call("task", "bad", tasks=None)),
            _assistant(_call("edit", "e", path="app.py")),
        )
        self.assertEqual(result["delivery"]["timing"], "never")
        self.assertEqual(result["decision_index"], 1)

    def test_profile_only_trial_has_no_skill_timing(self):
        self._record(
            _assistant(_call("read", "r", path="skill://alpha")), _read_result("r")
        )
        result = observe(self.session, None, Decision(), installed=False)
        self.assertEqual(result["delivery"]["timing"], "n/a")
        self.assertFalse(result["target_touched"])
        self.assertEqual(result["loads"], ["skill:alpha"])

    def test_missing_usage_is_not_measured_zero(self):
        partial = _assistant()
        del partial["message"]["usage"]
        result = self._sample(_assistant(), partial)
        self.assertIsNone(result["tokens"]["input"])
        self.assertIsNone(result["cost"])
        self.assertEqual(result["tool_errors"], 0)

    def test_unanswered_write_has_unknown_error_count(self):
        result = self._sample(_assistant(_call("write", "w", path="app.py")))
        self.assertIsNone(result["tool_errors"])
        self.assertEqual(result["tool_calls"], {"write": 1})

    def test_truncated_baseline_journal_is_not_a_clean_negative(self):
        file = self._record(_assistant())
        with file.open("a", encoding="utf-8") as journal:
            journal.write('{"type":')
        result = observe(self.session, self.skill_file, Decision(), installed=False)
        self.assertEqual(result["delivery"]["timing"], "unobserved")

    def test_grandchild_cannot_replace_a_missing_sibling(self):
        self._record(_assistant(), name="main/a.jsonl")
        self._record(_assistant(), name="main/a/b.jsonl")
        jobs = [{"agent": "a"}, {"agent": "other"}]
        result = self._sample(_assistant(_call("task", "t", tasks=jobs)))
        self.assertTrue(result["workers"]["unobserved"])

    def test_main_and_worker_resources_include_failed_tool_results(self):
        self._record(
            _assistant(_call("read", "a", path="missing")),
            _read_result("a", failed=True),
            name="main/child.jsonl",
        )
        result = self._sample(
            _assistant(_call("read", "b", path="file")),
            _read_result("b"),
            {"type": "model_usage", "usage": {"input": 2, "output": 1}},
        )
        self.assertEqual(result["tokens"]["input"], 18)
        self.assertEqual(result["tokens"]["output"], 5)
        self.assertEqual(result["tool_calls"], {"read": 2})
        self.assertEqual(result["tool_errors"], 1)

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
        self.assertEqual(result["cost"], "1.0")
        self.assertIsNone(result["tokens"]["input"])
        self.assertIsNone(result["tokens"]["output"])
        self.assertEqual(result["models"], ["example/child", "example/test"])
        self.assertEqual(result["main_models"], ["example/test"])
        self.assertEqual(
            result["worker_models"], [{"role": "worker", "models": ["example/child"]}]
        )
        self.assertEqual(result["final"], "Main answer")
        self.assertEqual(result["loads"], [])

    def test_worker_loading_another_copy_only_counts_as_absent_target_contact(self):
        other = self.session / "other/alpha/SKILL.md"
        task = _assistant(_call("task", "t", agent="worker"))
        for via, entries in {
            "read": (
                _assistant(_call("read", "r", path="skill://alpha")),
                _read_result("r", other),
            ),
            "autoload": (
                {
                    "type": "custom_message",
                    "customType": "skill-prompt",
                    "content": f"# Alpha\n\n---\n\nSkill: {other}",
                },
                _assistant({"type": "text", "text": "Done."}),
            ),
        }.items():
            with self.subTest(via=via):
                self._record(*entries, name="main/child.jsonl")
                absent = self._sample(task, installed=False)
                self.assertTrue(absent["target_touched"])
                self.assertEqual(
                    absent["workers"]["deliveries"], {"main/child.jsonl": via}
                )
                installed = self._sample(task, installed=True)
                self.assertFalse(installed["target_touched"])
                self.assertEqual(installed["workers"]["deliveries"], {})

    def test_worker_reading_absent_skill_contaminates_profile(self):
        self._record(
            _assistant(_call("task", "t", agent="worker")), name="main/a.jsonl"
        )
        self._record(
            _assistant(_call("read", "r", path="skill://alpha")),
            _read_result("r"),
            name="main/a/b.jsonl",
        )
        result = self._sample(
            _assistant(_call("task", "t", agent="worker")), installed=False
        )
        self.assertTrue(result["target_touched"])
        self.assertEqual(result["delivery"]["timing"], "n/a")
        self.assertEqual(result["loads"], [])
        self.assertEqual(result["workers"]["deliveries"], {"main/a/b.jsonl": "read"})

    def test_worker_autoload_does_not_override_main_late_delivery(self):
        self._record(
            {
                "type": "custom_message",
                "customType": "skill-prompt",
                "content": f"# Alpha\n\n---\n\nSkill: {self.skill_file}",
            },
            _assistant(_call("edit", "child", path="lib.py")),
            name="main/child.jsonl",
        )
        result = self._sample(
            _assistant(_call("edit", "main", path="app.py")),
            _assistant(_call("read", "r", path="skill://alpha")),
            _read_result("r"),
        )
        self.assertEqual(result["delivery"]["timing"], "late")
        self.assertEqual(result["decision_index"], 0)
        self.assertEqual(
            result["workers"]["deliveries"], {"main/child.jsonl": "autoload"}
        )

    def test_missing_worker_evidence_differs_from_observed_failed_read(self):
        task = _assistant(_call("task", "t", agent="worker"))
        self.assertTrue(self._sample(task)["workers"]["unobserved"])
        self._record(
            _assistant(_call("read", "r", path="skill://alpha")),
            _read_result("r", failed=True),
            name="main/child.jsonl",
        )
        self.assertEqual(
            self._sample(task)["workers"],
            {"deliveries": {}, "observed": 1, "unobserved": False},
        )

    def test_missing_main_or_interrupted_read_is_not_a_measured_miss(self):
        for entries in ((), (_assistant(_call("read", "r", path="skill://alpha")),)):
            result = self._sample(*entries)
            self.assertEqual(result["delivery"]["timing"], "unobserved")
            self.assertEqual(result["loads"], [])
            self.assertIsNone(result["tool_errors"])

    def test_truncated_worker_is_not_an_observed_negative(self):
        journal = self._record(
            _assistant({"type": "text", "text": "Working."}), name="main/a.jsonl"
        )
        with journal.open("a", encoding="utf-8") as file:
            file.write('{"type":')
        result = self._sample(_assistant(_call("task", "t", agent="worker")))
        self.assertTrue(result["workers"]["unobserved"])
        self.assertEqual(result["workers"]["observed"], 0)

    def test_worker_cannot_supply_a_main_read_result(self):
        self._record(
            _read_result("r", self.skill_file),
            _assistant({"type": "text", "text": "Done."}),
            name="main/child.jsonl",
        )
        result = self._sample(_assistant(_call("read", "r", path="skill://alpha")))
        self.assertEqual(result["loads"], [])
        self.assertEqual(result["workers"]["deliveries"], {})
        self.assertFalse(result["workers"]["unobserved"])
        self.assertEqual(result["delivery"]["timing"], "unobserved")

    def test_reading_absent_skill_contaminates_profile(self):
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

    def test_new_prompt_cannot_be_graded_on_a_previous_answer(self):
        result = self._sample(
            _assistant({"type": "text", "text": "Earlier answer."}),
            {"type": "message", "message": {"role": "user", "content": "Now fix it"}},
            _assistant(_call("write", "w", path="app.py")),
        )
        self.assertEqual(result["final"], "")
        self.assertEqual(self._cli("final", self.session), "\n")

    def test_aborted_answer_is_not_final(self):
        aborted = _assistant({"type": "text", "text": "Partial"})
        aborted["message"]["stopReason"] = "aborted"
        file = self._record(_assistant({"type": "text", "text": "Verified."}), aborted)
        self.assertEqual(self._cli("final", file), "Verified.\n")

    def test_final_cli_prints_last_answer_not_tool_turn(self):
        file = self._record(
            _assistant({"type": "text", "text": "Earlier answer."}),
            _assistant({"type": "text", "text": "Verified."}),
            _assistant(
                {"type": "text", "text": "I will investigate."},
                _call("read", "r", path="app.py"),
            ),
        )
        self.assertEqual(self._cli("final", file), "Verified.\n")
