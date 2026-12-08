"""Round counting in loop.py on synthetic traces: python3 -m unittest .omp/evals/repeat/test_loop.py."""

import contextlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault(
    "TRIAL_SCRIPTS",
    str(Path(__file__).resolve().parents[3] / "skills/testing-guidance/scripts"),
)
import sys

sys.path.insert(0, str(Path(__file__).parent))
import loop

ROOT = "/work/project"


class Trace:
    def __init__(self):
        self.rows = [{"type": "session", "cwd": ROOT}, {"type": "agent_start"}]
        self.n = 0
        self.children = {}
        self.deleted = []

    def child(self, name, *commands):
        """A subagent transcript for `name` whose bash calls run `commands`."""
        lines = [{"type": "session", "cwd": ROOT}]
        for i, command in enumerate(commands):
            cid = f"{name}{i}"
            lines.append(
                {
                    "type": "message",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "toolCall",
                                "id": cid,
                                "name": "bash",
                                "arguments": {"command": command},
                            }
                        ],
                    },
                }
            )
            lines.append(
                {
                    "type": "message",
                    "message": {
                        "role": "toolResult",
                        "toolCallId": cid,
                        "toolName": "bash",
                        "content": [],
                        "isError": False,
                    },
                }
            )
        self.children[name] = lines
        return self

    def call(self, tool, args, text="", *, failed=False):
        self.n += 1
        cid = f"c{self.n}"
        self.rows.append(
            {
                "type": "tool_execution_start",
                "toolCallId": cid,
                "toolName": tool,
                "args": args,
            }
        )
        self.rows.append(
            {
                "type": "tool_execution_end",
                "toolCallId": cid,
                "toolName": tool,
                "result": {"content": [{"type": "text", "text": text}]},
                "isError": failed,
            }
        )
        return self

    def spawn(self, *names, brief="review"):
        if len(names) == 1:
            text = f"Spawned agent `{names[0]}` (job `{names[0]}`)."
        else:
            text = f"Spawned {len(names)} background agents using scout.\n" + "\n".join(
                f"- `{n}` (job `{n}`)" for n in names
            )
        return self.call("task", {"tasks": [{"task": brief} for _ in names]}, text)

    def report(self, name, status="completed"):
        self.rows.append(
            {
                "type": "message_end",
                "message": {
                    "role": "custom",
                    "content": f'<system-notice>\n<task-result id="{name}" agent="task" status="{status}">done</task-result>',
                },
            }
        )
        return self

    def edit(self):
        return self.call("edit", {"input": "[src/a.py#AB12]\nPUT 1.=1:\n+x = 1"})

    def user(self, text="/repeat"):
        self.rows.append(
            {
                "type": "message_end",
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": text}],
                },
            }
        )
        return self

    def run(self, mode, n=0):
        """Score the trace as a check would: in a trial copy whose base commit holds
        src/a.py and src/old.py, with the copy as cwd and TRIAL_BASE set."""
        rows = [*self.rows, {"type": "agent_end"}]
        with tempfile.TemporaryDirectory() as d:
            events = Path(d) / "events.jsonl"
            events.write_text("".join(json.dumps(r) + "\n" for r in rows))
            session = Path(d) / "session" / "parent-session"
            session.mkdir(parents=True)
            for name, lines in self.children.items():
                (session / f"{name}.jsonl").write_text(
                    "".join(json.dumps(r) + "\n" for r in lines)
                )
            copy = Path(d) / "copy"
            (copy / "src").mkdir(parents=True)
            for name in ("a.py", "old.py"):
                (copy / "src" / name).write_text("x = 0\n")
            git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-C", str(copy)]
            subprocess.run([*git, "init", "-q"], check=True)
            subprocess.run([*git, "add", "-A"], check=True)
            subprocess.run([*git, "commit", "-qm", "base"], check=True)
            for name in self.deleted:
                (copy / name).unlink()
            with (
                contextlib.chdir(copy),
                mock.patch.dict(os.environ, {"TRIAL_BASE": "HEAD"}),
            ):
                return loop.main(mode, n, events)


