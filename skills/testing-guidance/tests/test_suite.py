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
            "target": "guidance.md",
            "install_at": "AGENTS.md",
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
        return "\n".join(suite.problems(self.data, self.path))

    def _save(self):
        self.path.write_text(json.dumps(self.data), encoding="utf-8")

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

    def test_source_balance_counts_families(self):
        self.data["cases"].extend(
            _case(f"local-{n}", "unrelated", "local", "control") for n in range(5)
        )
        self.assertEqual(self._problems(), "")
        self.data["cases"].extend(
            [_case("local-a", "a", "local"), _case("local-b", "b", "local")]
        )
        self.assertRegex(self._problems(), r"local.*external")

    def test_mixed_source_family_is_a_problem(self):
        self.data["cases"].append(_case("mixed", "generated", "local"))
        self.assertRegex(self._problems(), r"generated.*(source|local|external)")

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

    def test_routing_minimum_for_listed_skill(self):
        skill = self.repo / "skills/widgets/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(
            "---\nname: build-widgets\ndescription: Update widgets\n---\n# Widgets\n",
            encoding="utf-8",
        )
        self.data["target"] = "skills/widgets"
        del self.data["install_at"]
        self.data["routing"] = [
            {
                "id": f"q{n}",
                "query": f"Widget request {n}",
                "expect": [unit],
                "source": "local" if n % 2 else "external",
                "origin": f"Evidence for query {n}",
                "author": {
                    "agent": f"council-{n % 2}",
                    "model": f"vendor/model-{n % 2}",
                },
            }
            for n, unit in enumerate(
                ["skill:build-widgets"] * 4 + ["skill:unrelated"] * 4
            )
        ]
        self.assertEqual(self._problems(), "")
        self.data["routing"].pop()
        self.assertRegex(self._problems(), r"routing.*4.*(near miss|not expecting)")
        self.data["routing"] = []
        self.assertRegex(self._problems(), r"routing.*4.*expecting")

    def test_hidden_skill_does_not_require_routing(self):
        skill = self.repo / "skills/widgets/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(
            "---\nname: widgets\nhide: true\n---\n# Widgets\n", encoding="utf-8"
        )
        self.data["target"] = "skills/widgets"
        del self.data["install_at"]
        self.assertEqual(self._problems(), "")

    def test_only_description_rule_requires_routing(self):
        rule = self.repo / "omp/rules/widgets.md"
        rule.parent.mkdir(parents=True)
        rule.write_text(
            "---\ndescription: Update widgets\n---\n# Widgets\n", encoding="utf-8"
        )
        self.data["target"] = "omp/rules/widgets.md"
        del self.data["install_at"]
        self.assertRegex(self._problems(), r"routing.*rule:widgets")
        rule.write_text(
            "---\ndescription: Update widgets\ncondition:\n  - widget\n---\n# Widgets\n",
            encoding="utf-8",
        )
        self.assertEqual(self._problems(), "")

    def test_load_reports_schema_errors_but_not_composition(self):
        self.data["cases"].pop()
        self._save()
        self.assertEqual(suite.load(self.path), self.data)
        self.assertRegex(self._problems(), r"control")
        self.data["contract"]["min_effect"] = True
        self.data["cases"][0].update(origin=" ", author={"model": "vendor/author"})
        self._save()
        with self.assertRaises(SystemExit) as caught:
            suite.load(self.path)
        for field in ("min_effect", "origin", "author.agent"):
            with self.subTest(field=field):
                self.assertIn(field, str(caught.exception))
                self.assertIn(field, self._problems())
        self.assertNotIn("control", str(caught.exception))
        self.assertIn("control", self._problems())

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
            "routing[0].origin",
            "routing[0].author",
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
