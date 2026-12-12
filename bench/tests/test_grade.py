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
        self.final = RUN_ANSWER
        self.diff = ""

    async def grade_run(self, judge, completion=None, *, second=None):
        (self.out / "index.json").write_text(
            json.dumps(
                {
                    "cases": {"draft": self.case},
                    "unit": {"name": "private-skill"},
                    "model": "openai-codex/gpt-trial",
                }
            ),
            encoding="utf-8",
        )
        (self.run / "result.json").write_text(json.dumps(self.result), encoding="utf-8")
        (self.run / "final.md").write_text(self.final, encoding="utf-8")
        (self.run / "diff.patch").write_text(self.diff, encoding="utf-8")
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
        for shared in ("router/anthropic/claude-opinion", "router/openai/gpt-opinion"):
            with self.subTest(model=shared):

                def completion(*_args, model_id=shared, **_kwargs):
                    return Opinion(model_id, {"passed": True, "evidence": "Approved."})

                grades = await self.grade_run(
                    Judge({RUN_ANSWER: (0.72,)}), completion, second="@independent"
                )
                self.assertIsNone(grades["expectations"][0]["passed"])
                self.assertIsNone(grades["expectations"][0]["second"])

    async def test_failed_second_opinion_leaves_uncertain_null(self):
        def completion(*_args, **_kwargs):
            message = "No model available"
            raise RuntimeError(message)

        grades = await self.grade_run(
            Judge({RUN_ANSWER: (0.72,)}), completion, second="@independent"
        )
        self.assertIsNone(grades["expectations"][0]["passed"])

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
        self.assertNotIn("unique-arm-sentinel", json.dumps({key: state}))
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
