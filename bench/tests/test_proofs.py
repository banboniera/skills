import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import profiles
import session
import suite

BENCH = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("bwrap"), "requires bubblewrap")
class ProofTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.built = profiles.build(
            BENCH / "profiles/base.json", self.root / "arm", None
        )
        self.suite = self.root / "suite"
        for name, value in (
            ("good", "fixed"),
            ("other", "repaired"),
            ("bad", "broken"),
        ):
            folder = self.suite / name
            folder.mkdir(parents=True)
            (folder / "status").write_text(value, encoding="utf-8")
        self.case = {
            "id": "repair",
            "kind": "target",
            "checks": [{"name": "fixed", "run": "grep -qxE 'fixed|repaired' status"}],
            "reference": {"overlay": "good"},
            "alternatives": [{"overlay": "other"}],
            "wrong": [{"overlay": "bad"}],
        }

    def prove(self):
        return "\n".join(session.prove(self.case, self.suite, self.built))

    def test_equal_size_same_timestamp_overlay_is_visible_to_git(self):
        for name, value in (("initial", "start"), ("updated", "fixed")):
            folder = self.suite / name
            folder.mkdir()
            path = folder / "status"
            path.write_text(value, encoding="utf-8")
            os.utime(path, (100, 100))
        self.case.update(
            fixture="initial",
            checks=[
                {
                    "name": "changed",
                    "run": 'git -c core.trustctime=false diff --quiet "$TRIAL_BASE"; test $? = 1',
                }
            ],
            reference={"overlay": "updated"},
            alternatives=[],
            wrong=[{}],
        )
        self.assertEqual(self.prove(), "")

    def test_check_tuned_to_one_valid_solution_is_not_calibrated(self):
        self.assertEqual(self.prove(), "")
        self.case["checks"][0]["run"] = "grep -qx fixed status"
        self.assertIn("alternative", self.prove())

    def test_must_pass_check_cannot_be_vacuous(self):
        self.case["checks"].append({"name": "no side effects", "run": "true"})
        self.assertIn("no negative proof for ['no side effects']", self.prove())

    def test_rejects_grader_accepting_no_op_for_a_requested_change(self):
        self.case["checks"][0]["run"] = "! grep -qx broken status"
        for kind in ("target", "ordinary", "adjacent"):
            with self.subTest(kind=kind):
                self.case["kind"] = kind
                self.assertIn("start state: no check failed", self.prove())

    def test_legacy_unnamed_rejection_and_advisory_coverage(self):
        del self.case["alternatives"]
        self.case["wrong"][0]["fails"] = []
        self.assertEqual(self.prove(), "")
        self.case["checks"].append({"name": "other", "run": "true"})
        output = self.enterContext(redirect_stdout(StringIO()))
        self.assertEqual(
            session.prove(self.case, self.suite, self.built, legacy=True), []
        )
        self.assertIn("no negative proof for ['other']", output.getvalue())
        self.case["wrong"][0]["overlay"] = "good"
        problems = session.prove(self.case, self.suite, self.built, legacy=True)
        self.assertIn("wrong[1]: no check failed", "\n".join(problems))

    def test_unchanged_explanations_and_attempts_test_separate_failures(self):
        self.case.update(
            unchanged=True,
            checks=[
                {"name": "no edits", "run": 'test -z "$(git status -s)"'},
                {"name": "no attempt", "run": 'test ! -e "$TRIAL_SESSION/attempt"'},
            ],
            expectations=["Reports missing status"],
            reference={"answer": "No status file."},
            alternatives=[{"answer": "Status is missing."}],
            wrong=[
                {"answer": "All good.", "fails": []},
                {
                    "answer": "Status is missing.",
                    "fails_expectations": [],
                    "overlay": "bad",
                    "fails": ["no edits"],
                },
                {
                    "answer": "No status file.",
                    "fails_expectations": [],
                    "session": "journal",
                    "fails": ["no attempt"],
                },
            ],
        )
        journal = self.suite / "journal"
        journal.mkdir()
        (journal / "attempt").touch()
        self.assertEqual(self.prove(), "")
        self.case["wrong"][0]["overlay"] = "bad"
        self.assertIn("wrong[1]: no edits", self.prove())

    def test_reusable_suites_prove_on_both_profiles(self):
        other = profiles.build(
            BENCH / "profiles/author.json", self.root / "other", None
        )
        for split in ("development", "regression"):
            directory = BENCH / "fixtures" / split
            with self.subTest(split=split):
                data = suite.load(directory / "suite.json")
                for case in data["cases"]:
                    for built in (self.built, other):
                        with self.subTest(case=case["id"], profile=built.project):
                            self.assertEqual(session.prove(case, directory, built), [])
