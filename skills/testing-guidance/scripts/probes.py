"""Run and score read-only probes of guidance routing."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, cast

import sandbox
from common import say
from guidance import arm_key, guidance_read, skill_hint, unlisted
from runner import READ_ONLY_TOOLS, OmpLimits, Trial, start_trial
from trial_sessions import (
    assistant_model,
    json_events,
    metric_blocker,
    observed_models,
    session_metrics,
    successful_read,
)
from workspace import SetupError, cleanup_run_work, prepare_work

if TYPE_CHECKING:
    from collections.abc import Sequence
    from concurrent.futures import Future, ThreadPoolExecutor
    from pathlib import Path
    from typing import TextIO

    from runner import Plan, Runner

PROBE_MAX_TIME = "5m"
PROBE_MAX_COST = Decimal(1)  # USD
PROBE_TOOL_CALLS = 4  # not triggered after this many other tool calls


class TriggerProbe:
    def __init__(self, target: tuple[str, str]) -> None:
        self.target = target
        self.triggered = False
        self.calls = 0
        self.loaded: list[str] = []
        self.models: set[str] = set()
        self.pending: dict[str, tuple[str, str]] = {}

    def reached_limit(self) -> bool:
        return self.triggered or (self.calls >= PROBE_TOOL_CALLS and not self.pending)

    def record_message(self, message: dict) -> None:
        if message.get("role") == "assistant":
            if model := assistant_model(message):
                self.models.add(model)
            for call in message.get("content") or []:
                if call.get("type") != "toolCall" or self.calls >= PROBE_TOOL_CALLS:
                    continue
                self.calls += 1
                if read := guidance_read(call):
                    self.pending[call["id"]] = read
        elif message.get("role") == "toolResult" and (
            read := successful_read(message, self.pending)
        ):
            scheme, name = read
            if scheme == "skill" and name not in self.loaded:
                self.loaded.append(name)
            self.triggered = self.triggered or read == self.target

    def listen(self, proc: subprocess.Popen) -> int:
        # Runner.omp always opens stdout with PIPE.
        for event in json_events(cast("TextIO", proc.stdout)):
            if event.get("type") != "message_end":
                continue
            self.record_message(event.get("message") or {})
            if self.reached_limit():
                proc.kill()
                break
        return proc.wait()


def probe_trigger(
    runner: Runner, plan: Plan, arm: str, job: tuple[int, dict, int]
) -> dict:
    i, query, rep = job
    meta = {"query": i, "rep": rep}
    ticket = runner.admit(PROBE_MAX_COST)
    if ticket is None:
        return {**meta, "status": f"skipped: {runner.stopped}"}
    args = runner.args
    run_dir = probe_dir(args.out, arm) / f"q{i}-{rep}"
    work = None
    box = None
    cost = Decimal(0)
    try:
        shutil.rmtree(run_dir, ignore_errors=True)
        run_dir.mkdir(parents=True)
        try:
            work = prepare_work(query, args.evals.parent)
        except (OSError, subprocess.SubprocessError) as error:
            runner.stop(f"fixture failed (q{i}): {error}")
            return {**meta, "status": f"error: {error}"}
        started = start_trial(
            runner,
            plan,
            arm,
            Trial(
                work, query, args.evals.parent, run_dir, PROBE_MAX_COST, read_only=True
            ),
        )
        if isinstance(started, str):
            return {**meta, "status": f"error: {started}"}
        box = started
        if not runner.session_may_start():
            return {**meta, "status": f"skipped: {runner.stopped}"}
        proc = runner.omp(
            [query["query"]],
            box,
            run_dir / "session",
            OmpLimits(PROBE_MAX_TIME, PROBE_MAX_COST, READ_ONLY_TOOLS),
        )
        probe = TriggerProbe((plan.kind, plan.name))
        exit_code = probe.listen(proc)
        cost = max(
            session_metrics(run_dir / "session", query["query"])["cost"],
            runner.revoke(box),
        )
        meta["models"] = sorted(probe.models)
        if exit_code and not probe.reached_limit():
            return {**meta, "status": f"error: omp exited {exit_code}"}
        return {
            **meta,
            "status": "done",
            "triggered": probe.triggered,
            "loaded": probe.loaded,
            "cost": float(cost),
        }
    finally:
        try:
            cost = max(cost, runner.revoke(box))
            cleanup_run_work(work)
        finally:
            runner.charge(cost, ticket)


def query_verdict(probes: list[dict], reps: int) -> str:
    """loaded or unloaded by a strict majority of the planned reps, otherwise inconclusive."""
    done = [r for r in probes if r["status"] == "done"]
    loads = sum(r["triggered"] for r in done)
    if loads * 2 > reps:
        return "loaded"
    if (len(done) - loads) * 2 > reps:
        return "unloaded"
    return "inconclusive"


def probe_dir(out: Path, arm: str) -> Path:
    """Where an arm's trigger probes and their triggers.json go."""
    return out / "triggers" / arm_key(arm, "-")


@dataclass(frozen=True)
class ArmProbes:
    """One arm's trigger queries and its probes' results."""

    arm: str
    queries: list[dict]
    results: list[dict]


