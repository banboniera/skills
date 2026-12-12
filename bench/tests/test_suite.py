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
        query = {"id": "test", "query": "Find an example", "expect": ["skill:sample"]}
        self.data["routing"] = [query]
        self.assertIn("near misses", self._problems())
        self.data["routing"].append({**query, "id": "other", "expect": []})
        self.assertEqual(self._problems(), "")

    def test_load_reports_schema_and_composition_errors_together(self):
        self.data["cases"].pop()
        self._save()
        with self.assertRaisesRegex(SystemExit, "control"):
            suite.load(self.path)
        self.data["contract"]["min_effect"] = True
        self.data["cases"][0].update(origin=" ", author={"model": "vendor/author"})
        self._save()
        with self.assertRaises(SystemExit) as caught:
            suite.load(self.path)
        for field in ("min_effect", "origin", "author.agent", "control"):
            with self.subTest(field=field):
                self.assertIn(field, str(caught.exception))
                self.assertIn(field, self._problems())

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
            {"id": "q", "query": "Find the widget", "expect": False}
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
            "routing[0].expect",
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

    def test_digest_changes_with_fixture_byte(self):
        self._save()
        fixture = self.path.parent / "answer.txt"
        fixture.write_bytes(b"first")
        before = suite.digest(self.path)
        fixture.write_bytes(b"f1rst")
        self.assertNotEqual(suite.digest(self.path), before)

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
        evidence.write_bytes(b"before")
        before = suite.digest(self.path)
        evidence.write_bytes(b"after")
        self.assertNotEqual(suite.digest(self.path), before)
