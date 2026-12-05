"""Tests for grade.py: python3 -m unittest discover -s <this dir>."""

import asyncio
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any

import grade

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

MAX_MODEL_CALLS = 8


class FakeItem:
    def __init__(self, answers: dict) -> None:
        self.ok, self.answers, self.error = True, answers, None


class FakeBatch:
    def __init__(self, states: dict, questions: dict, answers: dict) -> None:
        self.items = [
            (
                k,
                FakeItem(
                    {
                        q: {
                            "type": "bool",
                            "bool": answers[(k, questions[q]["instructions"])],
                        }
                        for q in questions
                    }
                ),
            )
            for k in states
        ]

    async def drain_iter(self, _timeout: float) -> AsyncIterator[tuple[str, FakeItem]]:
        for item in self.items:
            yield item


def uncertain_batch(states: dict, questions: dict, **_kw: str) -> FakeBatch:
    answers = {(k, q["instructions"]): 0.5 for k in states for q in questions.values()}
    return FakeBatch(states, questions, answers)


class FakeHandle:
    def __init__(self, value: dict, model: str) -> None:
        self.value = value
        self.attempts = [
            {"model": "p/down", "outcome": "failed"},
            {"model": model, "outcome": "succeeded"},
        ]

    def wait(self) -> dict:
        return self.value

    def __await__(self):
        return self.result().__await__()

    async def result(self) -> dict:
        return self.wait()

    def cancel(self) -> None:
        pass


