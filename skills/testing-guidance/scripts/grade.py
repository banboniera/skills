"""Grade a trial iteration's expectations with omp's judge, from a Python eval cell.

    exec(read("skill://testing-guidance/scripts/grade.py"))
    await grade(Path("<run --out>"), judge_batch, completion)

Each run's expectations go to `judge_batch` as yes/no questions over a state holding only the
task, the final answer, the diff and the check results, never the arm. A verdict between 0.2 and
0.8 gets a second opinion with evidence from `completion` on the slow model. Each eval then gets
one critique of its expectations (eval_feedback.json). Writes grading.json into every run dir.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

UNCERTAIN = (0.2, 0.8)
FINAL_ANSWER_CHAR_LIMIT = 20_000
DIFF_CHAR_LIMIT = 30_000
PASS_PROBABILITY = 0.5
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


LOCKFILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "bun.lock",
    "bun.lockb",
    "Cargo.lock",
    "poetry.lock",
    "uv.lock",
    "Gemfile.lock",
    "go.sum",
}


def without_lockfiles(diff: str) -> str:
    """The diff with each lockfile's hunks replaced by one line, so real changes fit in the grader's view."""
    parts = re.split(r"(?m)^(?=diff --git )", diff)
    kept = []
    for part in parts:
        header = part.split("\n", 1)[0]
        if Path(header.rsplit(" b/", 1)[-1]).name in LOCKFILES:
            kept.append(f"{header}\n[lockfile changed; contents omitted]\n")
        else:
            kept.append(part)
    return "".join(kept)


def planned_results(checks: list[dict], planned: list | None) -> list[dict]:
    """The results of the planned checks, matched by definition when the plan records one; stale results are no evidence."""
    if planned is None:
        return checks
    by_id = bool(planned) and all(isinstance(c, dict) and "id" in c for c in planned)

    def key(c: dict | str) -> tuple[str, str | None]:
        return (
            (c, None)
            if isinstance(c, str)
            else (c["name"], c.get("id") if by_id else None)
        )

    keys = {key(c) for c in planned}
    return [c for c in checks if key(c) in keys]


def state(run_dir: Path, target: str, planned: list | None = None) -> dict:
    """What the grader sees of one run: never the arm, the target's name masked, and only planned check results."""
    metrics = json.loads((run_dir / "metrics.json").read_text())
    checks = (
        json.loads((run_dir / "checks.json").read_text())
        if (run_dir / "checks.json").exists()
        else []
    )
    diff = (
        without_lockfiles((run_dir / "diff.patch").read_text())
        if (run_dir / "diff.patch").exists()
        else ""
    )
    # The whole name only: `council` is masked, `council-neon` (another name) is not.
    mask = re.compile(rf"(?<![\w-]){re.escape(target)}(?![\w-])", re.IGNORECASE)
    final = mask.sub(
        "[the guidance]", (run_dir / "final.md").read_text()[:FINAL_ANSWER_CHAR_LIMIT]
    )
    changes = mask.sub("[the guidance]", diff[:DIFF_CHAR_LIMIT]) + (
        "\n[diff truncated]" if len(diff) > DIFF_CHAR_LIMIT else ""
    )
    return {
        "task": metrics.get("prompt", ""),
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


def ask_slow(completion: Callable, prompt: str, system: str, schema: dict) -> Any:
    """One `completion` call on the slow model; its handle's `wait()` blocks until the parsed answer."""
    return completion(prompt, model="slow", system=system, schema=schema).wait()


async def _judge_runs(
    judge_batch: Callable, states: dict, expectations: list[str], ev_id: str
) -> dict[str, dict]:
    questions = {f"e{i}": question(t) for i, t in enumerate(expectations)}
    batch = judge_batch(states, questions, intent=f"Grading {ev_id}")
    verdicts: dict[str, dict] = {}
    async for key, item in batch.drain_iter(1800):
        if not item.ok:
            msg = f"judge failed on {key}: {item.error}"
            raise RuntimeError(msg)
        verdicts[key] = item.answers
    return verdicts


def _grade_expectations(
    expectations: list[str], verdict: dict, run_state: dict, completion: Callable
) -> list[dict]:
    graded = []
    for i, text in enumerate(expectations):
        p = float(verdict[f"e{i}"]["bool"])
        entry = {
            "text": text,
            "passed": p >= PASS_PROBABILITY,
            "p_yes": round(p, 3),
            "evidence": "",
        }
        if UNCERTAIN[0] < p < UNCERTAIN[1]:
            prompt = json.dumps({"state": run_state, "expectation": text})
            second = ask_slow(
                completion, prompt, RUBRIC + "the one in the input.", SECOND
            )
            entry.update(
                passed=bool(second["passed"]),
                evidence=second["evidence"],
                second_opinion=True,
            )
        graded.append(entry)
    return graded


async def grade(
    out: Path, judge_batch: Callable, completion: Callable, *, critique: bool = True
) -> None:
    out = Path(out)
    index = json.loads((out / "index.json").read_text())
    feedback: dict[str, Any] = {}
    for ev_id, spec in index["evals"].items():
        expectations = spec.get("expectations") or []
        runs = [
            r["dir"]
            for r in index["runs"]
            if r["eval"] == ev_id and r.get("status") == "done"
        ]
        if not expectations or not runs:
            continue
        states = {d: state(out / d, index["name"], spec.get("checks")) for d in runs}
        verdicts = await _judge_runs(judge_batch, states, expectations, ev_id)
        for d in runs:
            if d not in verdicts:
                msg = f"the judge returned no verdict for {d}; rerun grade()"
                raise RuntimeError(msg)
            graded = _grade_expectations(
                expectations, verdicts[d], states[d], completion
            )
            (out / d / "grading.json").write_text(
                json.dumps({"expectations": graded}, indent=2)
            )
        if critique:
            sample = [
                {
                    "state": states[d],
                    "verdicts": json.loads((out / d / "grading.json").read_text())[
                        "expectations"
                    ],
                }
                for d in runs[:4]
            ]
            prompt = json.dumps(
                {
                    "task": spec["prompt"],
                    "category": spec.get("category"),
                    "expectations": expectations,
                    "graded_runs": sample,
                }
            )
            system = (
                "You review an eval's expectations. List expectations that a wrong or lazy output would also pass "
                "(weak), and important outcomes visible in the runs that no expectation checks (missing). "
                "A control or boundary case may correctly pass in every arm: flag a criterion only when it "
                "accepts behavior that would be wrong for the task. "
                "Raise only gaps the eval author would act on."
            )
            feedback[ev_id] = ask_slow(completion, prompt, system, CRITIQUE)
    if critique:
        (out / "eval_feedback.json").write_text(json.dumps(feedback, indent=2))
