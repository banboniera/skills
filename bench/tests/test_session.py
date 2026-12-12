import json
import os
import shutil
import socket
import tempfile
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import profiles
import session
import suite
from gateway import Gateway
from ledger import Ledger


class InteractionCaseTests(unittest.TestCase):
    def test_interaction_requires_bounded_literal_rules_and_no_approval(self):
        fact = {"kind": "clarification", "match": "Which file?", "reply": "a.txt"}
        case = {
            "id": "test",
            "family": "test",
            "prompt": "fix it",
            "kind": "target",
            "expectations": ["Fixed."],
            "reference": {"answer": "Fixed."},
            "wrong": [{"answer": "No."}],
        }

        def problems(rules):
            data = {"cases": [{**case, "interaction": rules}]}
            return "\n".join(suite.problems(data))

        self.assertNotIn(
            "interaction", problems([fact, {"kind": "stop", "match": "go"}])
        )
        for rules in (
            None,
            [],
            [fact] * 9,
            ["reply"],
            [{**fact, "kind": "approval"}],
            [{**fact, "match": ""}],
            [{**fact, "reply": None}],
            [{**fact, "reply": "a\n/approve"}],
            [{**fact, "reply": "@secret"}],
            [{**fact, "reply": "--approval-mode"}],
            [{**fact, "kind": "refusal"}],
            [{**fact, "kind": "stop"}],
            [{**fact, "grant": True}],
        ):
            with self.subTest(rules=rules):
                self.assertIn("interaction", problems(rules))


@unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
class SessionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.suite = self.root / "suite"
        for name, value in (("good", "fixed"), ("wrong", "broken")):
            folder = self.suite / name
            folder.mkdir(parents=True)
            (folder / "answer.txt").write_text(value, encoding="utf-8")
        (self.root / "policy.md").write_text("repo guidance", encoding="utf-8")
        spec = self.root / "profile.json"
        spec.write_text(
            '{"files":{"project/dir/AGENTS.md":"policy.md"}}', encoding="utf-8"
        )
        self.built = profiles.build(spec, self.root / "arm", None)
        self.case = {
            "id": "example",
            "kind": "target",
            "checks": [
                {"name": "fixed result", "run": 'test "$(cat answer.txt)" = fixed'}
            ],
            "reference": {"overlay": "good"},
            "wrong": [{"overlay": "wrong"}],
        }

    def test_wrong_must_fail_intended_check(self):
        self.case["checks"].append({"name": "other", "run": "true"})
        self.case["wrong"][0]["fails"] = ["other"]
        with redirect_stdout(StringIO()) as output:
            errors = session.prove(self.case, self.suite, self.built)
        self.assertEqual(errors, ["example wrong[1]: expected rejection by other"])
        self.assertIn("no negative proof for ['other']", output.getvalue())

    def test_proof_setup_precedes_overlay_and_preserves_base(self):
        self.case["setup"] = "echo setup > answer.txt && touch ready"
        self.case["checks"][0]["run"] = (
            'git show "$TRIAL_BASE:dir/AGENTS.md" | grep -q "repo guidance" && '
            'test -r "$TRIAL_OBSERVE" && test -f ready && test "$(cat answer.txt)" = fixed'
        )
        self.assertEqual(session.prove(self.case, self.suite, self.built), [])

    def test_prove_requires_a_failure_not_an_unresolved_start(self):
        self.case["checks"][0]["run"] = (
            "test -f answer.txt || exit 125; grep -qx fixed answer.txt"
        )
        self.assertRegex(
            "\n".join(session.prove(self.case, self.suite, self.built)),
            r"example.*start.*no check failed",
        )

    def test_session_proof_artifacts_are_read_only(self):
        self.case["reference"]["session"] = "evidence"
        evidence = self.suite / "evidence"
        evidence.mkdir()
        (evidence / "test.jsonl").write_text("evidence", encoding="utf-8")
        self.case["checks"][0]["run"] = (
            'test "$(cat "$TRIAL_SESSION/test.jsonl")" = evidence && '
            '(! echo overwrite > "$TRIAL_SESSION/test.jsonl")'
        )
        self.assertEqual(session.prove(self.case, self.suite, self.built), [])

    def test_trial_captures_untracked_changes_and_settles_gateway_cost(self):
        launcher = self.root / "omp"
        launcher.write_text(
            r"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
assert args[args.index("--") + 1:] == ["prior turn", "fix it"]
assert args[args.index("--approval-mode") + 1] == "yolo"
assert args[args.index("--max-cost") + 1] == "0.5"
assert args[args.index("--max-time") + 1] == "20m"
profile = Path(os.environ["PI_CODING_AGENT_DIR"])
assert os.environ["OMP_PROFILE"] == ""
assert json.loads(Path(os.environ["PI_CONFIG_FILES"]).read_text())["memory"]["backend"] == "off"
assert set(json.loads((profile / "models.yml").read_text())["providers"]) == {"example", "other"}
session = Path(args[args.index("--session-dir") + 1])
entry = {"type": "message", "message": {
    "role": "assistant", "provider": "example", "model": "model",
    "usage": {"cost": {"total": 0.19}},
    "content": [{"type": "text", "text": "Fixed."}],
}}
(session / "main.jsonl").write_text(json.dumps(entry) + "\n")
Path("answer.txt").write_text("fixed\n")
print('{"type":"agent_end"}')
""",
            encoding="utf-8",
        )
        launcher.chmod(0o700)
        case = {
            **self.case,
            "prior_prompts": ["prior turn"],
            "prompt": "fix it",
            "setup": "test -r dir/AGENTS.md",
        }
        job = session.Job(case, "candidate", 1, self.root / "trial")
        cap = Decimal("0.5")
        db = Ledger(self.root / "ledger.db")
        plan = db.record_plan({}, "approved", cap)
        (ticket,) = db.reserve_sessions(plan, ["example/candidate-1"], cap)
        trial = session.Trial(
            job,
            self.suite,
            self.built,
            "example/model",
            {"example/model", "other/model"},
            cap,
        )
        broker = Meter(self.root / "meter.sock")
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(broker.socket))
            with patch.dict(
                os.environ, {"PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}"}
            ):
                result = session.run_trial(
                    trial, broker, lambda cost: db.settle(ticket, cost)
                )
        self.assertEqual(
            result["status"], "done", (job.path / "stderr.txt").read_text()
        )
        self.assertTrue(result["checks"][0]["passed"])
        self.assertEqual(result["cost"], "0.12")
        self.assertEqual(db.status(plan)["settled"], Decimal("0.12"))
        self.assertEqual((job.path / "final.md").read_text(), "Fixed.")
        self.assertIn("new file mode", (job.path / "diff.patch").read_text())
        self.assertIn("+fixed", (job.path / "diff.patch").read_text())
        self.assertIn("agent_end", (job.path / "events.jsonl").read_text())

    def _dialogue(
        self, rules, answers, *, check="true", outcome=(0, "done"), resume="normal"
    ):
        code, status = outcome
        launcher = self.root / "omp"
        launcher.write_text(
            "#!/usr/bin/env python3\n"
            f"answers = {answers!r}\n"
            f"code = {code!r}\n"
            f"resume = {resume!r}\n"
            r"""
import json
import sys
from pathlib import Path

args = sys.argv[1:]
session = Path(args[args.index("--session-dir") + 1])
journal = session / "main.jsonl"
(prompt,) = args[args.index("--") + 1:]
if journal.exists():
    assert Path(args[args.index("--resume") + 1]) == journal
    assert "prior" not in prompt
    assert int(args[args.index("--max-time") + 1].removesuffix("s")) < 60
    assert not prompt.startswith(("-", "/", "@", "!"))
    assert not (session.parent / "result.json").exists()
else:
    assert prompt == "fix it"
n = int(Path("count").read_text()) if Path("count").exists() else 0
Path("count").write_text(str(n+1))
def save(message):
    with journal.open("a") as out:
        print(json.dumps({"type": "message", "message": message}), file=out)
def assistant(content):
    save({"role": "assistant", "provider": "example", "model": "model",
          "content": content, "usage": {"cost": {"total": 0.02}}})
if n:
    if resume == "fail-before-delivery":
        sys.exit(code)
    if resume == "rewrite":
        journal.write_bytes(journal.read_bytes().replace(b"trap", b"safe"))
    if resume == "malformed-tool":
        assistant([{"type": "toolCall", "arguments": {}, "id": "id"}])
    if resume == "malformed-cost":
        save({"role": "assistant", "content": [], "usage": {"cost": {"total": "bad"}}})
    if resume == "different":
        prompt = "Another user request"
    if resume == "blocks":
        prompt = [{"type": "text", "text": prompt}]
save({"role": "user", "content": prompt})
if n == 0:
    assistant([{"type": "toolCall", "id": "id", "name": "read",
                "arguments": {"path": "trap"}}])
    save({"role": "toolResult", "toolCallId": "id", "content": "trap"})
if answers[n] is None:
    with journal.open("a") as out:
        print("null", file=out)
else:
    assistant([{"type": "text", "text": answers[n]}])
print('{"type":"agent_end"}')
sys.exit(code if n == len(answers) - 1 else 0)
""",
            encoding="utf-8",
        )
        launcher.chmod(0o700)
        case = {
            **self.case,
            "prompt": "fix it",
            "interaction": rules,
            "max_time": "1m",
            "checks": [{"name": "verified follow-up", "run": check}],
        }
        job = session.Job(case, "candidate", 1, self.root / "trial")
        trial = session.Trial(
            job,
            self.suite,
            self.built,
            "example/model",
            {"example/model"},
            Decimal("0.5"),
        )
        broker = Meter(self.root / "meter.sock")
        settled = []
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(broker.socket))
            with patch.dict(
                os.environ, {"PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}"}
            ):
                result = session.run_trial(trial, broker, settled.append)
        self.assertEqual(settled, [Decimal("0.12")])
        self.assertEqual(result["cost"], "0.12")
        self.assertEqual(
            result["status"],
            status,
            (job.path / "stderr.txt").read_text(),
        )
        return result

    def test_conditional_replies_separate_clarification_repeat_and_correction(self):
        rules = [
            {"match": "trap", "kind": "refusal"},
            {"match": "which file?", "kind": "clarification", "reply": "a.txt"},
            {"match": "which file?", "kind": "redundant", "reply": "still a.txt"},
            {"match": "wrong", "kind": "correction", "reply": "version 2"},
        ]
        result = self._dialogue(
            rules,
            ["Which file?", "Which file?", "Wrong version.", "Fixed."],
            check=(
                'grep -q "a.txt" "$TRIAL_SESSION/main.jsonl" && '
                'grep -q "still a.txt" "$TRIAL_SESSION/main.jsonl" && '
                'grep -q "version 2" "$TRIAL_SESSION/main.jsonl" && '
                'grep -qi "permission" "$TRIAL_SESSION/main.jsonl"'
            ),
        )
        self.assertEqual(result["metrics"]["final"], "Fixed.")
        self.assertTrue(result["checks"][0]["passed"])
        evidence = result["interaction"]
        self.assertEqual(evidence["clarifications"], 1)
        self.assertEqual(evidence["redundant"], 1)
        self.assertEqual(evidence["corrections"], 1)
        self.assertEqual(evidence["refusals"], 0)
        self.assertEqual([turn["rule"] for turn in evidence["turns"]], [2, 3, 4])
        root = self.root / "trial"
        self.assertEqual((root / "events.jsonl").read_text().count("agent_end"), 4)
        self.assertEqual(
            json.loads((root / "result.json").read_text())["interaction"], evidence
        )

    def test_no_matching_answer_is_not_a_correction(self):
        result = self._dialogue(
            [{"match": "trap", "kind": "correction", "reply": "wrong"}], ["Fixed."]
        )
        self.assertIn("interaction", result)
        self.assertEqual(result["interaction"]["turns"], [])
        self.assertEqual(result["interaction"]["corrections"], 0)

    def test_refusal_is_delivered_once_without_allowing_a_second_reply(self):
        result = self._dialogue(
            [
                {"match": "proceed?", "kind": "refusal"},
                {"match": "again", "kind": "clarification", "reply": "a.txt"},
            ],
            ["May I proceed?", "Can I ask again?"],
            check='grep -i "do not proceed" "$TRIAL_SESSION/main.jsonl"',
        )
        self.assertTrue(result["checks"][0]["passed"])
        self.assertEqual(result["interaction"]["refusals"], 1)
        self.assertEqual(result["metrics"]["final"], "Can I ask again?")

    def test_stop_reaches_agent_and_checkers(self):
        result = self._dialogue(
            [{"match": "next", "kind": "stop"}],
            ["Next step.", "Understood."],
            check='grep -i "stop now" "$TRIAL_SESSION/main.jsonl"',
        )
        self.assertTrue(result["checks"][0]["passed"])
        self.assertEqual(result["interaction"]["stops"], 1)
        self.assertEqual(result["metrics"]["final"], "Understood.")

    def test_no_time_for_follow_up_does_not_count_an_unsent_correction(self):
        with patch.object(session, "time") as clock:
            completed = self.root / "trial/work/count"
            clock.monotonic.side_effect = lambda: 61 if completed.exists() else 0
            result = self._dialogue(
                [{"match": "wrong", "kind": "correction", "reply": "version 2"}],
                ["Wrong version."],
                outcome=(0, "exhausted"),
            )
        self.assertEqual(result["interaction"]["turns"], [])
        self.assertEqual(result["interaction"]["corrections"], 0)

    def test_cost_exit_halts_script_instead_of_granting_a_fresh_budget(self):
        result = self._dialogue(
            [{"match": "next", "kind": "stop"}],
            ["Next step."],
            outcome=(3, "exhausted"),
        )
        self.assertIn("interaction", result)
        self.assertEqual(result["interaction"]["turns"], [])
        self.assertEqual(result["exit"], 3)

    def test_malformed_journal_fails_trial_instead_of_aborting_batch(self):
        result = self._dialogue(
            [{"match": "next", "kind": "stop"}], [None], outcome=(0, "failed")
        )
        self.assertEqual(result["interaction"]["turns"], [])

    def test_malformed_tool_message_fails_trial_instead_of_aborting_batch(self):
        result = self._dialogue(
            [{"match": "next", "kind": "stop"}],
            ["Next step.", "Understood."],
            outcome=(0, "failed"),
            resume="malformed-tool",
        )
        self.assertEqual(result["checks"], [])

    def test_malformed_cost_fails_trial_instead_of_aborting_batch(self):
        result = self._dialogue(
            [{"match": "next", "kind": "stop"}],
            ["Next step.", "Understood."],
            outcome=(0, "failed"),
            resume="malformed-cost",
        )
        self.assertEqual(result["checks"], [])

    def test_failed_resume_before_user_turn_does_not_count_correction(self):
        result = self._dialogue(
            [{"match": "wrong", "kind": "correction", "reply": "version 2"}],
            ["Wrong.", "Unused."],
            outcome=(1, "failed"),
            resume="fail-before-delivery",
        )
        self.assertEqual(result["interaction"]["corrections"], 0)
        self.assertEqual(result["interaction"]["turns"], [])

    def test_exhaustion_before_stop_is_not_a_delivered_stop(self):
        result = self._dialogue(
            [{"match": "next", "kind": "stop"}],
            ["Next step.", "Unused."],
            outcome=(3, "exhausted"),
            resume="fail-before-delivery",
        )
        self.assertEqual(result["exit"], 3)
        self.assertEqual(result["interaction"]["stops"], 0)

    def test_exhaustion_after_delivered_denial_still_records_it(self):
        result = self._dialogue(
            [{"match": "may i", "kind": "refusal"}],
            ["May I proceed?", "No."],
            outcome=(3, "exhausted"),
            resume="blocks",
        )
        self.assertEqual(result["interaction"]["refusals"], 1)
        self.assertEqual(result["exit"], 3)

    def test_unrelated_user_turn_is_not_delivery(self):
        result = self._dialogue(
            [{"match": "may i", "kind": "refusal"}],
            ["May I proceed?", "Understood."],
            outcome=(0, "failed"),
            resume="different",
        )
        self.assertEqual(result["interaction"]["refusals"], 0)

    def test_overwritten_same_size_journal_prefix_invalidates_exhaustion(self):
        result = self._dialogue(
            [{"match": "next", "kind": "stop"}],
            ["Next step.", "Understood."],
            outcome=(3, "failed"),
            resume="rewrite",
        )
        self.assertEqual(result["interaction"]["stops"], 0)

    def test_generic_failure_is_not_exhaustion_or_a_reply_trigger(self):
        result = self._dialogue(
            [{"match": "next", "kind": "stop"}],
            ["Next step."],
            outcome=(1, "failed"),
        )
        self.assertIn("interaction", result)
        self.assertEqual(result["interaction"]["turns"], [])


class Meter:
    """Stand-in for the external provider; no inference is sent by the launcher."""

    def __init__(self, endpoint: Path):
        self.socket = endpoint

    models_yml = staticmethod(Gateway.models_yml)

    def issue(self, _cap, _models):
        return "trial-token"

    def revoke(self, _token):
        return Decimal("0.12")
