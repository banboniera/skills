"""Exercise the council against the Python eval handle contract, without model calls."""

import json
import unittest
from pathlib import Path
from runpy import run_path

helper = run_path(str(Path(__file__).parent / "council.py"))
Council = helper["Council"]
MEMBERS = helper["_MEMBERS"]


BRIEF = {"decision": "Decide", "requirements": ["Read only"], "context": []}


def record(text="Direct status: running", source="record:1", version="r1"):
    return {
        "observation": text,
        "source": source,
        "origin": "worker registry",
        "version": version,
        "kind": "direct",
    }


def proposal(text, claim="Worker active"):
    return {
        "recommendation": text,
        "claims": [
            {
                "claim": claim,
                "type": "fact",
                "scope": "worker W",
                "evidence": record(),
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
    return {"observations": [record(text)], "limitations": []}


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


def snapshot_wait(handles, timeout, *, raise_errors):
    # The host consumes all settled rows before Python decodes the first slot.
    snapshots = []
    for handle in handles:
        snapshots.append(Handle(handle.id, handle.result))
        if handle.result is not None:
            handle.result = RuntimeError("expired")
    return barrier(snapshots, timeout, raise_errors=raise_errors)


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
        self.roles = []
        self.panel = Council(self.spawn, barrier)

    def spawn(self, prompt, *, agent, schema, schema_mode):
        self.assertEqual(schema_mode, "strict")
        self.roles.append(agent)
        agent = agent.removesuffix("-fresh")
        if agent not in self.members:
            msg = "unavailable"
            raise RuntimeError(msg)
        self.prompts[agent] = prompt
        handle = self.members[agent]
        if isinstance(handle.result, str):
            if "claims" in schema.get("properties", {}):
                return Handle(agent, proposal(handle.result, claim=agent + " claim"))
            return Handle(agent, finding(handle.result))
        return handle

    def add(self, name, result):
        handle = Handle(name, result)
        self.members[name] = handle
        return handle

    def full(self):
        return self.panel.discover(BRIEF, fresh=True, size="full")

    def two_answers(self):
        self.add("council-opus", "one")
        self.add("council-sol", "two")
        index, _ = self.full()
        return index

    def set_verifier_reply(self, result):
        for member in self.members:
            self.add(member, result)

    def options(self):
        return {k: v["recommendation"] for k, v in self.panel.options().items()}

    def test_full_panel_preserves_every_valid_recommendation(self):
        for member in MEMBERS:
            self.add(member, member)
        _, missing = self.full()
        self.assertFalse(missing)
        self.assertCountEqual(self.options().values(), MEMBERS)

    def test_exposed_and_malformed_replies_do_not_count(self):
        self.add("council-sol", proposal("prior") | {"exposed": True})
        self.add("council-astra", {"recommendation": "missing evidence"})
        self.add("council-neon", proposal("idea") | {"tool_log": "private trace"})
        answers, missing = self.full()
        self.assertFalse(answers)
        self.assertIn("exposed", missing["council-sol"])
        self.assertIn("invalid reply", missing["council-astra"])
        self.assertIn("invalid reply", missing["council-neon"])
        self.assertNotIn("private trace", str(missing))

    def test_evidence_stays_available_without_flooding_the_index(self):
        self.add("council-sol", "retain")
        self.add("council-opus", "replace")
        index, _ = self.full()
        self.assertNotIn("Direct status", str(index))
        claim = self.panel.claim(index["A"][0])
        self.assertNotIn("replace", str((index, claim)))
        self.assertNotIn("retain", str((index, claim)))
        self.assertIn("Cannot release lease", str(claim))
        eid = claim["assertions"][0]["evidence"]
        self.panel.evidence(eid).clear()
        self.assertEqual(self.panel.evidence(eid), record())
        with self.assertRaisesRegex(ValueError, "question"):
            self.panel.verify({"risk": (index["A"], check("State?") | {"votes": 3})})

    def test_frozen_proposals_stay_intact_across_verification(self):
        for member in ("council-opus", "council-sol"):
            self.add(member, proposal(member, member) | {"unknowns": ["deadline"]})
        index, _ = self.full()
        snapshot = self.panel.options()
        snapshot["A"]["unknowns"].clear()
        snapshot["A"].clear()
        self.set_verifier_reply(finding("The deadline is Friday"))
        _, gaps = self.panel.verify(
            {"risk": (index["A"], check("What does the record establish?"))}
        )
        self.assertFalse(gaps)
        self.assertEqual(self.panel.unknowns()["A"], ("deadline",))
        self.assertCountEqual(self.options().values(), self.members)

    def test_unknown_claim_cannot_bypass_self_exclusion(self):
        self.two_answers()
        self.prompts.clear()
        for ids in (["C9"], []):
            with self.assertRaisesRegex(ValueError, "claim"):
                self.panel.verify({"risk": (ids, check("State?"))})
        self.assertFalse(self.prompts)

    def test_timeout_preserves_later_answers_and_reports_each_failure(self):
        slow = self.add("council-opus", None)
        self.add("council-astra", "first")
        self.add("council-neon", RuntimeError("quota"))
        self.add("council-sol", "second")
        _, missing = self.full()
        self.assertCountEqual(self.options().values(), ["first", "second"])
        self.assertTrue(slow.cancelled)
        self.assertIn("council-neon-job", missing["council-neon"])
        self.assertNotIn("quota", str(missing))
        self.assertIn("council-opus", missing)

    def test_consumed_reports_survive_a_sibling_timeout_in_either_order(self):
        for slow in (MEMBERS[0], MEMBERS[2]):
            with self.subTest(slow=slow):
                self.panel = Council(self.spawn, snapshot_wait)
                for member in MEMBERS[:3]:
                    self.add(member, None if member == slow else proposal(member))
                _, missing = self.panel.discover(BRIEF, fresh=False, size=3)
                self.assertCountEqual(
                    self.options().values(), set(MEMBERS[:3]) - {slow}
                )
                self.assertEqual(list(missing), [slow])
                self.assertTrue(self.members[slow].cancelled)

    def test_malformed_snapshot_does_not_lose_another_verifiers_evidence(self):
        self.panel = Council(self.spawn, snapshot_wait)
        for member in MEMBERS[:2]:
            self.add(member, proposal(member))
        index, _ = self.panel.discover(BRIEF, fresh=False, size=2)
        self.add(MEMBERS[2], json.JSONDecodeError("invalid", "{", 0))
        self.add(MEMBERS[3], finding("running"))
        checks = {key: (index["A"], check(key)) for key in ("state", "lease")}
        results, gaps = self.panel.verify(checks)
        (result,) = results.values()
        (eid,) = result["evidence"]
        self.assertEqual(self.panel.evidence(eid), record("running"))
        self.assertIn("Malformed JSON", next(iter(gaps.values())))

    def test_timeout_results_do_not_disclose_provider_diagnostics(self):
        self.add("council-opus", "done")

        def timed_out(handles, **_kwargs):
            return [TimeoutError("private diagnostic") for _ in handles]

        panel = Council(self.spawn, timed_out)
        _, missing = panel.discover(BRIEF, fresh=True, size=2)
        self.assertIn("council-opus-job", missing["council-opus"])
        self.assertNotIn("private diagnostic", str(missing))

    def test_empty_verification_does_not_use_up_the_batch(self):
        index = self.two_answers()
        self.assertEqual(self.panel.verify({}), ({}, {}))
        results, gaps = self.panel.verify({"risk": (index["A"], check("State?"))})
        self.assertFalse(gaps)
        self.assertIn("risk", results)

    def test_unconfirmed_cancellation_names_the_live_job(self):
        slow = self.add("council-opus", None)
        slow.cancel = lambda: False
        _, missing = self.full()
        self.assertIn(slow.id, missing["council-opus"])
        self.assertIn("unconfirmed", missing["council-opus"])

    def test_completed_answer_survives_a_cancellation_race(self):
        slow = self.add("council-opus", None)

        def finish():
            slow.result = proposal("finished")
            return False

        slow.cancel = finish
        _, missing = self.full()
        self.assertEqual(list(self.options().values()), ["finished"])
        self.assertNotIn("council-opus", missing)

    def test_failed_barrier_does_not_pass_for_a_completed_round(self):
        def failed_wait(*_args, **_kwargs):
            msg = "bridge offline"
            raise RuntimeError(msg)

        self.add("council-sol", "done")
        panel = Council(self.spawn, failed_wait)
        _, missing = panel.discover(BRIEF, fresh=True, size="full")
        self.assertEqual(panel.options()["A"]["recommendation"], "done")
        self.assertEqual(missing["barrier"], "Discovery barrier failed")

    def test_barrier_error_cannot_overwrite_an_unassigned_check(self):
        def failed_wait(*_args, **_kwargs):
            msg = "private bridge diagnostic"
            raise RuntimeError(msg)

        for member in ("council-opus", "council-sol"):
            self.add(member, proposal("hold"))
        panel = Council(self.spawn, failed_wait)
        index, _ = panel.discover(BRIEF, fresh=True, size="full")
        extra = panel.add_claim("Separate fact", "Changes decision")
        self.set_verifier_reply("Independent result")
        findings, gaps = panel.verify(
            {
                "barrier": (index["A"], check("State?")),
                "extra": ([extra], check("Other fact?")),
            }
        )
        self.assertIn("extra", findings)
        self.assertIn("No independent verifier", gaps["barrier"])
        self.assertIn("Verification barrier failed", gaps.values())
        self.assertNotIn("private bridge diagnostic", str(gaps))
        saved = panel.claim("C1")["checks"]["barrier"]
        self.assertEqual(saved["limitations"], (gaps["barrier"],))

    def test_empty_and_failed_answers_do_not_form_a_panel(self):
        self.add("council-opus", "one")
        self.add("council-sol", "  ")
        self.add("council-neon", RuntimeError("quota"))
        index, missing = self.full()
        self.assertEqual(list(self.options().values()), ["one"])
        self.assertIn("council-sol", missing)
        with self.assertRaisesRegex(ValueError, "at least two"):
            self.panel.verify({"risk": (index["A"], check("Which outcome?"))})

    def test_only_complete_findings_count_even_with_one_observation(self):
        self.two_answers()
        self.set_verifier_reply(record("partial"))
        results, gaps = self.panel.verify({"risk": (["C1"], check("State?"))})
        self.assertFalse(results)
        self.assertIn("invalid reply", gaps["risk"])
        self.assertIn("C1", self.panel.unresolved())

    def test_verdict_instead_of_observation_cannot_resolve_a_claim(self):
        index = self.two_answers()
        self.set_verifier_reply(finding("unclear") | {"status": "verified"})
        results, gaps = self.panel.verify({"risk": (index["A"], check("State?"))})
        self.assertFalse(results)
        self.assertIn("risk", gaps)
        cid = index["A"][0]
        self.assertIn(cid, self.panel.unresolved())
        attempt = self.panel.claim(cid)["checks"]["risk"]
        self.assertEqual(attempt["state"], "failed")
        self.assertIn("invalid reply", str(attempt["limitations"]))

    def test_missing_verifier_identified_even_without_a_job_id(self):
        for member in ("council-opus", "council-sol"):
            self.add(member, proposal("hold"))
        index, _ = self.panel.discover(BRIEF, fresh=False, size=2)
        _, gaps = self.panel.verify({"risk": (index["A"], check("State?"))})
        self.assertIn(MEMBERS[2], gaps["risk"])
        saved = self.panel.claim("C1")["checks"]["risk"]
        self.assertEqual(saved["limitations"], (gaps["risk"],))

    def test_failed_check_keeps_job_id_without_provider_diagnostics(self):
        index = self.two_answers()
        self.set_verifier_reply(RuntimeError("private diagnostic"))
        self.panel.verify({"risk": (index["A"], check("State?"))})
        attempt = self.panel.claim("C1")["checks"]["risk"]
        self.assertIn("-job", str(attempt["limitations"]))
        self.assertNotIn("private diagnostic", str(attempt))

    def test_unconfirmed_verifier_stop_stays_visible_on_the_claim(self):
        index = self.two_answers()
        for member in self.members:
            self.add(member, None).cancel = lambda: False
        self.panel.verify({"risk": (index["A"], check("State?"))})
        limits = self.panel.claim("C1")["checks"]["risk"]["limitations"]
        self.assertIn("-job: stop unconfirmed", str(limits))

    def test_malformed_reply_does_not_cancel_pending_siblings_early(self):
        self.add("council-opus", json.JSONDecodeError("invalid", "{", 0))
        pending = self.add("council-sol", None)
        self.add("council-neon", "ready")

        def finish(timeout):
            if timeout <= 0 or pending.cancelled:
                raise TimeoutError
            return proposal("eventual")

        pending.wait = finish
        _, missing = self.full()
        self.assertCountEqual(self.options().values(), ["eventual", "ready"])
        self.assertFalse(pending.cancelled)
        self.assertIn("Malformed JSON", missing["council-opus"])

    def test_verifier_gets_the_question_not_the_proposals(self):
        self.add("council-opus", "Choose red")
        self.add("council-sol", "Choose blue")
        index, _ = self.full()
        author = next(
            k for k, ids in index.items() if "opus" in str(self.panel.claim(ids[0]))
        )
        self.prompts.clear()
        self.add("council-sol", "green")
        findings, missing = self.panel.verify(
            {"color": (index[author], check("What color?"))}
        )
        (eid,) = findings["color"]["evidence"]
        self.assertEqual(self.panel.evidence(eid)["observation"], "green")
        self.assertFalse(missing)
        self.assertEqual(list(self.prompts), ["council-sol"])
        prompt = self.prompts["council-sol"]
        self.assertEqual(json.loads(prompt.split("\n\n")[-1]), check("What color?"))
        for text in [*self.options().values(), "council-opus"]:
            self.assertNotIn(text, prompt)

    def test_reassigns_an_earlier_check_to_cover_all_three_claims(self):
        for member in ("council-opus", "council-sol", "council-astra"):
            self.add(member, member)
        index, _ = self.full()
        checks = {
            "first": (index["C"], check("Which operation failed?")),
            "second": (index["B"], check("Was the write durable?")),
            "third": (index["B"], check("Did the read succeed?")),
        }
        findings, missing = self.panel.verify(checks)
        self.assertFalse(missing)
        self.assertEqual(list(findings), ["first", "second", "third"])
        results = {
            k: self.panel.evidence(v["evidence"][0])["observation"]
            for k, v in findings.items()
        }
        answers = self.options()
        self.assertEqual(results["first"], answers["B"])
        self.assertCountEqual(
            [results["second"], results["third"]], [answers["A"], answers["C"]]
        )

    def test_shared_claim_returns_to_chair_instead_of_self_review(self):
        self.add("council-opus", proposal("one"))
        self.add("council-sol", proposal("two"))
        index, _ = self.full()
        self.assertEqual(index["A"], index["B"])
        findings, missing = self.panel.verify({"risk": (index["A"], check("State?"))})
        self.assertFalse(findings)
        self.assertIn("risk", missing)
        result = self.panel.claim("C1")["checks"]["risk"]
        self.assertEqual(result["state"], "unassigned")

    def test_reserved_verifier_can_disprove_a_shared_premise(self):
        for member in ("council-opus", "council-sol"):
            self.add(member, proposal("release", "Empty means done"))
        self.add(MEMBERS[2], finding("Read failed; worker running"))
        index, _ = self.panel.discover(BRIEF, fresh=False, size=2)
        self.assertEqual(self.roles, list(MEMBERS[:2]))
        self.assertEqual(set(self.prompts), {"council-opus", "council-sol"})
        self.prompts.clear()
        results, gaps = self.panel.verify({"state": (index["A"], check("State?"))})
        self.assertFalse(gaps)
        self.assertEqual(self.roles[-1], MEMBERS[2])
        self.assertIn("C1", self.panel.unresolved())
        self.panel.assess(
            "C1", "contradicted", "Read failed", evidence=results["state"]["evidence"]
        )
        self.assertFalse(self.panel.unresolved())
        with self.assertRaisesRegex(ValueError, "batch"):
            self.panel.verify({"again": (index["A"], check("State?"))})

    def test_expansion_preserves_ids_and_never_retries_unavailable_members(self):
        self.add("council-opus", "one")
        self.add(MEMBERS[2], "two")
        self.add(MEMBERS[3], "three")
        index, missing = self.panel.discover(BRIEF, fresh=False, size=3)
        self.assertIn("council-sol", missing)
        self.assertEqual(set(index), {"A", "B"})
        self.prompts.clear()
        self.add("council-sol", "retry")
        expanded, _ = self.panel.expand()
        self.assertEqual(list(self.prompts), [MEMBERS[3]])
        for label, claims in index.items():
            self.assertEqual(expanded[label], claims)
        self.assertCountEqual(self.options().values(), ["one", "two", "three"])
        with self.assertRaisesRegex(ValueError, "expand"):
            self.panel.expand(len(MEMBERS) - 3)

    def test_new_corroboration_reopens_only_the_repeated_claim(self):
        self.add("council-opus", proposal("one", "First"))
        self.add("council-sol", proposal("two", "Second"))
        index, _ = self.panel.discover(BRIEF, fresh=False, size=2)
        for (cid,) in index.values():
            self.panel.assess(cid, "supported", "Registry read", evidence=["E1"])
            self.panel.rate(cid, "Read only", "pass", [cid])
        self.add(MEMBERS[2], proposal("three", "First"))
        expanded, _ = self.panel.expand()
        (reopened,) = expanded["C"]
        self.assertEqual(self.panel.unresolved(), [reopened])
        for (cid,) in index.values():
            expected = "unknown" if cid == reopened else "pass"
            self.assertEqual(self.panel.scorecard(cid)["Read only"], expected)

    def test_failed_check_preserves_limits_and_missing_requirement(self):
        index = self.two_answers()
        eid = self.panel.observe(record())
        self.panel.assess("C1", "supported", "Registry read", evidence=[eid])
        self.panel.rate("hold", "Read only", "pass", ["C1"])
        self.set_verifier_reply({"observations": [], "limitations": ["offline"]})
        results, gaps = self.panel.verify({"state": (index["A"], check("State?"))})
        self.assertFalse(results)
        self.assertIn("offline", gaps["state"])
        check_result = self.panel.claim("C1")["checks"]["state"]
        self.assertEqual(check_result["state"], "inconclusive")
        self.assertIn("offline", check_result["limitations"])
        self.assertIn("C1", self.panel.unresolved())
        self.assertEqual(self.panel.scorecard("hold")["Read only"], "unknown")
        with self.assertRaisesRegex(ValueError, "evidence"):
            self.panel.assess("C1", "supported", "No errors")

    def test_empty_check_retains_why_the_claim_is_unresolved(self):
        index = self.two_answers()
        self.set_verifier_reply({"observations": [], "limitations": []})
        _, gaps = self.panel.verify({"state": (index["A"], check("State?"))})
        saved = self.panel.claim("C1")["checks"]["state"]
        self.assertEqual(saved["state"], "inconclusive")
        self.assertEqual(saved["limitations"], ("No observation",))
        self.assertEqual(gaps["state"], "No observation")

    def test_scoped_assertions_keep_their_own_impacts_and_sources(self):
        for member, version in (("council-opus", "v1"), ("council-sol", "v2")):
            answer = proposal(version)
            answer["claims"][0].update(evidence=record(version=version), impact=version)
            self.add(member, answer)
        index, _ = self.full()
        self.assertNotEqual(index["A"], index["B"])
        for label, (cid,) in index.items():
            (item,) = self.panel.claim(cid)["assertions"]
            self.assertEqual(item["author"], label)
            self.assertEqual(item["impact"], self.options()[label])
            self.assertEqual(
                self.panel.evidence(item["evidence"])["version"], item["impact"]
            )

    def test_same_revision_different_candidates_keep_separate_verdicts(self):
        for member, scope in (("council-opus", "J"), ("council-sol", "K")):
            answer = proposal(scope)
            answer["claims"][0].update(scope=scope, impact=f"Hold {scope}")
            self.add(member, answer)
        index, _ = self.full()
        first, second = index["A"][0], index["B"][0]
        self.panel.assess(first, "supported", "Registry read", evidence=["E1"])
        self.assertEqual(self.panel.unresolved(), [second])
        for label, (cid,) in index.items():
            claim = self.panel.claim(cid)
            self.assertEqual(claim["scope"], self.options()[label])
            (item,) = claim["assertions"]
            self.assertEqual(item["impact"], f"Hold {claim['scope']}")

    def test_unknown_scope_or_version_cannot_link_unrelated_assertions(self):
        for scope, version in ((" Unknown ", "r1"), ("worker W", "UNKNOWN ")):
            panel = Council(self.spawn, barrier)
            for member in ("council-opus", "council-sol"):
                answer = proposal("hold")
                answer["claims"][0].update(
                    scope=scope, evidence=record(version=version)
                )
                self.add(member, answer)
            index, _ = panel.discover(BRIEF, fresh=False, size=2)
            self.assertNotEqual(index["A"], index["B"])

    def test_forecast_does_not_merge_with_fact_or_clear_a_hard_gate(self):
        forecast = proposal("expect")
        forecast["claims"][0]["type"] = "prediction"
        self.add("council-opus", forecast)
        self.add("council-sol", proposal("observed"))
        index, _ = self.full()
        self.assertNotEqual(index["A"], index["B"])
        for label, choice in self.options().items():
            cid = index[label][0]
            self.panel.assess(cid, "supported", "Basis", evidence=["E1"])
            if choice == "expect":
                with self.assertRaisesRegex(ValueError, "fact"):
                    self.panel.rate("cache", "Read only", "pass", [cid])

    def test_hard_gates_are_independent_and_reopen_on_reassessment(self):
        self.two_answers()
        self.panel.assess("C1", "supported", "Disk write", evidence=["E1"])
        self.panel.assess("C2", "contradicted", "RAM only", evidence=["E2"])
        self.panel.rate("disk", "Read only", "fail", ["C1"])
        self.panel.rate("ram", "Read only", "pass", ["C2"])
        self.assertEqual(self.panel.scorecard("disk"), {"Read only": "fail"})
        self.assertEqual(self.panel.scorecard("ram"), {"Read only": "pass"})
        self.assertEqual(self.panel.scorecard("hybrid"), {"Read only": "unknown"})
        self.panel.assess("C2", "supported", "Swap enabled", evidence=["E1"])
        self.assertEqual(self.panel.scorecard("ram"), {"Read only": "unknown"})
        self.assertEqual(self.panel.scorecard("disk"), {"Read only": "fail"})

    def test_unidentified_sources_cannot_be_invalidated_as_a_group(self):
        self.two_answers()
        first = self.panel.observe(record("Read A") | {"origin": "unknown"})
        second = self.panel.observe(record("Read B") | {"origin": "unknown"})
        with self.assertRaisesRegex(ValueError, "confirmed source"):
            self.panel.group_origin("unknown", first, second)
        self.panel.assess("C1", "supported", "First read", evidence=[first])
        self.panel.assess("C2", "supported", "Second read", evidence=[second])
        self.assertNotIn("unknown", self.panel.origins())
        self.panel.invalidate(first)
        self.assertEqual(self.panel.unresolved(), ["C1"])
        self.assertEqual(self.panel.evidence(second)["origin"], "unknown")

    def test_overlapping_aliases_reopen_independence_without_merging_unknowns(self):
        self.two_answers()
        a, b, c, other = [
            self.panel.observe(record() | {"origin": name})
            for name in ("R7", "dashboard", "unknown", "unknown")
        ]
        self.panel.group_origin("R7", a, b)
        self.panel.assess("C1", "supported", "Independent", evidence=[a, c])
        self.panel.rate("release", "Read only", "pass", ["C1"])
        self.panel.assess("C2", "supported", "Separate", evidence=[other])
        self.panel.group_origin("registry", b, c)
        self.assertEqual(self.panel.origins()["registry"], [a, b, c])
        self.assertNotIn("unknown", self.panel.origins())
        self.assertEqual(self.panel.unresolved(), ["C1"])
        self.assertEqual(self.panel.scorecard("release"), {"Read only": "unknown"})
        self.panel.invalidate(*self.panel.origins()["registry"])
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.panel.evidence(a)

    def test_regrouping_moves_all_citations_of_a_confirmed_source(self):
        self.two_answers()
        a, b, c, d = [
            self.panel.observe(record() | {"origin": name})
            for name in ("R7", "R7", "dashboard", "host")
        ]
        self.panel.group_origin("R7", a, c)
        self.panel.assess("C1", "supported", "Registry read", evidence=[b])
        self.panel.rate("hold", "Read only", "pass", ["C1"])
        self.panel.group_origin("registry", c, d)
        self.assertEqual(self.panel.scorecard("hold"), {"Read only": "unknown"})
        later = self.panel.observe(record() | {"origin": "dashboard"})
        group = self.panel.origins()["registry"]
        self.assertEqual(group, [a, b, c, d, later])
        self.assertEqual(self.panel.evidence(c)["origin"], "dashboard")
        self.panel.assess("C1", "supported", "Registry read", evidence=[b])
        self.panel.invalidate(*group)
        self.assertIn("C1", self.panel.unresolved())
        self.assertNotIn("registry", self.panel.origins())
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.panel.evidence(b)

    def test_opposing_claims_share_one_blind_check_excluding_both_authors(self):
        self.add("council-opus", proposal("release", "Worker done"))
        self.add("council-sol", proposal("retain"))
        self.add("council-astra", proposal("delay", "Watcher failed"))
        self.full()
        ids = [
            cid
            for cid in self.panel.unresolved()
            if self.panel.claim(cid)["claim"].startswith("Worker")
        ]
        self.prompts.clear()
        self.add("council-astra", finding("running"))
        results, gaps = self.panel.verify({"state": (ids, check("State?"))})
        self.assertFalse(gaps)
        self.assertEqual(list(self.prompts), ["council-astra"])
        for cid in ids:
            claim = self.panel.claim(cid)
            self.assertEqual(claim["checks"]["state"], results["state"])
            self.assertIsNone(claim["assessment"])

    def test_one_primary_record_can_resolve_repeated_retellings(self):
        for member in ("council-opus", "council-sol", "council-neon"):
            report = proposal("release", "Worker done")
            report["claims"][0]["evidence"] = record("Empty", member) | {
                "kind": "secondhand"
            }
            self.add(member, report)
        self.add("council-astra", proposal("hold"))
        self.full()
        self.assertEqual(len(self.panel.origins()["worker registry"]), 4)
        ids = {self.panel.claim(cid)["claim"]: cid for cid in self.panel.unresolved()}
        active, done = ids["Worker active"], ids["Worker done"]
        direct = [self.panel.claim(active)["assertions"][0]["evidence"]]
        self.panel.assess(done, "contradicted", "Read failed", evidence=direct)
        self.panel.assess(active, "supported", "Direct status", evidence=direct)
        self.assertEqual(
            self.panel.claim(done)["assessment"]["verdict"], "contradicted"
        )
        reports = self.panel.claim(done)["assertions"]
        authors = {k for k, v in self.options().items() if v == "release"}
        self.assertEqual({a["author"] for a in reports}, authors)
        self.assertFalse(self.panel.unresolved())

    def test_removing_a_gate_preserves_shared_facts_and_remaining_ratings(self):
        self.two_answers()
        self.panel.revise(["Read only", "No network"])
        cid = self.panel.add_claim("Writes to remote storage", "Violates both")
        eid = self.panel.observe(record("Network trace: remote write"))
        self.panel.assess(cid, "supported", "Trace", evidence=[eid])
        for requirement in ("Read only", "No network"):
            self.panel.rate("sync", requirement, "fail", [cid])
        self.panel.revise(["No network"])
        self.assertEqual(self.panel.scorecard("sync"), {"No network": "fail"})
        self.panel.revise(["Read only", "No network"])
        self.assertEqual(
            self.panel.scorecard("sync"), {"No network": "fail", "Read only": "unknown"}
        )

    def test_new_revision_reopens_only_dependent_decisions(self):
        self.two_answers()
        old = self.panel.observe(record("Writes enabled", "docs", "v1"))
        new = self.panel.observe(record("Writes disabled", "runtime", "v2"))
        self.panel.assess("C1", "contradicted", "v2 behavior", evidence=[new])
        self.panel.rate("v2", "Read only", "pass", ["C1"])
        self.panel.assess("C2", "supported", "v1 docs", evidence=[old])
        self.panel.rate("v1", "Read only", "fail", ["C2"])
        self.assertEqual(self.panel.scorecard("v1"), {"Read only": "fail"})
        self.panel.invalidate(old)
        self.assertEqual(self.panel.unresolved(), ["C2"])
        self.assertEqual(self.panel.scorecard("v1"), {"Read only": "unknown"})
        self.assertEqual(self.panel.scorecard("v2"), {"Read only": "pass"})
        with self.assertRaisesRegex(ValueError, "evidence"):
            self.panel.assess("C2", "supported", "old", evidence=[old])
        self.panel.revise(["No network"])
        self.assertEqual(self.panel.scorecard("v2"), {"No network": "unknown"})
        self.assertEqual(self.panel.claim("C1")["assessment"]["evidence"], (new,))
        with self.assertRaisesRegex(ValueError, "batch"):
            self.panel.verify({"state": (["C1"], check("State?"))})

    def test_chair_added_fact_can_settle_a_requirement(self):
        self.add("council-opus", "Cache")
        self.add("council-sol", "Validate")
        self.full()
        gap = self.panel.add_claim("Cache writes to disk", "May violate read-only")
        self.assertIn(gap, self.panel.unresolved())
        self.panel.assess(
            gap,
            "contradicted",
            "RAM only",
            evidence=[self.panel.observe(record("RAM only"))],
        )
        self.panel.rate("cache", "Read only", "pass", [gap])
        self.assertEqual(self.panel.scorecard("cache"), {"Read only": "pass"})
        self.panel.assess("C1", "set aside", "Does not affect storage")
        self.assertNotIn("C1", self.panel.unresolved())
        self.panel.revise(["No network"])
        self.assertIn("C1", self.panel.unresolved())
        self.assertNotIn(gap, self.panel.unresolved())

    def test_expansion_adds_one_and_reserves_an_independent_check(self):
        for member in MEMBERS:
            self.add(member, proposal("hold"))
        self.panel.discover(BRIEF, fresh=True, size=2)
        with self.assertRaisesRegex(ValueError, "expand"):
            self.panel.expand(len(MEMBERS) - 1)
        expanded, _ = self.panel.expand()
        self.assertEqual(set(expanded), {"A", "B", "C"})
        self.add(MEMBERS[3], finding("lease held"))
        results, gaps = self.panel.verify({"lease": (expanded["A"], check("Lease?"))})
        self.assertEqual(self.roles, [f"{name}-fresh" for name in MEMBERS[:4]])
        self.assertFalse(gaps)
        self.assertEqual(
            self.panel.evidence(results["lease"]["evidence"][0])["observation"],
            "lease held",
        )
