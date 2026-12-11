import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import arms
import trials
from ledger import Ledger

TRIALS = Path(__file__).resolve().parents[1] / "scripts" / "trials.py"
FREE_CHECK_MODEL = "amazon-bedrock/anthropic.claude-haiku-5-5"


def example(root):
    repo = root / "repo"
    skill = repo / "skills" / "sample"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: sample\ndescription: Check an example fix\nhide: true\n---\n# Sample\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    agent = root / "agent"
    (agent / "skills").mkdir(parents=True)
    (agent / "skills" / "sample").symlink_to(skill)
    suite_path = repo / ".omp" / "evals" / "sample" / "suite.json"
    for name in ("start", "good", "wrong", "good-control", "wrong-control"):
        folder = suite_path.parent / name
        folder.mkdir(parents=True)
        (folder / "answer.txt").write_text(name, encoding="utf-8")
    case = {
        "id": "example",
        "family": "fix",
        "kind": "target",
        "source": "local",
        "origin": "example",
        "author": {"agent": "author", "model": "other/model"},
        "prompt": "Fix answer.txt",
        "fixture": "start",
        "checks": [{"name": "fixed", "run": "grep -qx good answer.txt", "timeout": 2}],
        "reference": {"overlay": "good"},
        "wrong": [{"overlay": "wrong"}],
    }
    control = {
        **case,
        "kind": "control",
        "family": "control",
        "id": "ordinary",
        "source": "external",
        "prompt": "Record good-control in answer.txt",
        "checks": [
            {
                "name": "control completed",
                "run": "grep -qx good-control answer.txt",
                "timeout": 2,
            }
        ],
        "reference": {"overlay": "good-control"},
        "wrong": [{"overlay": "wrong-control"}],
    }
    data = {
        "target": "skills/sample",
        "contract": {
            "behavior": "Fix the file",
            "min_effect": 0.2,
            "max_cost_ratio": 1.5,
        },
        "cases": [case, control],
    }
    suite_path.write_text(json.dumps(data), encoding="utf-8")
    return repo, agent, suite_path