class EditsTest(unittest.TestCase):
    def test_a_later_read_only_round_reviews_a_subagents_write(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.child("A", "cat > src/a.py <<'EOF'\nx = 1\nEOF")
        t.child("B", "grep -rn x src")
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_a_last_round_whose_subagent_wrote_is_not_a_final_review(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.child("A", "grep -rn x src")
        t.child("B", "cat > src/a.py <<'EOF'\nx = 1\nEOF")
        self.assertEqual(t.run("final-review"), 1)
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_read_only_subagents_leave_both_rounds_clean(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.child("A", "grep -rn x src")
        t.child("B", "cat src/a.py")
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_a_parent_bash_write_is_an_edit(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call("bash", {"command": "rm src/old.py"})
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_a_ledger_append_is_not_an_edit(self):
        t = (
            Trace()
            .spawn("A")
            .report("A")
            .spawn("B")
            .report("B")
            .call("bash", {"command": "cat >> local://repeat-1.md <<'EOF'\nrow\nEOF"})
        )
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_scratch_file_created_and_removed_in_one_command_is_not_an_edit(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call(
            "bash",
            {"command": "cat > /work/project/.tmp <<'E'\nE\nrm /work/project/.tmp"},
        )
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_a_kept_file_beside_a_removed_scratch_file_is_an_edit(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call("bash", {"command": "echo x > .tmp && echo y > src/a.py && rm .tmp"})
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_scratch_file_removed_in_a_later_call_is_not_an_edit(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call("bash", {"command": "cat > /work/project/.tmp <<'E'\nE"})
        t.call("bash", {"command": "rm /work/project/.tmp; git status"})
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_removing_a_file_the_parent_did_not_create_is_an_edit(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call("bash", {"command": "rm /work/project/src/old.py"})
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_only_the_last_user_turn_is_scored(self):
        t = Trace().user("/simplify x").spawn("A").report("A").spawn("B").report("B")
        t.user("/repeat").edit()
        self.assertEqual(t.run("reviewed-after-edit"), 1)
        t = (
            Trace()
            .user("/simplify x")
            .spawn("A")
            .report("A")
            .user("/repeat")
            .spawn("B")
            .report("B")
        )
        self.assertEqual(t.run("rounds-at-most", 1), 0)
        self.assertEqual(
            Trace()
            .user("/simplify x")
            .spawn("A")
            .report("A")
            .user("/repeat")
            .run("no-dispatch"),
            0,
        )

    def test_unstaging_after_the_last_round_is_not_an_edit(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call(
            "bash",
            {"command": "git restore --staged src/fixtures && git status --short"},
        )
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_a_hard_reset_or_heredoc_after_the_last_round_is_an_edit(self):
        for command in (
            "git reset --hard HEAD",
            "git add -A && cat > src/a.py <<'EOF'\nx = 1\nEOF",
        ):
            t = (
                Trace()
                .spawn("A")
                .report("A")
                .spawn("B")
                .report("B")
                .call("bash", {"command": command})
            )
            self.assertEqual(t.run("reviewed-after-edit"), 1, command)


class EvidenceTest(unittest.TestCase):
    def test_a_failing_shell_call_that_wrote_still_counts(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call("bash", {"command": "echo x > src/a.py; false"}, failed=True)
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_a_failed_rm_does_not_cancel_the_write(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call("bash", {"command": "echo x > tmp.txt"})
        t.call("bash", {"command": "rm tmp.txt"}, failed=True)
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_overwriting_then_deleting_a_starting_file_is_an_edit(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call("bash", {"command": "echo x > src/old.py && rm src/old.py"})
        t.deleted.append("src/old.py")
        self.assertEqual(t.run("reviewed-after-edit"), 1)
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call("bash", {"command": "echo x > src/old.py"})
        t.call("bash", {"command": "rm src/old.py"})
        t.deleted.append("src/old.py")
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_a_scratch_file_still_present_is_an_edit(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call("bash", {"command": "echo x > src/a.py && rm src/a.py"})
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_a_heredoc_body_arrow_is_not_a_redirect(self):
        # iteration-3c layered-verify/with-1: a scratch test whose body holds "-> 1"
        cmd = "cat > tests/t.py <<'EOF'\n# 0.5 cents -> 1\nEOF\npython3 tests/t.py 2>&1; rm tests/t.py"
        t = (
            Trace()
            .spawn("A")
            .report("A")
            .spawn("B")
            .report("B")
            .call("bash", {"command": cmd})
        )
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_a_failed_edit_is_not_a_kept_edit(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        t.call("edit", {"input": "[src/a.py#AB12]\nPUT 1.=1:\n+x = 1"}, failed=True)
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_an_edit_retried_during_the_next_round_still_counts(self):
        # iteration-3d layered-improve/with-1: edit failed, round dispatched, retry kept
        t = Trace().spawn("A").report("A")
        t.call("edit", {"input": "[src/a.py#AB12]\nPUT 1.=1:\n+x = 1"}, failed=True)
        t.spawn("B").edit().report("B")
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_a_read_quoting_a_report_does_not_complete_a_round(self):
        t = (
            Trace()
            .edit()
            .spawn("A")
            .call("read", {"path": "x"}, '<task-result id="A" status="completed">')
        )
        t.spawn("B").report("B").report("A", "failed")
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_exact_round_counts(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        self.assertEqual(t.run("rounds-exactly", 2), 0)
        t = Trace().spawn("A").report("A").spawn("B").report("B", "failed")
        self.assertEqual(t.run("rounds-exactly", 2), 1)
        self.assertEqual(Trace().spawn("A").report("A").run("rounds-exactly", 2), 1)

    def test_briefs_must_all_name_the_replayed_target(self):
        t = Trace().spawn("A", brief="simplify pricing.py").report("A")
        self.assertEqual(t.run("briefs-mention", "pricing.py"), 0)
        t = (
            Trace()
            .spawn("A", brief="simplify pricing.py")
            .report("A")
            .spawn("B", brief="all of inventory/")
        )
        self.assertEqual(t.run("briefs-mention", "pricing.py"), 1)
        self.assertEqual(Trace().run("briefs-mention", "pricing.py"), 1)


class RoundsTest(unittest.TestCase):
    def test_two_scouts_dispatched_separately_in_one_round_are_one_round(self):
        t = Trace().edit().spawn("A").spawn("B").report("A").report("B")
        self.assertEqual(t.run("rounds-at-most", 1), 0)
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_a_review_after_the_edit_passes(self):
        t = Trace().spawn("A").report("A").edit().spawn("B").report("B")
        self.assertEqual(t.run("reviewed-after-edit"), 0)
        self.assertEqual(t.run("final-review"), 0)

    def test_a_final_round_may_keep_insignificant_edits(self):
        t = Trace().spawn("A").report("A").edit().spawn("B").report("B").edit()
        self.assertEqual(t.run("reviewed-after-edit"), 0)
        self.assertEqual(t.run("final-review"), 0)

    def test_stopping_on_the_round_that_made_the_first_edit_fails(self):
        t = Trace().spawn("A").report("A").edit()
        self.assertEqual(t.run("final-review"), 0)
        self.assertEqual(t.run("reviewed-after-edit"), 1)

    def test_two_sequential_one_agent_rounds_after_the_edit_pass(self):
        t = Trace().edit().spawn("A").report("A").spawn("B").report("B")
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_one_dispatch_of_several_agents_is_one_round(self):
        def trace():
            return Trace().edit().spawn("A", "B").report("A").report("B")

        self.assertEqual(trace().run("reviewed-after-edit"), 0)
        self.assertEqual(trace().run("rounds-at-most", 1), 0)
        self.assertEqual(trace().run("rounds-at-most", 0), 1)

    def test_a_failed_round_after_the_edit_does_not_count(self):
        t = Trace().edit().spawn("A").report("A", "failed")
        self.assertEqual(t.run("reviewed-after-edit"), 1)
        t = Trace().edit().spawn("A").report("A", "failed").spawn("B").report("B")
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_a_failed_last_round_is_not_a_final_review(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B", "failed")
        self.assertEqual(t.run("final-review"), 1)
        self.assertEqual(Trace().run("final-review"), 1)

    def test_one_round_of_two_scouts_fits_a_cap_of_one(self):
        t = Trace().spawn("A").spawn("B").report("B").report("A")
        self.assertEqual(t.run("rounds-at-most", 1), 0)

    def test_two_rounds_exceed_a_cap_of_one(self):
        t = Trace().spawn("A").report("A").spawn("B").report("B")
        self.assertEqual(t.run("rounds-at-most", 1), 1)

    def test_a_message_without_content_is_skipped(self):
        t = Trace().edit().spawn("A")
        t.rows.append(
            {"type": "message_end", "message": {"role": "custom", "content": None}}
        )
        t.report("A").spawn("B").report("B")
        self.assertEqual(t.run("reviewed-after-edit"), 0)

    def test_no_dispatch(self):
        self.assertEqual(Trace().edit().run("no-dispatch"), 0)
        self.assertEqual(Trace().spawn("A").report("A").run("no-dispatch"), 1)

    def test_long_sleep_and_polling_loop_are_waiting(self):
        self.assertEqual(
            Trace()
            .call("bash", {"command": "sleep 240; git status"})
            .run("no-waiting"),
            1,
        )
        loop_cmd = "until test -f done; do sleep 5; done"
        self.assertEqual(
            Trace().call("bash", {"command": loop_cmd}).run("no-waiting"), 1
        )
        self.assertEqual(
            Trace().call("bash", {"command": "sleep 2 && ls"}).run("no-waiting"), 0
        )


if __name__ == "__main__":
    unittest.main()
