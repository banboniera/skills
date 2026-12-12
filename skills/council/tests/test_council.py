"""Exercise the council against the Python eval handle contract, without model calls."""

import json
import unittest
from pathlib import Path
from runpy import run_path

Council = run_path(str(Path(__file__).parents[1] / "scripts" / "council.py"))["Council"]


BRIEF = {"decision": "Decide", "requirements": ["Read only"], "context": []}


def proposal(text):
    return {
        "recommendation": text,
        "claims": [
            {
                "claim": "Worker active",
                "evidence": "Direct status: running",
                "source": "record:1",
                "impact": "Cannot release lease",
            }
        ],
        "alternatives": [],
        "objection": "Status could be stale",
        "reversal": "Confirmed exit",
        "unknowns": [],
        "exposed": False,
    }


def finding(text):
    return {
        "finding": text,
        "status": "verified",
        "evidence": "Read the original record",
        "source": "record:1",
        "limitations": [],
    }


def check(question):
    return {"question": question, "context": [], "evidence": ["record:1"]}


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

    def spawn(self, prompt, *, agent, schema, schema_mode):
        self.assertEqual(schema_mode, "strict")
        if agent not in self.members:
            msg = "unavailable"
            raise RuntimeError(msg)
        self.prompts[agent] = prompt
        handle = self.members[agent]
        if isinstance(handle.result, str):
            factory = finding if "finding" in schema["properties"] else proposal
            return Handle(agent, factory(handle.result))
        return handle

    def add(self, name, result):
        handle = Handle(name, result)
        self.members[name] = handle
        return handle

    def test_exposed_and_malformed_replies_do_not_count(self):
        self.add("council-sol", proposal("prior") | {"exposed": True})
        self.add("council-astra", {"recommendation": "missing evidence"})
        self.add("council-neon", proposal("idea") | {"tool_log": "private trace"})
        answers, missing = self.panel.discover(BRIEF, fresh=True)
        self.assertFalse(answers)
        self.assertIn("exposed", missing["council-sol"])
        self.assertIn("council-astra", missing)
        self.assertNotIn("private trace", str(missing))

    def test_evidence_stays_available_without_flooding_the_index(self):
        self.add("council-sol", "retain")
        self.add("council-opus", "replace")
        self.panel.discover(BRIEF, fresh=False)
        summary = self.panel.summary("A")
        self.assertNotIn("Direct status", str(summary))
        self.assertIn(("Worker active", "Cannot release lease"), summary["claims"])
        panel_claim = self.panel.details("A")["claims"][0]
        self.assertEqual(panel_claim, proposal("retain")["claims"][0])
        panel_claim.clear()
        self.assertEqual(self.panel.details("A")["claims"][0]["source"], "record:1")
        with self.assertRaisesRegex(ValueError, "question"):
            self.panel.verify({"risk": ([], check("State?") | {"votes": 3})})

    def test_frozen_proposals_stay_intact_across_verification(self):
        self.add("council-opus", "evidence A")
        self.add("council-sol", "evidence B")
        answers, _ = self.panel.discover(BRIEF, fresh=True)
        with self.assertRaises(TypeError):
            answers["A"] = "revised"
        self.add("council-opus", "finding")
        self.add("council-sol", "finding")
        self.panel.verify({"risk": ([], check("What does the record establish?"))})
        self.assertCountEqual(answers.values(), ["evidence A", "evidence B"])

    def test_unknown_author_cannot_bypass_self_exclusion(self):
        self.add("council-opus", "one")
        self.add("council-sol", "two")
        self.panel.discover(BRIEF, fresh=False)
        with self.assertRaisesRegex(ValueError, "Unknown author"):
            self.panel.verify({"risk": (["Z"], "Reproduce?")})

    def test_timeout_preserves_later_answers_and_reports_each_failure(self):
        slow = self.add("council-opus", None)
        self.add("council-astra", "first")
        self.add("council-neon", RuntimeError("quota"))
        self.add("council-sol", "second")
        answers, missing = self.panel.discover(BRIEF, fresh=True)
        self.assertCountEqual(answers.values(), ["first", "second"])
        self.assertTrue(slow.cancelled)
        self.assertIn("quota", missing["council-neon"])
        self.assertIn("unavailable", missing["council-fable"])
        self.assertIn("council-opus", missing)

    def test_unconfirmed_cancellation_names_the_live_job(self):
        slow = self.add("council-opus", None)
        slow.cancel = lambda: False
        _, missing = self.panel.discover(BRIEF, fresh=True)
        self.assertIn(slow.id, missing["council-opus"])
        self.assertIn("unconfirmed", missing["council-opus"])

    def test_completed_answer_survives_a_cancellation_race(self):
        slow = self.add("council-opus", None)

        def finish():
            slow.result = proposal("finished")
            return False

        slow.cancel = finish
        answers, missing = self.panel.discover(BRIEF, fresh=True)
        self.assertEqual(list(answers.values()), ["finished"])
        self.assertNotIn("council-opus", missing)

    def test_failed_barrier_does_not_pass_for_a_completed_round(self):
        def failed_wait(*_args, **_kwargs):
            msg = "bridge offline"
            raise RuntimeError(msg)

        self.add("council-sol", "done")
        panel = Council(self.spawn, failed_wait)
        answers, missing = panel.discover(BRIEF, fresh=True)
        self.assertEqual(list(answers.values()), ["done"])
        self.assertEqual(missing["barrier"], "bridge offline")

    def test_empty_and_failed_answers_do_not_form_a_panel(self):
        self.add("council-opus", "one")
        self.add("council-sol", "  ")
        self.add("council-neon", RuntimeError("quota"))
        answers, missing = self.panel.discover(BRIEF, fresh=False)
        self.assertEqual(list(answers.values()), ["one"])
        self.assertIn("council-sol", missing)
        with self.assertRaisesRegex(ValueError, "at least two"):
            self.panel.verify({"risk": ([], "Which outcome?")})

    def test_invalid_status_is_not_a_finding(self):
        self.add("council-sol", "one")
        self.add("council-opus", "two")
        self.panel.discover(BRIEF, fresh=False)
        for member in self.members:
            self.add(member, finding("unclear") | {"status": "probably"})
        results, gaps = self.panel.verify({"risk": ([], check("State?"))})
        self.assertFalse(results)
        self.assertIn("risk", gaps)

    def test_malformed_json_does_not_hide_other_answers(self):
        self.add("council-opus", json.JSONDecodeError("invalid", "{", 0))
        self.add("council-sol", "valid")
        answers, missing = self.panel.discover(BRIEF, fresh=False)
        self.assertEqual(list(answers.values()), ["valid"])
        self.assertIn("council-opus", missing)

    def test_verifier_gets_the_question_not_the_proposals(self):
        self.add("council-opus", "Choose red")
        self.add("council-sol", "Choose blue")
        answers, _ = self.panel.discover(BRIEF, fresh=True)
        author = next(key for key, text in answers.items() if text == "Choose red")
        self.prompts.clear()
        self.add("council-sol", "green")
        findings, missing = self.panel.verify(
            {"color": ([author], check("What color?"))}
        )
        self.assertEqual(findings, {"color": finding("green")})
        self.assertFalse(missing)
        self.assertEqual(list(self.prompts), ["council-sol"])
        prompt = self.prompts["council-sol"]
        self.assertEqual(json.loads(prompt.split("\n\n")[-1]), check("What color?"))
        for text in [*answers.values(), "council-opus"]:
            self.assertNotIn(text, prompt)

    def test_reassigns_an_earlier_check_to_cover_all_three_claims(self):
        for member in ("council-opus", "council-sol", "council-astra"):
            self.add(member, member)
        answers, _ = self.panel.discover(BRIEF, fresh=True)
        checks = {
            "first": (["C"], check("Which operation failed?")),
            "second": (["B"], check("Was the write durable?")),
            "third": (["B"], check("Did the read succeed?")),
        }
        findings, missing = self.panel.verify(checks)
        self.assertFalse(missing)
        self.assertEqual(findings["first"]["finding"], answers["B"])
        self.assertCountEqual(
            [findings["second"]["finding"], findings["third"]["finding"]],
            [answers["A"], answers["C"]],
        )

    def test_shared_claim_returns_to_chair_instead_of_self_review(self):
        self.add("council-opus", "one")
        self.add("council-sol", "two")
        answers, _ = self.panel.discover(BRIEF, fresh=False)
        findings, missing = self.panel.verify(
            {"risk": (list(answers), check("Reproduce?"))}
        )
        self.assertFalse(findings)
        self.assertIn("risk", missing)
