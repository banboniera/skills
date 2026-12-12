import os
import shutil
import socket
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import profiles
import session
from gateway import Gateway
from ledger import Ledger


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

    def test_prove_reference_passes_wrong_fails(self):
        self.case["checks"][0]["run"] = (
            'git show "$TRIAL_BASE:dir/AGENTS.md" | grep -q "repo guidance" && '
            'test -r "$TRIAL_OBSERVE" && test "$(cat answer.txt)" = fixed'
        )
        self.assertEqual(session.prove(self.case, self.suite, self.built), [])

    def test_prove_reports_check_passing_wrong_result(self):
        (self.suite / "wrong" / "answer.txt").write_text("fixed", encoding="utf-8")
        self.assertRegex(
            "\n".join(session.prove(self.case, self.suite, self.built)),
            r"example.*wrong\[1\].*no check failed",
        )

    def test_prove_requires_a_failure_not_an_unresolved_start(self):
        self.case["checks"][0]["run"] = (
            "test -f answer.txt || exit 125; grep -qx fixed answer.txt"
        )
        self.assertRegex(
            "\n".join(session.prove(self.case, self.suite, self.built)),
            r"example.*start.*no check failed",
        )

    def test_proof_setup_precedes_reference_overlay(self):
        self.case["setup"] = "echo setup > answer.txt"
        self.assertEqual(session.prove(self.case, self.suite, self.built), [])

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


class Meter:
    """Stand-in for the external provider; no inference is sent by the launcher."""

    def __init__(self, endpoint: Path):
        self.socket = endpoint

    models_yml = staticmethod(Gateway.models_yml)

    def issue(self, _cap, _models):
        return "trial-token"

    def revoke(self, _token):
        return Decimal("0.12")