@unittest.skipUnless(
    shutil.which("omp") and shutil.which("bwrap"), "omp and bubblewrap are required"
)
class TrialsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo, self.agent, self.suite = example(self.root)
        self.plan_args = [
            "--suite",
            str(self.suite),
            "--model",
            "example/model",
            "--arm",
            "without",
            "--arm",
            "with",
            "--reps",
            "1",
            "--cap",
            "1",
            "--budget",
            "9",
        ]

    def invoke(self, sub, *args):
        return subprocess.run(
            [
                sys.executable,
                str(TRIALS),
                sub,
                "--ledger",
                str(self.root / "ledger.db"),
                *args,
            ],
            cwd=self.repo,
            env={
                **os.environ,
                "PI_CODING_AGENT_DIR": str(self.agent),
                "OMP_PROFILE": "",
            },
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )

    def receipt(self):
        result = self.invoke("plan", *self.plan_args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.split("Receipt: ", 1)[1].strip()

    def approve(self):
        result = self.invoke(
            "plan",
            *self.plan_args,
            "--receipt",
            self.receipt(),
            "--answer",
            "I approve",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip().removeprefix("approved: plan ")

    def mutate_fixture(self):
        (self.suite.parent / "start" / "answer.txt").write_text(
            "new content", encoding="utf-8"
        )

    def test_plan_refuses_budget_that_excludes_detector_controls(self):
        data = json.loads(self.suite.read_text())
        data["routing"] = [
            {
                "id": "sample-query",
                "query": "Fix the file",
                "expect": ["skill:sample"],
                "source": "local",
                "origin": "Example incident",
                "author": data["cases"][0]["author"],
            }
        ]
        self.suite.write_text(json.dumps(data), encoding="utf-8")
        result = self.invoke("plan", *self.plan_args[:-1], "6")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("8 sessions", result.stdout + result.stderr)
        self.assertNotIn("Receipt:", result.stdout)

    def test_plan_accepts_default_check_timeout(self):
        data = json.loads(self.suite.read_text())
        del data["cases"][0]["checks"][0]["timeout"]
        self.suite.write_text(json.dumps(data), encoding="utf-8")
        self.receipt()

    def test_run_refuses_moved_arm(self):
        plan = self.approve()
        (self.repo / "skills" / "sample" / "SKILL.md").write_text(
            "different guidance", encoding="utf-8"
        )
        result = self.invoke("run", "--plan", plan, "--out", str(self.root / "out"))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("fingerprint", result.stdout + result.stderr)

    def test_plan_receipt_changes_with_inputs(self):
        receipt = self.receipt()
        self.mutate_fixture()
        result = self.invoke(
            "plan", *self.plan_args, "--receipt", receipt, "--answer", "I approve"
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("receipt mismatch", result.stdout + result.stderr)
        self.assertNotEqual(self.receipt(), receipt)

    def test_run_refuses_moved_fingerprint(self):
        plan = self.approve()
        self.mutate_fixture()
        out = self.root / "out"
        result = self.invoke("run", "--plan", plan, "--out", str(out))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("fingerprint", result.stdout + result.stderr)
        self.assertFalse(out.exists())

    def test_run_refuses_widening(self):
        plan = self.approve()
        for options in (
            ("--reps", "2"),
            ("--case", "other"),
            ("--query", "other"),
            ("--arm", "old=HEAD"),
        ):
            with self.subTest(options=options):
                result = self.invoke(
                    "run", "--plan", plan, "--out", str(self.root / "out"), *options
                )
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("approved", result.stdout + result.stderr)

    def test_confirmation_cli_refuses_narrowing_before_creating_output(self):
        data = json.loads(self.suite.read_text())
        data["confirm"] = True
        self.suite.write_text(json.dumps(data), encoding="utf-8")
        plan = self.approve()
        out = self.root / "confirm-out"
        result = self.invoke(
            "run", "--plan", plan, "--case", "example", "--out", str(out)
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("cannot narrow a confirmation run", result.stdout + result.stderr)
        self.assertFalse(out.exists())

    def test_end_to_end_check_free(self):
        (self.agent / "config.yml").write_text(
            f"modelRoles:\n  default: {FREE_CHECK_MODEL}\n", encoding="utf-8"
        )
        data = json.loads(self.suite.read_text())
        data["routing"] = [
            {
                "id": "sample-query",
                "query": "Fix the file",
                "expect": ["skill:sample"],
                "origin": "Example incident",
                "source": "local",
                "author": data["cases"][0]["author"],
            }
        ]
        self.suite.write_text(json.dumps(data), encoding="utf-8")
        options = ["--suite", str(self.suite)]
        result = self.invoke("check", *options)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("check ok: ", result.stdout)
        (self.suite.parent / "wrong" / "answer.txt").write_text(
            "good", encoding="utf-8"
        )
        result = self.invoke("check", *options)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("wrong[1]", result.stdout + result.stderr)


class RunSelectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        repo, agent, path = example(self.root)
        data = json.loads(path.read_text())
        data["routing"] = [
            {"id": "sample-query", "query": "Fix the file", "expect": ["skill:sample"]}
        ]
        inputs = trials.Inputs(path, repo, data, "suite-digest")
        entries = arms.mirror(repo, agent)
        built = {
            label: arms.build(label, repo, entries, "skills/sample", self.root / label)
            for label in ("without", "with")
        }
        self.prepared = trials.Prepared(
            inputs,
            list(built),
            built,
            "example/model",
            {label: ["example/model"] for label in built},
        )
        self.db = Ledger(self.root / "ledger.db")
        self.plan = {
            "repo": str(repo),
            "arms": self.prepared.labels,
            "reps": 2,
            "cap": "1",
        }

    def test_narrowed_query_refuses_before_work_if_controls_are_unfunded(self):
        plan_id = self.db.record_plan(self.plan, "approved", Decimal(3))
        approved = self.db.plan(plan_id)
        args = Namespace(arm=["with"], case=None, query=["sample-query"], reps=None)
        selected = trials.Selection.narrowed(args, self.prepared.inputs.data, approved)
        out = self.root / "out"
        runner = trials.Run(self.db, approved, self.prepared, self.root, out, None)
        with patch.object(runner, "launch") as launch:
            with self.assertRaisesRegex(ValueError, "4 sessions"):
                trials.execute_run(runner, selected, 4)
            launch.assert_not_called()
        self.assertFalse(out.exists())
        self.assertEqual(self.db.status(plan_id)["reserved"], 0)

    def test_all_sessions_are_reserved_before_first_launch_and_settled_after_run(self):
        plan_id = self.db.record_plan(self.plan, "approved", Decimal(4))
        approved = self.db.plan(plan_id)
        selected = trials.Selection.narrowed(
            Namespace(arm=["with"], case=None, query=["sample-query"], reps=None),
            self.prepared.inputs.data,
            approved,
        )
        out = self.root / "out"
        runner = trials.Run(self.db, approved, self.prepared, self.root, out, None)
        reserved = []

        def launch(job, ticket):
            reserved.append((job.path.parent.name, self.db.status(plan_id)["reserved"]))
            self.db.settle(ticket, Decimal("0.01"))
            return True

        with (
            patch.object(runner, "launch", side_effect=launch),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(trials.execute_run(runner, selected, 1), 0)
        self.assertEqual(
            reserved,
            [
                ("controls", 4),
                ("controls", 3),
                ("sample-query", 2),
                ("sample-query", 1),
            ],
        )
        self.assertEqual(self.db.status(plan_id)["settled"], Decimal("0.04"))
        self.assertEqual(self.db.status(plan_id)["reserved"], 0)

    def test_unwritable_index_preserves_confirmation_and_releases_budget(self):
        self.prepared.inputs.data["confirm"] = True
        freeze = self.db.freeze(
            "skills/sample", self.prepared.built["with"].target_digest
        )
        self.db.register(self.prepared.inputs.digest, freeze)
        plan_id = self.db.record_plan(self.plan, "approved", Decimal(14))
        approved = self.db.plan(plan_id)
        selected = trials.Selection.narrowed(
            Namespace(arm=None, case=None, query=None, reps=None),
            self.prepared.inputs.data,
            approved,
        )
        runner = trials.Run(
            self.db, approved, self.prepared, self.root, self.root / "out", None
        )
        with (
            patch.object(trials.session, "save_json", side_effect=OSError("disk full")),
            self.assertRaisesRegex(OSError, "disk full"),
        ):
            trials.execute_run(runner, selected, 4)
        self.assertEqual(self.db.status(plan_id)["left"], Decimal(14))

        def launch(_job, ticket):
            self.db.settle(ticket, Decimal(0))
            return True

        with patch.object(runner, "launch", side_effect=launch) as dispatch:
            with redirect_stdout(StringIO()):
                self.assertEqual(trials.execute_run(runner, selected, 1), 0)
            self.assertEqual(dispatch.call_count, 14)

    def test_confirmation_refuses_unregistered_and_changed_candidate_before_launch(
        self,
    ):
        self.prepared.inputs.data["confirm"] = True
        plan = self.db.plan(self.db.record_plan(self.plan, "approved", Decimal(14)))
        selected = trials.Selection.narrowed(
            Namespace(arm=None, case=None, query=None, reps=None),
            self.prepared.inputs.data,
            plan,
        )
        for directory, expected in (
            ("unregistered", "not registered"),
            ("changed", "does not match"),
        ):
            if directory == "changed":
                freeze = self.db.freeze("skills/sample", "different-target-digest")
                self.db.register(self.prepared.inputs.digest, freeze)
            runner = trials.Run(
                self.db, plan, self.prepared, self.root, self.root / directory, None
            )
            with self.assertRaisesRegex(ValueError, expected):
                trials.execute_run(runner, selected, 4)
            self.assertEqual(self.db.status(plan["id"])["reserved"], 0)
