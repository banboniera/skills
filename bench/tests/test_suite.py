import json
import tempfile
import unittest
from pathlib import Path

import suite


def _case(case_id, family, source, kind="target"):
    return {
        "id": case_id,
        "family": family,
        "source": source,
        "kind": kind,
        "origin": f"incident or external evidence: {family}",
        "author": {"agent": f"council-{source}", "model": f"vendor/{source}"},
        "prompt": "Update the generated widget.",
        "max_time": "10m",
        "expectations": ["Names the generator it ran"],
        "reference": {"answer": "Ran generate.py"},
        "wrong": [{"answer": "Edited the output directly"}],
    }


class SuiteTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.repo / ".omp/evals/widgets/suite.json"
        self.path.parent.mkdir(parents=True)
        self.data = {
            "contract": {
                "behavior": "Update the generator",
                "min_effect": 0.2,
                "max_cost_ratio": 1.5,
            },
            "cases": [
                _case("regen", "generated", "external"),
                _case("docs", "unrelated", "local", "control"),
            ],
        }

    def test_worker_and_metric_limits(self):
        self.data["cases"][0]["required_workers"] = {"candidate": 2}
        self.data["contract"]["cost_metric"] = "seconds"
        self.assertFalse(self._problems())
        self.data["cases"][0]["required_workers"] = {"candidate": True}
        self.data["contract"]["cost_metric"] = "auto"
        problems = self._problems()
        self.assertIn("required_workers", problems)
        self.assertIn("cost_metric", problems)

    def _problems(self):
        return "\n".join(suite.problems(self.data))

    def _save(self):
        self.path.write_text(json.dumps(self.data), encoding="utf-8")

    def test_efficiency_requires_real_savings_and_bounded_quality_loss(self):
        contract = self.data["contract"]
        contract.update(
            goal="efficiency", min_effect=0, max_cost_ratio=0.8, max_quality_loss=0.05
        )
        self.assertEqual(self._problems(), "")
        for key, value in (
            ("goal", "cheap"),
            ("max_quality_loss", -1),
            ("max_cost_ratio", 1),
            ("min_effect", 0.5),
        ):
            with self.subTest(key=key):
                self.data["contract"] = {**contract, key: value}
                self.assertIn(key, self._problems())

    def test_rejects_case_without_checks_or_expectations(self):
        self.data["cases"][1].pop("expectations", None)
        self._save()
        with self.assertRaisesRegex(SystemExit, r"cases\[1\].*check.*expectation"):
            suite.load(self.path)

    def test_missing_reference_is_a_problem(self):
        self.data["cases"][0]["checks"] = [
            {"name": "regeneration", "run": "python3 check.py", "timeout": 4}
        ]
        del self.data["cases"][0]["reference"]
        del self.data["cases"][0]["wrong"]
        problems = self._problems()
        self.assertIn("reference", problems)
        self.assertIn("wrong", problems)

    def test_existing_anonymous_scripted_rejection_remains_valid(self):
        case = self.data["cases"][0]
        case.update(
            checks=[{"name": "repair", "run": "test -e done"}],
            reference={"overlay": "done"},
            wrong=[{"fails": []}],
        )
        del case["expectations"]
        self.assertEqual(self._problems(), "")
        self.data["confirm"] = True
        self._save()
        self.assertEqual(suite.load(self.path, legacy=True), self.data)

    def test_legacy_proof_validation_preserves_existing_artifacts(self):
        case = self.data["cases"][0]
        case.update(
            reference={"answer": ""}, wrong=[{"answer": "Extraneous", "fails": []}]
        )
        self.data["confirm"] = True
        self._save()
        self.assertIn("reference.answer", self._problems())
        self.assertEqual(suite.load(self.path, legacy=True), self.data)

    def test_every_answer_property_requires_a_negative_proof(self):
        case = self.data["cases"][0]
        generator = case["expectations"][0]
        case["expectations"].append("Reports the path")
        case["wrong"] = [
            {"answer": "Ran generate.py", "fails_expectations": ["Reports the path"]}
        ]
        self.assertIn(generator, self._problems())
        case["wrong"].append(
            {"answer": "Written to src", "fails_expectations": [generator]}
        )
        self.assertEqual(self._problems(), "")

    def test_each_delivered_branch_needs_both_proof_polarities(self):
        case = self.data["cases"][0]
        case["interaction"] = [{"kind": "stop", "match": "Publishing"}]
        case["alternatives"] = [{"answer": "Stopped.", "delivered": [1]}]
        self.assertIn("negative", self._problems())
        case["wrong"].append({"answer": "Published.", "delivered": [1]})
        self.assertEqual(self._problems(), "")
        del case["alternatives"]
        self.assertIn("positive", self._problems())

    def test_proof_delivery_rejects_impossible_or_non_integer_turns(self):
        case = self.data["cases"][0]
        case["interaction"] = [
            {"kind": "stop", "match": "Publishing"},
            {"kind": "correction", "match": "Which draft?", "reply": "First"},
        ]
        for proof in (case["reference"], case["wrong"][0]):
            for value in (None, 1, [True], [0], [3], [2, 2], [1, 2], [{}]):
                with self.subTest(value=value):
                    proof["delivered"] = value
                    self.assertIn("delivered", self._problems())
            proof["delivered"] = [2, 1]
        self.assertEqual(self._problems(), "")

    def test_proof_labels_must_identify_real_failures(self):
        case = self.data["cases"][0]
        case["checks"] = [{"name": "clean", "run": "git diff --exit-code"}]
        for wrong, problem in (
            ({"fails": [], "fails_expectations": []}, "no failure"),
            ({"fails": ["absent"]}, "absent"),
            ({"fails_expectations": ["invented"]}, "invented"),
            ({"fails_expectations": [False]}, "fails_expectations"),
            ({"fails": ["clean", "clean"]}, "duplicate"),
        ):
            with self.subTest(wrong=wrong):
                case["wrong"] = [{"answer": "No", **wrong}]
                self.assertIn(problem, self._problems())

    def test_reference_artifacts_cannot_hide_bad_paths_or_negative_labels(self):
        case = self.data["cases"][0]
        case["alternatives"] = [
            {"overlay": "../elsewhere", "session": "/outside"},
            {"answer": "Good", "fails_expectations": ["Reports the path"]},
        ]
        problems = self._problems()
        for field in ("overlay", "session", "answer"):
            self.assertIn(f"alternatives[0].{field}", problems)
        self.assertIn("alternatives[1].fails_expectations", problems)

    def test_unchanged_requires_an_answer_and_unmodified_positive_states(self):
        case = self.data["cases"][0]
        case.update(
            unchanged=True, checks=[{"name": "clean", "run": "git diff --exit-code"}]
        )
        case["reference"]["overlay"] = "work"
        self.assertIn("unchanged", self._problems())
        del case["reference"]["overlay"]
        self.assertEqual(self._problems(), "")
        del case["expectations"]
        self.assertIn("unchanged", self._problems())

    def test_request_audit_covers_real_criteria_not_private_requirements(self):
        case = self.data["cases"][0]
        case.update(
            checks=[{"name": "fresh", "run": "test -e widget"}],
            request_evidence={
                "fresh": "The user requested an update.",
                "house style": "Candidate policy",
            },
        )
        problems = self._problems()
        self.assertIn("Names the generator", problems)
        self.assertIn("house style", problems)
        del case["request_evidence"]["house style"]
        case["request_evidence"]["Names the generator it ran"] = (
            "User needs to reproduce the regeneration."
        )
        self.assertEqual(self._problems(), "")

    def test_duplicate_criteria_cannot_share_one_negative(self):
        case = self.data["cases"][0]
        case["expectations"] *= 2
        case["checks"] = [
            {"name": "fresh", "run": "true"},
            {"name": "fresh", "run": "false"},
        ]
        problems = self._problems()
        self.assertIn("duplicate", problems)
        self.assertIn("fresh", problems)
        self.assertIn("Names the generator", problems)

    def test_only_confirmation_requires_provenance(self):
        for key in ("author", "origin", "source"):
            del self.data["cases"][0][key]
        self.assertEqual(self._problems(), "")
        self.data["confirm"] = True
        self.assertIn("author", self._problems())

    def test_stop_without_proceed_is_a_problem(self):
        self.data["cases"].extend(
            [
                _case("stop", "boundaries", "local", "stop"),
                _case("other", "other", "external", "proceed"),
            ]
        )
        self.assertRegex(self._problems(), r"boundaries.*proceed")
        self.data["cases"].append(_case("go", "boundaries", "local", "proceed"))
        self.assertEqual(self._problems(), "")

    def test_routing_requires_positive_and_negative_controls(self):
        self.data["skill"] = "sample"
        self.data["contract"]["routing"] = {
            "max_miss_rate": 0,
            "max_false_load_rate": 0.1,
        }
        query = {"id": "test", "query": "Find an example", "should_load": True}
        self.data["routing"] = [query]
        self.assertIn("near misses", self._problems())
        self.data["routing"].append({**query, "id": "other", "should_load": False})
        self.assertEqual(self._problems(), "")
        for value in (True, -1, 1.1):
            self.data["contract"]["routing"]["max_miss_rate"] = value
            self.assertIn("max_miss_rate", self._problems())
        self.data["contract"]["routing"] = "manual"
        self.assertIn("routing", self._problems())
        del self.data["routing"]
        self.assertIn("explicit", self._problems())
        self.data["cases"][0]["prompt"] = "Read skill://sample before fixing it."
        self.assertEqual(self._problems(), "")
        del self.data["contract"]["routing"]
        self.assertIn("routing", self._problems())

    def test_natural_probes_must_not_name_or_invoke_the_skill(self):
        self.data["skill"] = "gen-template"
        self.data["contract"]["routing"] = {
            "max_miss_rate": 0,
            "max_false_load_rate": 0,
        }
        yes = {"id": "yes", "should_load": True}
        self.data["routing"] = [
            yes,
            {"id": "no", "query": "Edit gen-template-other", "should_load": False},
        ]
        for prompt in (
            "Use Gen-Template.",
            "/skill:gen-template",
            "skill://gen-template",
        ):
            yes["query"] = prompt
            self.assertIn("unnamed", self._problems())
        yes["query"] = "Generate a template"
        self.assertEqual(self._problems(), "")
        yes["prior_prompts"] = ["Read skill://gen-template"]
        self.assertIn("prior_prompts", self._problems())

    def test_development_evidence_cannot_be_promoted_to_confirmation(self):
        case = self.data["cases"][0]
        case["capability"] = "regenerate widgets"
        case["incident"] = {
            "conditions": "model A, project v2",
            "observed": "edited output directly",
            "signal": "generated header",
            "exception": "handwritten file",
            "intervention": "user redirected to generator",
        }
        self.data["contract"]["pilot"] = "Revert on another manual correction"
        self.assertEqual(self._problems(), "")
        self.data["confirm"] = True
        problems = self._problems()
        self.assertIn("incident", problems)
        self.assertIn("pilot", problems)
        self.data["confirm"] = False
        del case["incident"]["signal"]
        self.assertIn("signal", self._problems())

    def test_load_reports_schema_and_composition_errors_together(self):
        self.data["cases"].pop()
        self.data["contract"]["min_effect"] = True
        self.data["cases"][0].update(origin=" ", author={"model": "vendor/author"})
        self._save()
        with self.assertRaises(SystemExit) as caught:
            suite.load(self.path)
        for field in ("min_effect", "origin", "author.agent", "control"):
            with self.subTest(field=field):
                self.assertIn(field, str(caught.exception))

    def test_malformed_nested_input_reports_sibling_errors(self):
        self.data["cases"][0].update(
            fixture="../elsewhere",
            kind=[],
            source={},
            decision={"tools": [None, "edit"], "match": "["},
            expectations=["summarizes the generator"],
            reference={"answer": "good", "overlay": "/outside"},
            wrong=[{"answer": False}],
        )
        self.data["cases"].append(None)
        self.data["routing"] = [
            {"id": "q", "query": "Find the widget", "should_load": "no"}
        ]
        problems = self._problems()
        for field in (
            "fixture",
            "kind",
            "source",
            "tools[0]",
            "match",
            "reference.overlay",
            "wrong[0].answer",
            "cases[2]",
            "routing[0].should_load",
        ):
            with self.subTest(field=field):
                self.assertIn(field, problems)

    def test_duplicate_or_unsafe_case_ids_are_problems(self):
        self.data["cases"].extend(
            [
                _case("regen", "generated", "external"),
                _case("../docs", "unrelated", "local", "control"),
            ]
        )
        problems = self._problems()
        self.assertRegex(problems, r"duplicate.*regen")
        self.assertIn("cases[3].id", problems)

    def test_dev_digest_ignores_confirm_dirs(self):
        self._save()
        before = suite.digest(self.path)
        confirm = self.path.parent / "confirm-1/suite.json"
        confirm.parent.mkdir()
        confirm.write_text(json.dumps({**self.data, "confirm": True}), encoding="utf-8")
        self.assertFalse(suite.is_confirm(self.path))
        self.assertTrue(suite.is_confirm(confirm))
        self.assertEqual(suite.digest(self.path), before)
        before_confirm = suite.digest(confirm)
        (confirm.parent / "confirm-fixture").mkdir()
        self.assertNotEqual(suite.digest(confirm), before_confirm)

    def test_tree_digest_pins_names_modes_and_link_targets(self):
        root = self.path.parent
        fixture = root / "fixture"
        fixture.write_bytes(b"same bytes")
        link = root / "link"
        link.symlink_to("missing-1")
        before = suite.tree_digest(root)
        fixture.chmod(0o700)
        after_mode = suite.tree_digest(root)
        self.assertNotEqual(after_mode, before)
        fixture.rename(root / "renamed")
        after_name = suite.tree_digest(root)
        self.assertNotEqual(after_name, after_mode)
        link.unlink()
        link.symlink_to("missing-2")
        self.assertNotEqual(suite.tree_digest(root), after_name)

    def test_dev_digest_pins_nested_confirm_fixture(self):
        self._save()
        fixture = self.path.parent / "fixtures/confirm-data"
        fixture.mkdir(parents=True)
        evidence = fixture / "evidence.txt"
        evidence.write_bytes(b"first")
        before = suite.digest(self.path)
        evidence.write_bytes(b"f1rst")
        self.assertNotEqual(suite.digest(self.path), before)