class Grade(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        runs = []
        for arm in ("without", "with"):
            d = self.out / "runs/e1" / f"{arm}-1"
            d.mkdir(parents=True)
            (d / "metrics.json").write_text(
                json.dumps({"arm": arm, "prompt": "Add a rule", "models": ["p/run"]})
            )
            (d / "final.md").write_text(f"answer {arm}")
            (d / "diff.patch").write_text("+rule")
            (d / "checks.json").write_text("[]")
            runs.append(
                {
                    "eval": "e1",
                    "arm": arm,
                    "rep": 1,
                    "status": "done",
                    "dir": f"runs/e1/{arm}-1",
                }
            )
        runs.append(
            {"eval": "e1", "arm": "with", "rep": 2, "status": "skipped: budget"}
        )
        index = {
            "name": "pdf-forms",
            "model": "p/exec:high",
            "evals": {
                "e1": {
                    "prompt": "Add a rule",
                    "category": "routine",
                    "expectations": ["names the file", "cites evidence"],
                    "checks": [],
                }
            },
            "runs": runs,
        }
        (self.out / "index.json").write_text(json.dumps(index))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_state_hides_the_arm(self) -> None:
        state = grade.state(self.out / "runs/e1/with-1", "pdf-forms", [])
        self.assertEqual(set(state), {"task", "final_answer", "changes", "checks"})
        self.assertNotIn("with", json.dumps(state).replace("answer with", ""))

    def test_state_masks_the_target_name_and_lockfile_noise(self) -> None:
        d = self.out / "runs/e1/with-1"
        (d / "final.md").write_text("Using the PDF-Forms skill, I fixed it.")
        lock = "diff --git a/package-lock.json b/package-lock.json\n" + "+x\n" * 50_000
        (d / "diff.patch").write_text(
            lock + "diff --git a/src/a.ts b/src/a.ts\n+fixed\n"
        )
        state = grade.state(d, "pdf-forms", [])
        self.assertEqual(
            state["final_answer"], "Using the [the guidance] skill, I fixed it."
        )
        (d / "final.md").write_text("council-neon answered; the council reviewed.")
        self.assertEqual(
            grade.state(d, "council", [])["final_answer"],
            "council-neon answered; the [the guidance] reviewed.",
            "a longer name that contains the target is another name",
        )
        self.assertIn("+fixed", state["changes"])
        self.assertIn("package-lock.json", state["changes"])
        self.assertLess(len(state["changes"]), 1000)

    def test_only_project_lockfiles_are_omitted_from_the_judge_state(self) -> None:
        d = self.out / "runs/e1/with-1"
        (d / "diff.patch").write_text(
            "".join(
                f"diff --git a/{name} b/{name}\n+{name} body\n"
                for name in ("Cargo.lock", "uv.lock", "bun.lock", "yarn.lock")
            )
        )
        changes = grade.state(d, "pdf-forms", [])["changes"]
        self.assertNotIn("+Cargo.lock body", changes)
        self.assertNotIn("+uv.lock body", changes)
        self.assertNotIn("+bun.lock body", changes)
        self.assertIn("+yarn.lock body", changes)

    def test_state_shows_only_the_planned_check_results(self) -> None:
        d = self.out / "runs/e1/with-1"
        (d / "checks.json").write_text(
            json.dumps(
                [
                    {"name": "c", "id": "old", "passed": True},
                    {"name": "d", "id": "new", "passed": False},
                ]
            )
        )
        planned = [{"name": "c", "id": "new"}, {"name": "d", "id": "new"}]
        self.assertEqual(
            grade.state(d, "pdf-forms", planned)["checks"],
            [{"name": "d", "passed": False}],
        )

    def fakes(self, answered_on: str) -> tuple:
        """A judge with one uncertain verdict (without-1, "cites evidence") and a completion answering on `answered_on`."""
        answers = {}
        for arm, p in (("without", (0.1, 0.5)), ("with", (0.9, 0.95))):
            key = f"runs/e1/{arm}-1"
            answers[(key, grade.question("names the file")["instructions"])] = p[0]
            answers[(key, grade.question("cites evidence")["instructions"])] = p[1]
        calls: list[tuple[str, str]] = []

        def judge_batch(states: dict, questions: dict, **_kwargs: str) -> FakeBatch:
            return FakeBatch(states, questions, answers)

        def completion(
            prompt: str, *, model: str, schema: dict, **_kwargs: str
        ) -> FakeHandle:
            calls.append((prompt, model))
            if "weak" in schema["properties"]:
                return FakeHandle(
                    {"weak": [], "missing": ["no check that the rule loads"]},
                    answered_on,
                )
            return FakeHandle(
                {"passed": True, "evidence": "line 3 names it"}, answered_on
            )

        return judge_batch, completion, calls

    def test_judge_verdicts_and_second_opinion_for_uncertain_ones(self) -> None:
        judge_batch, completion, calls = self.fakes("q/other@upstream")
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            asyncio.run(
                grade.grade(self.out, judge_batch, completion, second="@council-sol")
            )
        summary = printed.getvalue()
        self.assertRegex(
            summary, r"^Graded \d+ runs: \d+ expectations passed, \d+ failed"
        )
        self.assertIn("1 second opinions on q/other", summary)
        self.assertIn("aggregate with report.py", summary)
        grading = json.loads((self.out / "runs/e1/without-1/grading.json").read_text())
        without = grading["expectations"]
        self.assertEqual(
            [(g["text"], g["passed"]) for g in without],
            [("names the file", False), ("cites evidence", True)],
        )
        self.assertEqual(without[1]["evidence"], "line 3 names it")
        self.assertEqual(without[1]["second_model"], "q/other")
        self.assertNotIn("second_model", without[0])
        self.assertEqual(grading["second_model"], "q/other")
        self.assertEqual({m for _, m in calls}, {"@council-sol"})
        opinions = [
            json.loads(p)["expectation"]
            for p, _ in calls
            if "expectation" in json.loads(p)
        ]
        self.assertEqual(
            opinions,
            ["cites evidence"],
            "only the uncertain verdict gets a second opinion",
        )
        feedback = json.loads((self.out / "eval_feedback.json").read_text())
        self.assertEqual(feedback["e1"]["missing"], ["no check that the rule loads"])

    def test_second_is_never_empty_or_the_executor_model(self) -> None:
        judge_batch, completion, calls = self.fakes("q/other")
        for second in ("", "p/exec:high", "p/exec:low"):
            with self.subTest(second=second), self.assertRaises(ValueError):
                asyncio.run(
                    grade.grade(self.out, judge_batch, completion, second=second)
                )
        self.assertEqual(calls, [], "refused before any call")
        self.assertFalse((self.out / "runs/e1/without-1/grading.json").exists())

    def test_without_second_uncertain_verdicts_stay_open(self) -> None:
        judge_batch, completion, calls = self.fakes("q/other")
        asyncio.run(grade.grade(self.out, judge_batch, completion))
        grading = json.loads((self.out / "runs/e1/without-1/grading.json").read_text())
        cites = grading["expectations"][1]
        self.assertIsNone(cites["passed"], "an uncertain verdict is never a pass")
        self.assertTrue(cites["unadjudicated"])
        self.assertEqual(calls, [], "no model call without a second model")
        feedback = json.loads((self.out / "eval_feedback.json").read_text())
        self.assertIn("critique skipped", feedback["e1"]["error"])

    def test_second_opinions_from_any_executor_vendor_are_refused(self) -> None:
        index_file = self.out / "index.json"
        index = json.loads(index_file.read_text())
        index["model"] = "anthropic/claude-opus-5-5:high"
        index_file.write_text(json.dumps(index))
        for answered_on in (
            "openrouter/anthropic/claude-sonnet-5-5:low",
            "p/other@upstream",
        ):
            judge_batch, completion, _ = self.fakes(answered_on)
            with self.subTest(answered_on=answered_on):
                with self.assertRaisesRegex(ValueError, "executor vendor"):
                    asyncio.run(
                        grade.grade(self.out, judge_batch, completion, second="@same")
                    )
                self.assertFalse(any(self.out.glob("runs/*/*/grading.json")))

    def test_second_opinion_vendor_comes_from_its_model_family_not_its_route(
        self,
    ) -> None:
        index_file = self.out / "index.json"
        index = json.loads(index_file.read_text())
        index["model"] = "openai-codex/gpt-6.2-sol"
        index_file.write_text(json.dumps(index))
        for model in (
            "openrouter/openai/gpt-6.2-astra",
            "azure/gpt-6.2-sol-pro",
        ):
            with (
                self.subTest(model=model),
                self.assertRaisesRegex(ValueError, "executor vendor"),
            ):
                judge_batch, completion, _ = self.fakes(model)
                asyncio.run(
                    grade.grade(self.out, judge_batch, completion, second="@same")
                )

    def test_refusal_cancels_in_flight_opinions_without_starting_queued_ones(
        self,
    ) -> None:
        self.add_eval("e2")
        self.add_eval("e3")
        first_wave = asyncio.Event()
        starts = cancelled = 0
        refused_call = 2

        class Blocked(FakeHandle):
            async def result(self) -> dict:
                await asyncio.Future()

            def cancel(self) -> None:
                nonlocal cancelled
                cancelled += 1

        class Refused(FakeHandle):
            async def result(self) -> dict:
                await first_wave.wait()
                return self.value

        def completion(_prompt: str, **_kw: Any) -> FakeHandle:
            nonlocal starts
            starts += 1
            if starts == MAX_MODEL_CALLS:
                first_wave.set()
            answer = {"passed": True, "evidence": "ok"}
            if starts == refused_call:
                return Refused(answer, "p/exec")
            return Blocked(answer, "q/other")

        async def run() -> None:
            await asyncio.wait_for(
                grade.grade(self.out, uncertain_batch, completion, second="@same"), 0.5
            )

        with self.assertRaises(ValueError):
            asyncio.run(run())
        self.assertEqual(starts, MAX_MODEL_CALLS)
        self.assertEqual(cancelled, MAX_MODEL_CALLS - 1)
        self.assertFalse(any(self.out.glob("runs/*/*/grading.json")))

    def test_a_failed_critique_keeps_the_grades(self) -> None:
        judge_batch, opinions, _ = self.fakes("q/other")

        class Failing(FakeHandle):
            def wait(self) -> dict:
                msg = "rate limited"
                raise RuntimeError(msg)

        def completion(
            prompt: str, *, model: str, schema: dict, **kw: str
        ) -> FakeHandle:
            if "weak" in schema["properties"]:
                return Failing({}, "q/other")
            return opinions(prompt, model=model, schema=schema, **kw)

        asyncio.run(
            grade.grade(self.out, judge_batch, completion, second="@council-sol")
        )
        for arm in ("without", "with"):
            grading = json.loads(
                (self.out / f"runs/e1/{arm}-1/grading.json").read_text()
            )
            self.assertEqual(len(grading["expectations"]), 2)
        feedback = json.loads((self.out / "eval_feedback.json").read_text())
        self.assertEqual(feedback["e1"], {"error": "rate limited"})

    def add_eval(self, ev_id: str) -> None:
        """A second eval whose runs copy e1's."""
        index = json.loads((self.out / "index.json").read_text())
        index["evals"][ev_id] = index["evals"]["e1"]
        for arm in ("without", "with"):
            src, dst = self.out / f"runs/e1/{arm}-1", self.out / f"runs/{ev_id}/{arm}-1"
            dst.mkdir(parents=True)
            for f in src.iterdir():
                (dst / f.name).write_text(f.read_text())
            index["runs"].append(
                {
                    "eval": ev_id,
                    "arm": arm,
                    "rep": 1,
                    "status": "done",
                    "dir": str(dst.relative_to(self.out)),
                }
            )
        (self.out / "index.json").write_text(json.dumps(index))

    def test_judge_batches_start_before_any_is_drained(self) -> None:
        self.add_eval("e2")
        _, completion, _ = self.fakes("q/other")
        events: list[tuple[str, str]] = []

        class Recorded(FakeBatch):
            def __init__(self, ev_id: str, *args: dict) -> None:
                super().__init__(*args)
                self.ev_id = ev_id

            async def drain_iter(
                self, _timeout: float
            ) -> AsyncIterator[tuple[str, FakeItem]]:
                events.append(("drain", self.ev_id))
                async for item in super().drain_iter(_timeout):
                    yield item

        def judge_batch(states: dict, questions: dict, *, intent: str) -> FakeBatch:
            ev_id = intent.removeprefix("Grading ")
            events.append(("start", ev_id))
            answers = {
                (k, q["instructions"]): 0.9 for k in states for q in questions.values()
            }
            return Recorded(ev_id, states, questions, answers)

        asyncio.run(
            grade.grade(self.out, judge_batch, completion, second="@council-sol")
        )
        first_drain = next(i for i, (kind, _) in enumerate(events) if kind == "drain")
        self.assertEqual(events[:first_drain], [("start", "e1"), ("start", "e2")])

    def test_a_ready_eval_finishes_second_opinions_and_starts_critique_first(
        self,
    ) -> None:
        self.add_eval("e2")
        _, complete, _ = self.fakes("antigravity-cli/gemini-4-neon")
        critique_started = asyncio.Event()

        class HeldJudge(FakeBatch):
            async def drain_iter(
                self, timeout_s: float
            ) -> AsyncIterator[tuple[str, FakeItem]]:
                await asyncio.wait_for(critique_started.wait(), 0.2)
                async for item in super().drain_iter(timeout_s):
                    yield item

        def judge_batch(states: dict, questions: dict, *, intent: str) -> FakeBatch:
            if intent == "Grading e1":
                return HeldJudge(
                    states,
                    questions,
                    {
                        (k, q["instructions"]): 0.9
                        for k in states
                        for q in questions.values()
                    },
                )
            return uncertain_batch(states, questions)

        def completion(prompt: str, **kw: Any) -> FakeHandle:
            if "graded_runs" in json.loads(prompt) and not critique_started.is_set():
                self.assertFalse(
                    any(self.out.glob("runs/*/*/grading.json")),
                    "the slow batch still has no verdicts",
                )
                critique_started.set()
            return complete(prompt, **kw)

        try:
            asyncio.run(
                grade.grade(self.out, judge_batch, completion, second="@council-neon")
            )
        except TimeoutError:
            self.fail("the ready eval's critique was blocked by the slow judge batch")
        self.assertTrue((self.out / "runs/e2/with-1/grading.json").exists())

    def test_second_model_starts_more_work_when_a_later_handle_finishes(self) -> None:
        self.add_eval("e2")
        self.add_eval("e3")
        first_wave, more_work = asyncio.Event(), asyncio.Event()
        active = starts = peak = 0

        class Counted(FakeHandle):
            def __init__(self, value: dict, *, first: bool) -> None:
                super().__init__(value, "q/other")
                self.first = first

            def wait(self) -> dict:
                if self.first and not more_work.is_set():
                    msg = "the oldest completion waits for work beyond the first eight"
                    raise AssertionError(msg)
                return self.value

            async def result(self) -> dict:
                nonlocal active
                await first_wave.wait()
                if self.first:
                    await more_work.wait()
                active -= 1
                return self.value

        def completion(_prompt: str, *, schema: dict, **_kw: str) -> Counted:
            nonlocal active, starts, peak
            active += 1
            starts += 1
            peak = max(peak, active)
            if starts == MAX_MODEL_CALLS:
                first_wave.set()
            if starts == MAX_MODEL_CALLS + 1:
                more_work.set()
            value = (
                {"weak": [], "missing": []}
                if "weak" in schema["properties"]
                else {"passed": True, "evidence": "ok"}
            )
            return Counted(value, first=starts == 1)

        async def run() -> None:
            await asyncio.wait_for(
                grade.grade(
                    self.out, uncertain_batch, completion, second="@council-sol"
                ),
                0.5,
            )

        asyncio.run(run())
        self.assertEqual(peak, MAX_MODEL_CALLS)


if __name__ == "__main__":
    unittest.main()
