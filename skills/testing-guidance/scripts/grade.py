"""Grade a trial iteration's expectations with omp's judge, from a Python eval cell.

    exec(read("skill://testing-guidance/scripts/grade.py"))
    await grade(Path("<run --out>"), judge_batch, completion, second="@<role>")

Each run's expectations go to `judge_batch` as yes/no questions over a state holding only the
task, the final answer, the diff and the check results, never the arm. A verdict between 0.2 and
0.8 gets a second opinion with evidence from `completion` on `second`, a model role that must
answer on a different vendor than the runs. Each eval moves from its judge batch to second
opinions to a critique (eval_feedback.json). All judge batches start together; at most eight
second-model requests are in flight. No grading.json is written until all second opinions succeed.
"""

from __future__ import annotations

import asyncio
import json
import re
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

UNCERTAIN = (0.2, 0.8)
FINAL_ANSWER_CHAR_LIMIT = 20_000
DIFF_CHAR_LIMIT = 30_000
PASS_PROBABILITY = 0.5
_SECOND_MODEL_LIMIT = 8  # opinions and critiques share the model's quota
RUBRIC = (
    "The state shows a coding agent's task, its final answer, the diff of the files it changed and the "
    "results of automated checks. Judge only from that evidence. Answer yes only when the evidence shows "
    "the expectation holds in substance; wording that claims it without the work counts as no, and so does "
    "missing evidence. Expectation: "
)
SECOND = {
    "type": "object",
    "properties": {"passed": {"type": "boolean"}, "evidence": {"type": "string"}},
    "required": ["passed", "evidence"],
}
CRITIQUE = {
    "type": "object",
    "properties": {
        "weak": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "expectation": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["expectation", "reason"],
            },
        },
        "missing": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["weak", "missing"],
}


LOCKFILES = {"Cargo.lock", "bun.lock", "package-lock.json", "uv.lock"}


def without_lockfiles(diff: str) -> str:
    """The diff with each lockfile's hunks replaced by one line, so real changes fit in the grader's view."""
    parts = re.split(r"(?m)^(?=diff --git )", diff)
    kept = []
    for part in parts:
        newline = part.find("\n")
        header = part if newline == -1 else part[:newline]
        if Path(header.rsplit(" b/", 1)[-1]).name in LOCKFILES:
            kept.append(f"{header}\n[lockfile changed; contents omitted]\n")
        else:
            kept.append(part)
    return "".join(kept)


def check_key(check: dict) -> tuple[str, str]:
    """A check by name and by the definition that produced it."""
    return check["name"], check["id"]


def planned_results(checks: list[dict], planned: list[dict]) -> list[dict]:
    """The results of the planned checks, matched by name and definition; stale results are no evidence."""
    keys = {check_key(c) for c in planned}
    return [c for c in checks if check_key(c) in keys]


def state(run_dir: Path, target: str, planned: list[dict]) -> dict:
    """What the grader sees of one run: never the arm, the target's name masked, and only planned check results."""
    metrics = json.loads((run_dir / "metrics.json").read_text())
    checks = json.loads((run_dir / "checks.json").read_text())
    diff = without_lockfiles((run_dir / "diff.patch").read_text())
    # The whole name only: `council` is masked, `council-neon` (another name) is not.
    mask = re.compile(rf"(?<![\w-]){re.escape(target)}(?![\w-])", re.IGNORECASE)
    final = mask.sub(
        "[the guidance]", (run_dir / "final.md").read_text()[:FINAL_ANSWER_CHAR_LIMIT]
    )
    changes = mask.sub("[the guidance]", diff[:DIFF_CHAR_LIMIT]) + (
        "\n[diff truncated]" if len(diff) > DIFF_CHAR_LIMIT else ""
    )
    return {
        "task": metrics["prompt"],
        "final_answer": final,
        "changes": changes,
        "checks": [
            {"name": c["name"], "passed": c["passed"]}
            for c in planned_results(checks, planned)
        ],
    }


def question(text: str) -> dict:
    return {
        "type": "bool",
        "instructions": RUBRIC + text,
        "criteria": {
            "true": "The evidence shows it holds.",
            "false": "It does not hold, or the evidence does not show it.",
        },
    }


def answered_by(handle: Any) -> str:
    """The provider/id of the attempt that answered a finished completion handle."""
    model = next(a["model"] for a in handle.attempts if a["outcome"] == "succeeded")
    return model.split("@", 1)[0]


def without_thinking(model: str) -> str:
    """The provider/id without an optional thinking-level suffix."""
    return model.split(":", 1)[0]


def _vendor(model: str) -> str:
    provider, _, model_id = without_thinking(model).lower().partition("/")
    family = model_id.rsplit("/", 1)[-1]
    for prefix, vendor in (
        ("claude", "anthropic"),
        ("gpt", "openai"),
        ("gemini", "google"),
    ):
        if family.startswith(prefix):
            return vendor
    return provider


