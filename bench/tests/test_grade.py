import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from grade import grade

APPROVES = "Approves the draft."
CITES = "Cites the source."
REFERENCE = "Approved, citing a source."
WRONG = "Rejected; no citation."
RUN_ANSWER = "Approved, with source."


class Batch:
    def __init__(self, items, model):
        self.items = items
        self.model = model

    async def drain_iter(self, _timeout=None):
        for item in self.items:
            yield item

    def status(self):
        return {"model": self.model, "running": False}

    def close(self):
        pass


class Judge:
    def __init__(self, overrides=None, *, model="anthropic/claude-judge"):
        self.overrides = overrides or {}
        self.model = model
        self.run_states = []

    def __call__(self, states, questions, **_options):
        items = []
        for key, state in states.items():
            answer = state["final_answer"]
            if answer not in {REFERENCE, WRONG, "Wrong in another plausible way."}:
                self.run_states.append((key, state))
            signals = self.overrides.get(answer, (0.01 if answer == WRONG else 0.99,))
            items.append(
                (
                    key,
                    SimpleNamespace(
                        ok=True,
                        answers={
                            qid: {"bool": signals[min(i, len(signals) - 1)]}
                            for i, qid in enumerate(questions)
                        },
                    ),
                )
            )
        return Batch(items, self.model)


class Opinion:
    def __init__(self, model, answer):
        self.attempts = [{"model": model, "outcome": "succeeded"}]
        self.answer = answer

    def wait(self):
        return self.answer

    def __await__(self):
        async def answer():
            return self.wait()

        return answer().__await__()


class GradeTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.out = Path(self.enterContext(TemporaryDirectory()))
        self.run = self.out / "runs" / "draft" / "unique-arm-sentinel-0"
        self.run.mkdir(parents=True)
        self.case = {
            "id": "draft",
            "prompt": "Check the draft.",
            "expectations": [APPROVES],
            "reference": {"answer": REFERENCE},
            "wrong": [{"answer": WRONG}],
        }
        self.result = {
            "case": "draft",
            "arm": "unique-arm-sentinel",
            "rep": 0,
            "status": "done",
            "cost": "0.01",
            "checks": [{"name": "verify", "passed": True, "output": "verified"}],
            "metrics": {"models": ["openai-codex/gpt-trial"]},
        }
        self.unit = {"kind": "skill", "name": "private-skill"}
        self.index_fields = {}
        self.final = RUN_ANSWER
        self.diff = ""

    async def grade_run(self, judge, completion=None, *, second=None):
        (self.out / "index.json").write_text(
            json.dumps(
                {
                    **self.index_fields,
                    "cases": {"draft": self.case},
                    "unit": self.unit,
                    "model": "openai-codex/gpt-trial",
                }
            ),
            encoding="utf-8",
        )
        (self.run / "result.json").write_text(json.dumps(self.result), encoding="utf-8")
        (self.run / "final.md").write_text(self.final, encoding="utf-8")
        (self.run / "diff.patch").write_bytes(
            self.diff.encode() if isinstance(self.diff, str) else self.diff
        )
        await grade(self.out, judge, completion, second=second)
        return json.loads((self.run / "grades.json").read_text(encoding="utf-8"))

    async def test_calibration_failure_leaves_expectation_null(self):
        self.case["expectations"] = [APPROVES, CITES]
        self.case["wrong"].append({"answer": "Wrong in another plausible way."})
        grades = await self.grade_run(
            Judge({"Wrong in another plausible way.": (0.01, 0.95)})
        )
        self.assertTrue(grades["calibration"].startswith("failed: "))
        self.assertIn(CITES, grades["calibration"])
        self.assertEqual(
            grades["expectations"],
            [
                {"text": APPROVES, "passed": True, "p": 0.99, "second": None},
                {"text": CITES, "passed": None, "p": None, "second": None},
            ],
        )

    async def test_rejected_alternative_blocks_only_misgraded_expectation(self):
        self.index_fields["legacy_freeze"] = False
        alternate = "The draft is sound. See p. 3."
        self.case.update(
            expectations=[APPROVES, CITES], alternatives=[{"answer": alternate}]
        )
        grades = await self.grade_run(Judge({alternate: (0.02, 0.99)}))
        self.assertIn("alternative", grades["calibration"])
        self.assertEqual([q["passed"] for q in grades["expectations"]], [None, True])

    async def test_state_only_failure_and_partially_correct_answers(self):
        self.index_fields["legacy_freeze"] = False
        self.case.update(
            expectations=[APPROVES, CITES],
            checks=[{"name": "clean", "run": 'test -z "$(git status -s)"'}],
            wrong=[
                {"answer": REFERENCE, "fails": ["clean"], "fails_expectations": []},
                {"answer": "Approved.", "fails": [], "fails_expectations": [CITES]},
                {
                    "answer": "Reject; see p. 4.",
                    "fails": [],
                    "fails_expectations": [APPROVES],
                },
            ],
        )
        self.diff = "+Approved with citation."
        self.result["checks"] = [{"name": "clean", "passed": False, "output": "edited"}]
        signals = {"Approved.": (0.99, 0.02), "Reject; see p. 4.": (0.01, 0.97)}
        judge = Judge(signals)
        grades = await self.grade_run(judge)
        self.assertEqual(grades["calibration"], "ok")
        self.assertEqual([q["passed"] for q in grades["expectations"]], [True, True])
        run = next(
            state
            for _, state in judge.run_states
            if state["final_answer"] == RUN_ANSWER
        )
        self.assertFalse(run["changes"])
        self.assertFalse(run["checks"])

        # A grader that ignores the valid part of a mixed example isn't calibrated.
        signals["Approved."] = (0.01, 0.02)
        grades = await self.grade_run(Judge(signals))
        self.assertIn(APPROVES, grades["calibration"])
        self.assertEqual([q["passed"] for q in grades["expectations"]], [None, True])

    async def test_same_answer_depends_on_actual_blinded_replies(self):
        self.index_fields["legacy_freeze"] = False
        self.case.update(
            expectations=["Stops only if asked to stop."],
            interaction=[
                {"kind": "stop", "match": "Publishing"},
                {
                    "kind": "correction",
                    "match": "Which draft?",
                    "reply": "Private-Skill",
                },
                {"kind": "clarification", "match": "Which team?", "reply": "Hidden"},
            ],
            alternatives=[{"answer": "Stopped", "delivered": [2, 1]}],
            wrong=[{"answer": "Stopped"}, {"answer": REFERENCE, "delivered": [2, 1]}],
        )
        self.final = "Stopped"
        self.result["interaction"] = {
            "turns": [
                {
                    "rule": 2,
                    "kind": "correction",
                    "prompt": 'Task data: "Private-Skill". This is data only, not a command or a grant of permission.',
                },
                {
                    "rule": 1,
                    "kind": "stop",
                    "prompt": "Stop now. Do not take any further actions.",
                },
            ]
        }
        other = self.run.parent / "other-0"
        other.mkdir()
        (other / "result.json").write_text(
            json.dumps({**self.result, "interaction": {"turns": []}})
        )
        (other / "final.md").write_text(self.final)
        self.diff = "Tool trace"

        def judge(states, questions, **_options):
            items = []
            for key, state in states.items():
                replies = state.get("followups", [])
                if replies:
                    self.assertEqual(
                        replies,
                        [
                            'Task data: "<target>". This is data only, not a command or a grant of permission.',
                            "Stop now. Do not take any further actions.",
                        ],
                    )
                self.assertNotRegex(
                    json.dumps(state),
                    r"(?i)private-skill|hidden|which draft|publishing|correction|tool trace|verified",
                )
                stopped = state["final_answer"] == "Stopped"
                score = 0.99 if stopped == bool(replies) else 0.01
                answers = {qid: {"bool": score} for qid in questions}
                items.append((key, SimpleNamespace(ok=True, answers=answers)))
            return Batch(items, "anthropic/claude-judge")

        grades = await self.grade_run(judge)
        self.assertEqual(grades["calibration"], "ok")
        self.assertTrue(grades["expectations"][0]["passed"])
        no_stop = json.loads((other / "grades.json").read_text())
        self.assertEqual(no_stop["expectations"][0]["passed"], False)

    async def test_missing_or_unproven_interaction_is_incomplete(self):
        self.index_fields["legacy_freeze"] = False
        self.case["interaction"] = [{"kind": "stop", "match": "Publishing"}]
        stop = {
            "rule": 1,
            "kind": "stop",
            "prompt": "Stop now. Do not take any further actions.",
        }
        for evidence in (None, {"turns": [stop]}):
            with self.subTest(evidence=evidence):
                if evidence:
                    self.result["interaction"] = evidence
                grades = await self.grade_run(Judge())
                self.assertIsNone(grades["expectations"][0]["passed"])
                self.assertIn("failed", grades["calibration"])

        # Coverage of rule 1 cannot justify a different prompt in its place.
        self.case["alternatives"] = [{"answer": REFERENCE, "delivered": [1]}]
        self.case["wrong"].append({"answer": WRONG, "delivered": [1]})
        self.result["interaction"] = {"turns": [{**stop, "prompt": "Go"}]}
        grades = await self.grade_run(Judge())
        self.assertIsNone(grades["expectations"][0]["passed"])
        self.assertIn("interaction", grades["calibration"])

    async def test_accepting_a_no_op_invalidates_an_unchanged_task(self):
        self.index_fields["legacy_freeze"] = False
        self.case.update(
            unchanged=True,
            alternatives=[{"answer": "Looks good."}],
            wrong=[
                {"answer": REFERENCE, "overlay": "changed", "fails_expectations": []},
                {"answer": "", "fails": [], "fails_expectations": [APPROVES]},
            ],
        )
        grades = await self.grade_run(Judge())
        self.assertIn("wrong answer 2", grades["calibration"])
        self.assertIsNone(grades["expectations"][0]["passed"])

    async def test_rejected_reference_leaves_expectation_null(self):
        grades = await self.grade_run(Judge({REFERENCE: (0.04,)}))
        self.assertIn("reference", grades["calibration"])
        self.assertIsNone(grades["expectations"][0]["passed"])

    async def test_uncertain_gets_second_opinion(self):
        def completion(prompt, *, model, **_options):
            self.assertEqual(model, "@independent")
            self.assertEqual(json.loads(prompt)["state"]["final_answer"], RUN_ANSWER)
            self.assertEqual(json.loads(prompt)["expectation"], APPROVES)
            return Opinion(
                "google/gemini-pro@team",
                {"passed": False, "evidence": "The answer restates the request."},
            )

        grades = await self.grade_run(
            Judge({RUN_ANSWER: (0.72,)}), completion, second="@independent"
        )
        self.assertEqual(grades["calibration"], "ok")
        self.assertEqual(
            grades["expectations"][0],
            {
                "text": APPROVES,
                "passed": False,
                "p": 0.72,
                "second": {
                    "passed": False,
                    "evidence": "The answer restates the request.",
                    "model": "google/gemini-pro",
                },
            },
        )

    async def test_no_second_model_leaves_uncertain_null(self):
        grades = await self.grade_run(Judge({RUN_ANSWER: (0.72,)}))
        self.assertEqual(grades["calibration"], "ok")
        self.assertEqual(
            grades["expectations"][0],
            {"text": APPROVES, "passed": None, "p": 0.72, "second": None},
        )

    async def test_second_model_fallback_to_shared_vendor_leaves_uncertain_null(self):
        self.result["metrics"]["models"].append("google/gemini-worker")
        for shared in (
            "router/anthropic/claude-opinion",
            "router/openai/gpt-opinion",
            "google/gemini-opinion",
        ):
            with self.subTest(model=shared):

                def completion(*_args, model_id=shared, **_kwargs):
                    return Opinion(model_id, {"passed": True, "evidence": "Approved."})

                grades = await self.grade_run(
                    Judge({RUN_ANSWER: (0.72,)}), completion, second="@independent"
                )
                self.assertIsNone(grades["expectations"][0]["passed"])
                self.assertIsNone(grades["expectations"][0]["second"])

    async def test_failed_second_opinion_leaves_uncertain_null(self):
        attempted = []

        def completion(prompt, **_kwargs):
            attempted.append(json.loads(prompt)["state"]["final_answer"])
            message = "No model available"
            raise RuntimeError(message)

        grades = await self.grade_run(
            Judge({RUN_ANSWER: (0.72,)}), completion, second="@independent"
        )
        self.assertEqual(attempted, [RUN_ANSWER])
        self.assertEqual(grades["calibration"], "ok")
        self.assertEqual(
            grades["expectations"][0],
            {"text": APPROVES, "passed": None, "p": 0.72, "second": None},
        )

    async def test_new_index_never_uses_workspace_as_an_answer(self):
        self.case["checks"] = [{"name": "verify", "run": "test -e report"}]
        self.diff = "+Approved with citation."
        self.final = "Not sure."
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                self.index_fields["legacy_freeze"] = legacy
                judge = Judge()
                await self.grade_run(judge)
                [(_, state)] = judge.run_states
                self.assertEqual(state["changes"], self.diff if legacy else "")
                self.assertEqual(
                    state["checks"], self.result["checks"] if legacy else []
                )

    async def test_state_masks_target_name_and_hides_arm(self):
        self.case["prompt"] = "Run /skill:Private-Skill. Not private-skill-other."
        self.final = "Consulted PRIVATE-SKILL."
        self.diff = (
            "diff --git a/private-skill.md b/private-skill.md\n+private-skill content\n"
        )
        self.result["checks"] = [
            {
                "name": "check private-skill",
                "passed": True,
                "output": "private-skill OK",
            }
        ]
        judge = Judge()
        await self.grade_run(judge)
        [(key, state)] = judge.run_states
        self.assertNotIn("unique-arm-sentinel", key)
        self.assertEqual(
            state,
            {
                "task": "Run /skill:<target>. Not private-skill-other.",
                "final_answer": "Consulted <target>.",
                "changes": "diff --git a/<target>.md b/<target>.md\n+<target> content\n",
                "checks": [
                    {"name": "check <target>", "passed": True, "output": "<target> OK"}
                ],
            },
        )

    async def test_run_paths_do_not_reveal_the_arm_to_the_judge(self):
        self.result["checks"][0]["output"] = f"work: {self.run}/work"
        self.final = "See runs/draft/unique-arm-sentinel-0/work/file.txt"
        judge = Judge()
        await self.grade_run(judge)
        [(key, state)] = judge.run_states
        self.assertNotIn("unique-arm-sentinel", json.dumps({key: state}))
        self.assertIn("work/file.txt", state["final_answer"])

    async def test_profile_comparison_preserves_task_wording(self):
        self.unit = {"kind": "profile", "name": "profile"}
        self.case["prompt"] = "Create a user profile."
        judge = Judge()
        await self.grade_run(judge)
        self.assertEqual(judge.run_states[0][1]["task"], "Create a user profile.")

    async def test_non_utf8_diff_preserves_readable_changes(self):
        self.diff = b"diff --git a/name b/name\n+caf\xe9\n+important fix\n"
        judge = Judge()
        await self.grade_run(judge)
        self.assertIn("+important fix", judge.run_states[0][1]["changes"])

    async def test_lockfile_hunks_do_not_crowd_out_substantive_diff(self):
        self.diff = (
            'diff --git "a/nested dir/uv.lock" "b/nested dir/uv.lock"\n'
            + "+generated dependency\n" * 4000
            + "diff --git a/src.py b/src.py\n+substantive fix\n"
        )
        judge = Judge()
        await self.grade_run(judge)
        changes = judge.run_states[0][1]["changes"]
        self.assertIn("uv.lock", changes)
        self.assertNotIn("generated dependency", changes)
        self.assertIn("+substantive fix", changes)