def report_triggers(runner: Runner, name: str, probed: ArmProbes, record: dict) -> None:
    """`record`: admit_invocation's record of the eval file, for triggers.json."""
    args = runner.args
    arm, queries, results = probed.arm, probed.queries, probed.results
    print(f"Triggers, {arm} arm:")
    rows = []
    for i, q in enumerate(queries):
        probes = [r for r in results if r["query"] == i]
        done = [r for r in probes if r["status"] == "done"]
        verdict = query_verdict(probes, args.reps)
        ok = verdict == ("loaded" if q["should_trigger"] else "unloaded")
        orders = [" > ".join(r["loaded"]) or "none" for r in done]
        rows.append(
            {
                "query": q["query"],
                "should_trigger": q["should_trigger"],
                "verdict": verdict,
                "runs": len(done),
                "correct": ok,
                "loaded": orders,
                "probes": probes,
            }
        )
        mark = "ok  " if ok else ("??  " if verdict == "inconclusive" else "MISS")
        print(
            f"{mark} {sum(r['triggered'] for r in done)}/{args.reps} loaded, should={q['should_trigger']}: {q['query'][:90]}"
            + ("" if ok else f"\n     skills loaded, in order: {' | '.join(orders)}")
        )
    sides = {
        side: [r for r in rows if r["should_trigger"] is side] for side in (True, False)
    }
    counts = {
        side: {
            "correct": sum(r["correct"] for r in s),
            "inconclusive": sum(r["verdict"] == "inconclusive" for r in s),
            "of": len(s),
        }
        for side, s in sides.items()
    }
    print(
        f"Should load: {counts[True]['correct']}/{counts[True]['of']} loaded, "
        f"{counts[True]['inconclusive']} inconclusive; near misses: "
        f"{counts[False]['correct']}/{counts[False]['of']} stayed unloaded, "
        f"{counts[False]['inconclusive']} inconclusive"
    )
    models = observed_models([r for r in results if r["status"] == "done"])
    print(f"Models: {', '.join(models) or 'unknown'}")
    withheld = trigger_withheld(runner, results, rows)
    accuracy = sum(r["correct"] for r in rows) / len(rows)
    where = probe_dir(args.out, arm)
    where.mkdir(parents=True, exist_ok=True)  # every probe may be skipped
    (where / "triggers.json").write_text(
        json.dumps(
            {
                "target": name,
                "arm": arm,
                **record,
                "accuracy": None if withheld else accuracy,
                "withheld": withheld,
                "should_load": counts[True],
                "near_misses": counts[False],
                "models": models,
                "queries": rows,
                "spent_usd": float(
                    sum(Decimal(str(r.get("cost", 0))) for r in results)
                ),
            },
            indent=2,
        )
    )
    if withheld:
        print(f"Trigger accuracy ({arm}) withheld: {withheld}")
    else:
        print(f"Trigger accuracy ({arm}): {accuracy:.4f}")


def trigger_withheld(
    runner: Runner, results: list[dict], rows: list[dict]
) -> str | None:
    """Why the accuracy would mislead: unfinished or mixed runs, a side with no verdict, or an undecided query."""
    undecided = [
        label
        for side, label in ((True, "should-load"), (False, "near-miss"))
        if all(
            r["verdict"] == "inconclusive" for r in rows if r["should_trigger"] is side
        )
    ]
    return (
        metric_blocker(results)
        or runner.stopped
        or (f"no conclusive {' or '.join(undecided)} query" if undecided else None)
        or (
            "inconclusive queries"
            if any(r["verdict"] == "inconclusive" for r in rows)
            else None
        )
    )


def probing_arms(plan: Plan, arms: Sequence[str]) -> list[str]:
    """The arms whose target an agent can choose from a listing, each with its hint."""
    probing = []
    for arm in arms:
        source = plan.sources[arm]
        if source is None:
            continue
        if reason := unlisted(plan.kind, source):
            print(f"{arm} arm: no trigger probes: {reason}")
            continue
        if plan.kind == "skill":
            hint, origin, _ = skill_hint(source / "SKILL.md")
            print(f"hint ({arm}): {hint}  [{origin}]")
        probing.append(arm)
    return probing


def preflight_triggers(
    pool: ThreadPoolExecutor,
    runner: Runner,
    plan: Plan,
    arms: Sequence[str],
    queries: list[dict],
) -> list[Future]:
    """Free checks of each query's fixture and isolation under each arm, run in `pool`."""
    return [
        pool.submit(preflight_probe, runner, plan, arm, i, query)
        for arm in arms
        for i, query in enumerate(queries)
    ]


def preflight_probe(runner: Runner, plan: Plan, arm: str, i: int, query: dict) -> None:
    """Free check of one query's fixture and isolation: no model calls."""
    if runner.stopped:
        return
    args = runner.args
    run_dir = probe_dir(args.out, arm) / f"q{i}-dry-run"
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    work = None
    try:
        work = prepare_work(query, args.evals.parent)
        plan.preflight(
            runner,
            arm,
            Trial(work, query, args.evals.parent, run_dir, Decimal(0), read_only=True),
        )
    except SetupError as error:
        runner.stop(str(error))
        say(f"q{i} {arm}: {error}")
    except (
        ValueError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
        sandbox.Unavailable,
    ) as error:
        runner.stop(f"isolation failed: {error}")
        say(f"q{i} {arm}: isolation failed: {error}")
    finally:
        cleanup_run_work(work)


def probe_jobs(
    arms: Sequence[str], queries: list[dict], reps: int
) -> list[tuple[str, tuple[int, dict, int]]]:
    return [
        (arm, (i, q, rep))
        for arm in arms
        for i, q in enumerate(queries)
        for rep in range(1, reps + 1)
    ]


def report_probes(
    runner: Runner,
    name: str,
    probed: list[tuple[tuple[str, tuple[int, dict, int]], dict]],
    record: dict,
) -> None:
    """Each probing arm's triggers.json, from probe_jobs' jobs paired with their results."""
    for arm in dict.fromkeys(arm for (arm, _), _ in probed):
        mine = [r for (a, _), r in probed if a == arm]
        queries = list({i: q for (a, (i, q, _)), _ in probed if a == arm}.values())
        report_triggers(runner, name, ArmProbes(arm, queries, mine), record)
