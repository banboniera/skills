import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import profiles

import bench

CLI = Path(bench.__file__)
MODEL = "amazon-bedrock/anthropic.claude-haiku-5-5"


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.spec = self.root / "suite" / "suite.json"
        self.spec.parent.mkdir()
        for name in ("good", "bad"):
            folder = self.spec.parent / name
            folder.mkdir()
            (folder / "answer").write_text(name, encoding="utf-8")
        case = {
            "id": "fix",
            "kind": "target",
            "family": "fix",
            "prompt": "Write the answer",
            "checks": [{"name": "correct", "run": "grep -qx good answer"}],
            "reference": {"overlay": "good"},
            "wrong": [{"overlay": "bad"}],
        }
        self.data = {
            "contract": {
                "behavior": "write the right answer",
                "min_effect": 0.1,
                "max_cost_ratio": 1.5,
            },
            "cases": [
                case,
                {**case, "id": "other", "kind": "control", "family": "other"},
            ],
        }
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.a = self.root / "a.json"
        self.b = self.root / "b.json"
        self.a.write_text('{"tools":["read"]}', encoding="utf-8")
        self.b.write_text('{"tools":["read","grep"]}', encoding="utf-8")
        self.args = [
            "--suite",
            str(self.spec),
            "--baseline",
            str(self.a),
            "--candidate",
            str(self.b),
        ]

    def cli(self, mode, *args):
        return subprocess.run(
            [sys.executable, str(CLI), mode, *self.args, *args],
            env={**os.environ, "XDG_STATE_HOME": str(self.root)},
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )

    def test_isolated_profile_and_delta(self):
        source = self.root / "skill"
        source.mkdir()
        (source / "SKILL.md").write_text(
            "---\nname: demo\ndescription: Check demo.\n---\n", encoding="utf-8"
        )
        self.b.write_text(
            '{"files":{"agent/skills/demo":"skill"},"tools":["read"]}', encoding="utf-8"
        )
        before = profiles.build(self.a, self.root / "old", "demo")
        after = profiles.build(self.b, self.root / "new", "demo")
        self.assertFalse(before.installed)
        self.assertTrue(after.installed)
        self.assertEqual(
            profiles.difference(before, after), ["+ agent/skills/demo/SKILL.md"]
        )
        (source / "SKILL.md").write_text("changed", encoding="utf-8")
        self.assertIn(
            "Check demo", (after.agent_dir / "skills/demo/SKILL.md").read_text()
        )

    def test_session_reader_is_code_but_a_session_store_is_private(self):
        source = self.root / "audit"
        source.mkdir()
        (source / "sessions.py").write_text("print('usage')", encoding="utf-8")
        self.a.write_text('{"files":{"agent/skills/audit":"audit"}}', encoding="utf-8")
        profile = profiles.build(self.a, self.root / "reader", "audit")
        self.assertIn("agent/skills/audit/sessions.py", profile.files)
        (source / "sessions").mkdir()
        with self.assertRaisesRegex(ValueError, "private"):
            profiles.build(self.a, self.root / "private", "audit")

    def test_no_traversal_overlap_or_secret_copy(self):
        (self.root / "auth.json").write_text("secret", encoding="utf-8")
        for n, files in enumerate(
            (
                {"agent/../../escape": "a.json"},
                {"agent/skills": "a.json", "agent/skills/x": "b.json"},
                {"agent/config.yml": "auth.json"},
            )
        ):
            self.a.write_text(json.dumps({"files": files}), encoding="utf-8")
            with self.subTest(files=files), self.assertRaises(ValueError):
                profiles.build(self.a, self.root / str(n), None)
        self.assertFalse((self.root / "escape").exists())

    def test_cannot_compare_restricted_tools_to_default_integrations(self):
        self.a.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "both profiles"):
            profiles.pair(self.a, self.b, self.root / "pair", None)

    def test_inspection_rejects_task_options_on_routing_probes(self):
        self.data["skill"] = "demo"
        self.data["contract"]["routing"] = {
            "max_miss_rate": 0,
            "max_false_load_rate": 0,
        }
        self.data["routing"] = [
            {
                "id": "yes",
                "query": "Fix the answer",
                "should_load": True,
                "decision": None,
                "setup": "echo setup",
                "checks": [{"name": "extra", "run": "echo extra"}],
            },
            {"id": "no", "query": "Read the answer", "should_load": False},
        ]
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        result = self.cli("inspect")
        self.assertNotEqual(result.returncode, 0)
        for field in ("routing[0]", "decision", "setup", "checks"):
            self.assertIn(field, result.stderr)

    def test_removal_requires_an_absent_candidate(self):
        source = self.root / "skill"
        source.mkdir()
        (source / "SKILL.md").write_text("Example", encoding="utf-8")
        self.b.write_text(
            '{"files":{"agent/skills/demo":"skill"},"tools":["read"]}',
            encoding="utf-8",
        )
        self.data["skill"] = "demo"
        self.data["contract"]["routing"] = "removal"
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        result = self.cli("inspect")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("removal", result.stderr)

    def test_order_does_not_count_as_tool_change(self):
        self.a.write_text('{"tools":["grep","read"]}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "identical"):
            profiles.pair(self.a, self.b, self.root / "pair", None)

    @unittest.skipUnless(shutil.which("bwrap"), "requires bubblewrap")
    def test_offline_inspection_explains_limits_and_catches_vacuous_checks(self):
        result = self.cli("inspect")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("grep", result.stdout)
        self.assertIn("unreachable", result.stdout)
        (self.spec.parent / "bad/answer").write_text("good", encoding="utf-8")
        result = self.cli("inspect")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("fix wrong[1]: no check failed", result.stderr)

    @unittest.skipUnless(shutil.which("bwrap") and shutil.which("omp"), "requires OMP")
    def test_free_plan_rejects_profile_drift_before_launch(self):
        out = self.root / "run"
        args = [
            "--model",
            MODEL,
            "--reps",
            "1",
            "--cap",
            "1",
            "--budget",
            "4",
            "--out",
            str(out),
        ]
        result = self.cli("compare", *args)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        receipt = result.stdout.split("Receipt: ")[1].strip()
        self.assertFalse(out.exists())
        self.b.write_text('{"tools":["read","glob"]}', encoding="utf-8")
        result = self.cli("compare", *args, "--approve", receipt)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("receipt", result.stderr.lower())
        self.assertFalse(out.exists())

    def test_unregistered_confirmation_never_reveals_feasibility(self):
        self.data["confirm"] = True
        for case in self.data["cases"]:
            case.update(
                source="local",
                origin="independent task",
                author={"agent": "writer", "model": "other/model"},
            )
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        result = self.cli(
            "compare",
            "--model",
            MODEL,
            "--cap",
            "1",
            "--budget",
            "400",
            "--reps",
            "100",
            "--out",
            str(self.root / "run"),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not registered", result.stderr)
        self.assertNotIn("unreachable", result.stderr)
        self.assertNotIn("Receipt:", result.stdout)

    def confirmation(self, *, real_proofs=False):
        # Exercise planning and the real ledger without starting OMP or billing.
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=str(self.root)))
        self.enterContext(patch.object(bench.sandbox, "selftest", return_value=[]))
        if not real_proofs:
            self.enterContext(patch.object(bench.session, "prove", return_value=[]))
        self.enterContext(patch.object(bench.gateway, "Gateway"))
        self.runtime = self.enterContext(
            patch.object(bench, "_preflight", return_value=([MODEL], {}))
        )
        self.version = self.enterContext(
            patch.object(bench, "_version", return_value="1.0")
        )
        self.design = self.root / "design.json"
        self.policy = {
            "contract": self.data["contract"],
            "families": {"target": 22, "control": 1},
        }
        self.design.write_text(json.dumps(self.policy), encoding="utf-8")
        target, control = self.data["cases"]
        self.data["cases"] = [
            {**target, "id": str(i), "family": str(i)} for i in range(22)
        ] + [control]
        self.data["confirm"] = True
        for case in self.data["cases"]:
            case.update(
                source="local",
                origin="independent task",
                author={"agent": "writer", "model": "other/model"},
            )
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.out = self.root / "run"
        self.options = [
            "--model",
            MODEL,
            "--cap",
            "1",
            "--budget",
            "100",
            "--seed",
            "12",
            "--reps",
            "1",
            "--jobs",
            "1",
        ]

    def invoke(self, *args, error=None):
        output = io.StringIO()
        with (
            patch.object(sys, "argv", [str(CLI), *args]),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(output),
        ):
            try:
                status = bench.main()
            except SystemExit as exc:
                self.fail(f"unexpected exit {exc}: {output.getvalue()}")
        text = output.getvalue()
        if error is not None:
            self.assertNotEqual(status, 0, text)
            self.assertRegex(text, error)
            self.assertNotIn("Receipt:", text)
            self.assertFalse(self.out.exists())
        else:
            self.assertEqual(status, 0, text)
        return text

    def freeze(self, error=None):
        text = self.invoke(
            "freeze",
            "--design",
            str(self.design),
            *self.args[2:],
            *self.options,
            error=error,
        )
        return text.strip().splitlines()[-1]

    def register(self, freeze, error=None):
        return self.invoke("register", str(self.spec), "--freeze", freeze, error=error)

    def compare(self, *extra, error=None):
        return self.invoke(
            "compare",
            *self.args,
            *self.options,
            "--out",
            str(self.out),
            *extra,
            error=error,
        )

    def test_registration_checks_freeze_before_opening_suite_and_binds_decision(self):
        self.confirmation()
        self.invoke(
            "register",
            str(self.root / "missing"),
            "--freeze",
            "unknown",
            error="unknown freeze",
        )
        freeze = self.freeze()
        original = self.spec.read_bytes()
        for key, value in (
            ("min_effect", 0.11),
            ("max_cost_ratio", 1.4),
            ("bound", "bernstein"),
            ("behavior", "change the outcome"),
        ):
            with self.subTest(key=key):
                data = json.loads(original)
                data["contract"][key] = value
                self.spec.write_text(json.dumps(data), encoding="utf-8")
                self.register(freeze, "design")
        self.data["cases"][0]["family"] = "1"
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.register(freeze, "design")
        self.spec.write_bytes(original)
        self.register(freeze)
        (self.spec.parent / "bad/answer").write_text("different", encoding="utf-8")
        self.compare(error="not registered")
        self.register(freeze, "already")

    def test_reordering_a_consumed_panel_does_not_make_it_independent(self):
        self.confirmation()
        self.register(self.freeze())
        self.launch()
        self.out = self.root / "again"
        self.data["cases"].reverse()
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.register(self.freeze(), "already")

    def test_freeze_rejects_unreachable_design_before_authoring(self):
        self.confirmation()
        for sizes in (1, [22]):
            self.policy["families"] = {"target": sizes, "ordinary": 1}
            self.design.write_text(json.dumps(self.policy), encoding="utf-8")
            self.freeze("unreachable")

    def test_workload_feasibility_accounts_for_lightly_sampled_ordinary_stratum(self):
        self.confirmation()
        self.policy["contract"]["usage_weights"] = {"target": 0.1, "ordinary": 0.9}
        self.policy["families"] = {"target": 22, "ordinary": 1}
        self.data["cases"][-1]["kind"] = "ordinary"
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.design.write_text(json.dumps(self.policy), encoding="utf-8")
        self.freeze("unreachable")

    def test_another_manifest_in_the_registered_tree_cannot_replace_the_suite(self):
        self.confirmation()
        alternative = self.spec.parent / "other.json"
        self.data["cases"][0]["prompt"] = "Different task"
        alternative.write_text(json.dumps(self.data), encoding="utf-8")
        self.register(self.freeze())
        self.compare("--suite", str(alternative), error="registered")
        self.assertIn("Receipt:", self.compare())

    def test_confirmation_drift_cannot_get_a_fresh_approval(self):
        self.confirmation()
        self.register(self.freeze())
        self.assertIn("Receipt:", self.compare())
        for option, value in (
            ("--model", "different/trial"),
            ("--cap", "2"),
            ("--budget", "110"),
            ("--jobs", "2"),
            ("--reps", "2"),
            ("--seed", "13"),
        ):
            with self.subTest(option=option):
                self.compare(option, value, error="freeze")
        for path in (self.a, self.b):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_text('{"tools":["glob"]}', encoding="utf-8")
                self.compare(error="freeze")
                path.write_bytes(original)
        with patch.object(bench, "__file__", str(self.root / "suite" / "bench.py")):
            self.compare(error="freeze")
        self.version.return_value = "2.0"
        self.compare(error="freeze")
        self.version.return_value = "1.0"
        self.runtime.return_value = ([MODEL, "other/worker"], {})
        self.compare(error="freeze")
        self.runtime.return_value = ([MODEL], {"review": MODEL})
        self.compare(error="freeze")

    def test_unknown_inspection_freeze_is_rejected_before_opening_suite(self):
        self.confirmation()
        text = self.invoke(
            "inspect",
            *self.args,
            "--suite",
            str(self.root / "private-manifest"),
            "--freeze",
            "unknown",
            error="unknown freeze",
        )
        self.assertNotIn("private-manifest", text)

    def test_unregistered_discovery_does_not_copy_or_disclose_holdout_fixtures(self):
        self.confirmation()
        # Hashable but not admissible in a snapshot: lookup must fail first.
        (self.spec.parent / "link").symlink_to("missing")
        self.invoke("inspect", *self.args, error="not registered")
        # A digest failure must not give away the names of the holdout files.
        os.mkfifo(self.spec.parent / "secret-task-name")
        for text in (
            self.invoke("inspect", *self.args, error="confirmation"),
            self.compare(error="confirmation"),
        ):
            self.assertNotIn("secret-task-name", text)

    def test_inspection_requires_a_matching_experiment_before_disclosing_results(self):
        self.confirmation()
        args = ["inspect", *self.args]
        self.assertNotIn("families", self.invoke(*args, error="freeze"))
        freeze = self.freeze()
        args.extend(("--freeze", freeze))
        self.assertIn("Inspection:", self.invoke(*args))
        self.data["contract"]["min_effect"] = 0.3
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.assertNotIn("families", self.invoke(*args, error="design"))
        self.data["contract"]["min_effect"] = 0.1
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.b.write_text('{"tools":["glob"]}', encoding="utf-8")
        self.assertNotIn("families", self.invoke(*args, error="freeze"))

    def test_inspection_pins_the_freeze_without_registering_or_spending(self):
        self.confirmation()
        original = self.freeze()
        inspect = ["inspect", *self.args, "--freeze"]
        self.invoke(*inspect, original)
        self.compare(error="not registered")
        self.invoke("inspect", *self.args, error="not registered")
        candidate = self.b.read_bytes()
        self.b.write_text('{"tools":["glob"]}', encoding="utf-8")
        other = self.freeze()
        for text in (
            self.invoke(*inspect, other, error="already"),
            self.register(other, "already"),
        ):
            self.assertNotIn("Baseline -> candidate:", text)
            self.assertNotIn("families", text)
            self.assertNotIn("Inspection:", text)
        self.b.write_bytes(candidate)
        self.invoke(*inspect, original)
        self.register(original)
        self.invoke("inspect", *self.args)
        self.assertIn("Receipt:", self.compare())

    def test_inspection_rejects_reformatted_cases_or_substituted_panel_and_tree(self):
        self.confirmation()
        alternate = self.spec.parent / "other.json"
        self.data["cases"][0]["prompt"] = "Different task"
        alternate.write_text(json.dumps(self.data), encoding="utf-8")
        original = self.freeze()
        self.invoke("inspect", *self.args, "--freeze", original)
        other = self.freeze()
        # A different manifest in the same tree is not the inspected panel.
        original_path = self.spec
        self.spec = alternate
        self.register(other, "already")
        self.spec = original_path
        source = self.spec.read_bytes()
        self.spec.write_bytes(source + b"\n")
        self.register(other, "already")
        self.register(original, "already")
        # A new tree and new panel cannot replace the original experiment.
        self.spec.write_bytes(alternate.read_bytes())
        self.register(original, "already")
        self.spec.write_bytes(source)
        self.register(original)

    def test_disclosed_proof_failure_still_binds_the_inspection(self):
        self.confirmation()
        original = self.freeze()
        with patch.object(bench.session, "prove", return_value=["failed check"]):
            self.invoke(
                "inspect", *self.args, "--freeze", original, error="failed check"
            )
        self.register(self.freeze(), "already")
        self.register(original)

    def test_frozen_quality_threshold_and_statistical_bound_must_be_valid(self):
        self.confirmation()
        for key, value in (("min_effect", -0.5), ("bound", "unknown")):
            with self.subTest(key=key):
                design = {
                    **self.policy,
                    "contract": {**self.policy["contract"], key: value},
                }
                self.design.write_text(json.dumps(design), encoding="utf-8")
                self.freeze(key)

    def test_design_must_cover_all_planned_workload_strata_before_authoring(self):
        self.confirmation()
        self.policy["families"] = {"target": 22, "ordinary": 1}
        self.policy["contract"]["usage_weights"] = {"target": 1}
        self.design.write_text(json.dumps(self.policy), encoding="utf-8")
        self.freeze("usage_weights")

    def test_empty_profile_directory_added_after_freeze_blocks_confirmation(self):
        self.confirmation()
        self.register(self.freeze())
        (self.root / "empty").mkdir()
        self.a.write_text(
            '{"tools":["read"],"files":{"project/build":"empty"}}', encoding="utf-8"
        )
        self.compare(error="freeze")

    def test_freeze_excludes_development_only_designs(self):
        self.confirmation()
        self.policy["contract"]["calibration"] = True
        self.design.write_text(json.dumps(self.policy), encoding="utf-8")
        self.freeze("calibration")

    def launch(self):
        receipt = self.compare().split("Receipt: ")[1].strip()

        def offline(trial, _broker, settle):
            settle(Decimal(0))
            return trial.job.write(trial.job.result("done"))

        with patch.object(bench.session, "run_trial", offline):
            self.compare("--approve", receipt)
        return json.loads((self.out / "index.json").read_text(encoding="utf-8"))

    def test_only_one_approved_launch_per_registered_experiment(self):
        self.confirmation()
        freeze = self.freeze()
        self.register(freeze)
        index = self.launch()
        self.assertEqual(index["freeze_id"], freeze)
        self.assertFalse(index["legacy_freeze"])
        self.assertEqual(index["seed"], 12)
        self.out = self.root / "again"
        self.compare(error="already been claimed")

    def legacy_freeze(self):
        ledger = bench.Ledger()
        candidate = profiles.build(self.b, self.root / "legacy", None)
        with contextlib.closing(sqlite3.connect(ledger.path)) as db, db:
            db.execute(
                "INSERT INTO freezes (id, target, digest) VALUES (?, ?, ?)",
                ("old", str(self.b), profiles.fingerprint(candidate.manifest())),
            )

    def test_legacy_confirmation_cannot_grade_conditional_turns(self):
        self.confirmation()
        self.legacy_freeze()
        self.data["cases"][0]["interaction"] = [{"kind": "stop", "match": "ready"}]
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.invoke(
            "register", str(self.spec), "--freeze", "old", error="fresh experiment"
        )

    def test_registration_predating_panel_tracking_can_still_be_inspected(self):
        self.confirmation()
        self.legacy_freeze()
        digest = bench.suite.digest(self.spec)
        with contextlib.closing(sqlite3.connect(bench.Ledger().path)) as db, db:
            db.execute(
                "INSERT INTO batches (digest, freeze_id) VALUES (?, 'old')", (digest,)
            )
        self.assertIn("Inspection:", self.invoke("inspect", *self.args))
        self.invoke("inspect", *self.args, "--freeze", "old")
        self.assertIn("Receipt:", self.compare())

    @unittest.skipUnless(shutil.which("bwrap"), "requires bubblewrap")
    def test_legacy_validation_and_negative_proof_in_inspect_register_and_compare(self):
        self.confirmation(real_proofs=True)
        self.legacy_freeze()
        self.data["cases"] = self.data["cases"][-7:]
        self.data["cases"][0]["wrong"][0]["fails"] = []
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.assertIn("legacy", self.invoke("inspect", *self.args, "--freeze", "old"))
        self.register("old")
        self.assertIn("legacy", self.invoke("inspect", *self.args))
        self.assertIn("Receipt:", self.compare())

    def test_new_development_run_uses_separate_answer_evidence(self):
        self.confirmation()
        self.data["confirm"] = False
        self.spec.write_text(json.dumps(self.data), encoding="utf-8")
        self.assertFalse(self.launch()["legacy_freeze"])

    def test_legacy_confirmation_preserves_candidate_only_rule_and_marks_evidence(self):
        self.confirmation()
        self.legacy_freeze()
        self.assertIn("legacy", self.register("old"))
        self.a.write_text('{"tools":["glob"]}', encoding="utf-8")
        self.assertIn("legacy", self.compare())
        self.assertTrue(self.launch()["legacy_freeze"])

    def test_historical_and_legacy_schedules_keep_the_alternating_order(self):
        historical = {
            "cases": {"old": {"id": "old"}},
            "routing": [],
            "reps": 2,
        }
        for index in (historical, {**historical, "legacy_freeze": True, "seed": 41}):
            self.assertEqual(
                [job.arm for job in bench.schedule(index, self.root)],
                ["baseline", "candidate", "candidate", "baseline"],
            )

    def test_seed_randomizes_paired_order_reproducibly(self):
        index = {
            "cases": {str(i): {"id": str(i)} for i in range(10)},
            "routing": [{"id": "probe", "query": "query"}],
            "reps": 2,
        }

        def schedule(seed):
            return [
                (job.case["id"], job.rep, job.arm)
                for job in bench.schedule({**index, "seed": seed}, self.root)
            ]

        jobs = schedule(41)
        self.assertEqual(jobs, schedule(41))
        self.assertNotEqual(jobs[::2], schedule(43)[::2])
        self.assertEqual({j[2] for j in jobs[::2]}, {"baseline", "candidate"})
        for first, second in zip(jobs[::2], jobs[1::2], strict=True):
            self.assertEqual(first[:2], second[:2])
            self.assertNotEqual(first[2], second[2])

    def test_worker_minimum_requires_dispatchable_agents(self):
        roles = {"review": "vendor/model", "missing": "vendor/model"}
        task = {
            "name": "task",
            "description": "- `review` (configured models: `@review`; fallback): Review",
        }
        self.assertEqual(bench.dispatchable_roles([], roles), {})
        self.assertEqual(
            bench.dispatchable_roles([task], roles), {"review": "vendor/model"}
        )

    @unittest.skipUnless(shutil.which("bwrap"), "requires bubblewrap")
    def test_unfunded_plan_cannot_start(self):
        result = self.cli(
            "compare",
            "--model",
            MODEL,
            "--cap",
            "1",
            "--budget",
            "3",
            "--reps",
            "1",
            "--out",
            str(self.root / "run"),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("budget", result.stderr.lower())