class SecondOpinion:
    """Share one concurrency limit for all second-model calls in an iteration."""

    def __init__(self, completion: Callable, second: str, executors: set[str]) -> None:
        self.completion, self.second = completion, second
        self.vendors = {_vendor(model) for model in executors}
        self.slots = asyncio.Semaphore(_SECOND_MODEL_LIMIT)
        self.failed = False

    async def answer(
        self, prompt: dict, system: str, schema: dict, *, required: bool
    ) -> tuple[dict, str]:
        async with self.slots:
            if self.failed:
                # The TaskGroup will propagate the failure; don't start more paid work meanwhile.
                raise asyncio.CancelledError
            try:
                handle = self.completion(
                    json.dumps(prompt), model=self.second, system=system, schema=schema
                )
                try:
                    answer = await handle
                except asyncio.CancelledError:
                    # Cancelling the await doesn't cancel the host's completion.
                    handle.cancel()
                    raise
                model = answered_by(handle)
                vendor = _vendor(model)
                if vendor in self.vendors:
                    msg = (
                        f"second={self.second!r} answered on {model} from executor vendor {vendor}; "
                        "pass a role that answers on a different vendor"
                    )
                    raise ValueError(msg)
                return answer, model
            except RuntimeError, ValueError:
                if required:
                    self.failed = True
                raise


async def _drain(batch: Any) -> dict[str, dict]:
    verdicts: dict[str, dict] = {}
    try:
        async for key, item in batch.drain_iter(1800):
            if not item.ok:
                msg = f"judge failed on {key}: {item.error}"
                raise RuntimeError(msg)
            verdicts[key] = item.answers
    except asyncio.CancelledError:
        # The host batch outlives the Python iterator unless explicitly cancelled.
        batch.cancel()
        raise
    return verdicts


def _grade_expectations(
    expectations: list[str], verdict: dict, opinions: dict[int, tuple] | None
) -> list[dict]:
    """Each expectation's grade; `opinions` holds the second opinions on uncertain ones by
    index, None without a second model."""
    graded = []
    for i, text in enumerate(expectations):
        p = float(verdict[f"e{i}"]["bool"])
        entry = {
            "text": text,
            "passed": p >= PASS_PROBABILITY,
            "p_yes": round(p, 3),
            "evidence": "",
        }
        if uncertain(p):
            if (
                opinions is None
            ):  # no second model: the verdict stays open, never a pass
                entry.update(passed=None, unadjudicated=True)
            else:
                answer, model = opinions[i]
                entry.update(
                    passed=bool(answer["passed"]),
                    evidence=answer["evidence"],
                    second_model=model,
                )
        graded.append(entry)
    return graded


def uncertain(p: float) -> bool:
    return UNCERTAIN[0] < p < UNCERTAIN[1]


def executor_models(out: Path, index: dict) -> set[str]:
    """The requested model and every model a finished run reported."""
    models = {index["model"]} if index["model"] else set()
    for r in index["runs"]:
        if r["status"] == "done":
            metrics = json.loads((out / r["dir"] / "metrics.json").read_text())
            models.update(metrics["models"])
    return models


CRITIC = (
    "You review an eval's expectations. List expectations that a wrong or lazy output would also pass "
    "(weak), and important outcomes visible in the runs that no expectation checks (missing). "
    "A control or boundary case may correctly pass in every arm: flag a criterion only when it "
    "accepts behavior that would be wrong for the task. "
    "Raise only gaps the eval author would act on."
)


def _start_judges(
    out: Path, index: dict, judge_batch: Callable
) -> dict[str, tuple[dict, dict, Any]]:
    prepared = []
    for ev_id, spec in index["evals"].items():
        runs = [
            r["dir"]
            for r in index["runs"]
            if r["eval"] == ev_id and r["status"] == "done"
        ]
        if spec["expectations"] and runs:
            states = {d: state(out / d, index["name"], spec["checks"]) for d in runs}
            prepared.append((ev_id, spec, states))
    # Every eval's judge batch runs before any is drained.
    return {
        ev_id: (
            spec,
            states,
            judge_batch(
                states,
                {f"e{i}": question(t) for i, t in enumerate(spec["expectations"])},
                intent=f"Grading {ev_id}",
            ),
        )
        for ev_id, spec, states in prepared
    }


