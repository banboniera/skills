"""Exercise the council against the Python eval handle contract, without model calls."""

import unittest
from pathlib import Path
from runpy import run_path

Council = run_path(str(Path(__file__).parents[1] / "scripts" / "council.py"))["Council"]


class Handle:
    def __init__(self, member, result):
        self.id = member + "-job"
        self.result = result
        self.cancelled = False

    @property
    def status(self):
        return "cancelled" if self.cancelled else "running"

    def wait(self, timeout):
        if timeout < 0:
            raise ValueError(timeout)
        if self.result is None:
            if self.cancelled:
                msg = "cancelled"
                raise RuntimeError(msg)
            raise TimeoutError(self.id)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def cancel(self):
        self.cancelled = True
        return True


def barrier(handles, timeout, *, raise_errors):
    results = []
    for handle in handles:
        try:
            results.append(handle.wait(timeout))
        except RuntimeError as error:
            if raise_errors:
                raise
            results.append(error)
    return results


class CouncilTests(unittest.TestCase):
    def setUp(self):
        self.members = {}
        self.prompts = {}
        self.panel = Council(self.spawn, barrier)

    def spawn(self, prompt, *, agent):
        if agent not in self.members:
            msg = "unavailable"
            raise RuntimeError(msg)
        self.prompts[agent] = prompt
        return self.members[agent]

    def add(self, name, result):
        handle = Handle(name, result)
        self.members[name] = handle
        return handle

    def test_frozen_proposals_stay_intact_across_verification(self):
        self.add("council-opus", "evidence A")
        self.add("council-sol", "evidence B")
        answers, _ = self.panel.discover("Decide", fresh=True)
        with self.assertRaises(TypeError):
            answers["A"] = "revised"
        self.add("council-opus", "finding")
        self.add("council-sol", "finding")
        self.panel.verify({"risk": ([], "What does the record establish?")})
        self.assertCountEqual(answers.values(), ["evidence A", "evidence B"])

    def test_unknown_author_cannot_bypass_self_exclusion(self):
        self.add("council-opus", "one")
        self.add("council-sol", "two")
        self.panel.discover("Decide", fresh=False)
        with self.assertRaisesRegex(ValueError, "Unknown author"):
            self.panel.verify({"risk": (["Z"], "Reproduce?")})

    def test_timeout_preserves_later_answers_and_reports_each_failure(self):
        slow = self.add("council-opus", None)
        self.add("council-astra", "first")
        self.add("council-neon", RuntimeError("quota"))
        self.add("council-sol", "second")
        answers, missing = self.panel.discover("Decide", fresh=True)
        self.assertCountEqual(answers.values(), ["first", "second"])
        self.assertTrue(slow.cancelled)
        self.assertIn("quota", missing["council-neon"])
        self.assertIn("unavailable", missing["council-fable"])
        self.assertIn("council-opus", missing)

    def test_unconfirmed_cancellation_names_the_live_job(self):
        slow = self.add("council-opus", None)
        slow.cancel = lambda: False
        _, missing = self.panel.discover("Decide", fresh=True)
        self.assertIn(slow.id, missing["council-opus"])
        self.assertIn("unconfirmed", missing["council-opus"])

    def test_completed_answer_survives_a_cancellation_race(self):
        slow = self.add("council-opus", None)

        def finish():
            slow.result = "finished"
            return False

        slow.cancel = finish
        answers, missing = self.panel.discover("Decide", fresh=True)
        self.assertEqual(list(answers.values()), ["finished"])
        self.assertNotIn("council-opus", missing)

    def test_failed_barrier_does_not_pass_for_a_completed_round(self):
        def failed_wait(*_args, **_kwargs):
            msg = "bridge offline"
            raise RuntimeError(msg)

        self.add("council-sol", "done")
        panel = Council(self.spawn, failed_wait)
        answers, missing = panel.discover("Decide", fresh=True)
        self.assertEqual(list(answers.values()), ["done"])
        self.assertEqual(missing["barrier"], "bridge offline")

    def test_empty_and_failed_answers_do_not_form_a_panel(self):
        self.add("council-opus", "one")
        self.add("council-sol", "  ")
        self.add("council-neon", RuntimeError("quota"))
        answers, missing = self.panel.discover("Decide", fresh=False)
        self.assertEqual(list(answers.values()), ["one"])
        self.assertIn("council-sol", missing)
        with self.assertRaisesRegex(ValueError, "at least two"):
            self.panel.verify({"risk": ([], "Which outcome?")})

    def test_verifier_gets_the_question_not_the_proposals(self):
        self.add("council-opus", "Choose red")
        self.add("council-sol", "Choose blue")
        answers, _ = self.panel.discover("Decide", fresh=True)
        author = next(key for key, text in answers.items() if text == "Choose red")
        self.prompts.clear()
        self.add("council-sol", "green")
        findings, missing = self.panel.verify({"color": ([author], "What color?")})
        self.assertEqual(findings, {"color": "green"})
        self.assertFalse(missing)
        self.assertEqual(list(self.prompts), ["council-sol"])
        prompt = self.prompts["council-sol"]
        self.assertIn("What color?", prompt)
        for text in [*answers.values(), "council-opus"]:
            self.assertNotIn(text, prompt)

    def test_reassigns_an_earlier_check_to_cover_all_three_claims(self):
        for member in ("council-opus", "council-sol", "council-astra"):
            self.add(member, member)
        answers, _ = self.panel.discover("Decide", fresh=True)
        checks = {
            "first": (["C"], "Which operation failed?"),
            "second": (["B"], "Was the write durable?"),
            "third": (["B"], "Did the read succeed?"),
        }
        findings, missing = self.panel.verify(checks)
        self.assertFalse(missing)
        self.assertEqual(findings["first"], answers["B"])
        self.assertCountEqual(
            [findings["second"], findings["third"]], [answers["A"], answers["C"]]
        )

    def test_shared_claim_returns_to_chair_instead_of_self_review(self):
        self.add("council-opus", "one")
        self.add("council-sol", "two")
        answers, _ = self.panel.discover("Decide", fresh=False)
        findings, missing = self.panel.verify({"risk": (list(answers), "Reproduce?")})
        self.assertFalse(findings)
        self.assertIn("risk", missing)