async def _opinions(
    expectations: list[str], states: dict, verdicts: dict, ask: SecondOpinion | None
) -> dict[str, dict[int, tuple]]:
    if ask is None:
        return {}
    tasks: dict[str, dict[int, asyncio.Task]] = {}
    async with asyncio.TaskGroup() as group:
        for d, run_state in states.items():
            for i, text in enumerate(expectations):
                if uncertain(float(verdicts[d][f"e{i}"]["bool"])):
                    tasks.setdefault(d, {})[i] = group.create_task(
                        ask.answer(
                            {"state": run_state, "expectation": text},
                            RUBRIC + "the one in the input.",
                            SECOND,
                            required=True,
                        )
                    )
    return {
        d: {i: task.result() for i, task in run.items()} for d, run in tasks.items()
    }


async def _critique(
    spec: dict, states: dict, graded: dict, ask: SecondOpinion | None
) -> dict:
    if ask is None:
        return {"error": "no second model: critique skipped"}
    prompt = {
        "task": spec["prompt"],
        "category": spec["category"],
        "expectations": spec["expectations"],
        "graded_runs": [
            {"state": run_state, "verdicts": graded[d]}
            for d, run_state in islice(states.items(), 4)
        ],
    }
    try:
        answer, critic = await ask.answer(prompt, CRITIC, CRITIQUE, required=False)
    except (RuntimeError, ValueError) as error:  # Advisory only; keep the run grades.
        return {"error": str(error)}
    return {**answer, "model": critic}


def _write_grades(out: Path, graded: dict[str, list[dict]]) -> None:
    for d, expectations in graded.items():
        models = sorted(
            {e["second_model"] for e in expectations if "second_model" in e}
        )
        (out / d / "grading.json").write_text(
            json.dumps(
                {
                    "second_model": ", ".join(models) or None,
                    "expectations": expectations,
                },
                indent=2,
            )
        )


async def grade(
    out: Path, judge_batch: Callable, completion: Callable, *, second: str | None = None
) -> None:
    out = Path(out)
    index = json.loads((out / "index.json").read_text())
    model = index["model"] or ""
    if second is not None and without_thinking(second) in (
        "",
        without_thinking(model),
    ):
        msg = (
            f"second={second!r}: pass a model role (@role) outside "
            f"the executor's vendor ({model or 'session default'})"
        )
        raise ValueError(msg)
    ask = (
        SecondOpinion(completion, second, executor_models(out, index))
        if second
        else None
    )
    cases = _start_judges(out, index, judge_batch)

    async def evaluate(
        spec: dict, states: dict, batch: Any, critiques: asyncio.TaskGroup
    ) -> tuple[dict, asyncio.Task]:
        verdicts = await _drain(batch)
        if missing := next((d for d in states if d not in verdicts), None):
            msg = f"the judge returned no verdict for {missing}; rerun grade()"
            raise RuntimeError(msg)
        expectations = spec["expectations"]
        opinions = await _opinions(expectations, states, verdicts, ask)
        graded = {
            d: _grade_expectations(expectations, verdicts[d], opinions.get(d))
            for d in states
        }
        return graded, critiques.create_task(_critique(spec, states, graded, ask))

    try:
        async with asyncio.TaskGroup() as critiques:
            async with asyncio.TaskGroup() as evaluations:
                jobs = {
                    ev_id: evaluations.create_task(
                        evaluate(spec, states, batch, critiques)
                    )
                    for ev_id, (spec, states, batch) in cases.items()
                }
            # Commit grades only once all required opinions succeed. Don't wait for advice.
            finished = {ev_id: job.result() for ev_id, job in jobs.items()}
            for graded, _ in finished.values():
                _write_grades(out, graded)
    except ExceptionGroup as errors:
        # Preserve the direct error for a single failure; report every concurrent failure.
        error = errors
        while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
            error = error.exceptions[0]
        if error is errors:
            raise
        raise error from None
    feedback = {ev_id: review.result() for ev_id, (_, review) in finished.items()}
    (out / "eval_feedback.json").write_text(json.dumps(feedback, indent=2))
    print(
        summary(
            [g for graded, _ in finished.values() for g in graded.values()], feedback
        )
    )


def summary(runs: list[list[dict]], feedback: dict[str, dict]) -> str:
    """One line for the agent that graded: what was written, and the next step."""
    entries = [e for run in runs for e in run]
    verdicts = [e["passed"] for e in entries]
    models = sorted({e["second_model"] for e in entries if "second_model" in e})
    seconds = sum("second_model" in e for e in entries)
    critiqued = sum("error" not in f for f in feedback.values())
    return (
        f"Graded {len(runs)} runs: {verdicts.count(True)} expectations passed, "
        f"{verdicts.count(False)} failed, {verdicts.count(None)} unadjudicated; "
        f"{seconds} second opinions"
        + (f" on {', '.join(models)}" if models else "")
        + f"; critiques for {critiqued}/{len(feedback)} evals in eval_feedback.json. "
        "Next: aggregate with report.py."
    )
