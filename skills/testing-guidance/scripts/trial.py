#!/usr/bin/env python3
"""Run omp trials of one skill, rule or command, each arm isolated from the others.

  approve   show the user an eval file's criteria and plan, and record their approval
  run       run each eval of an eval file under each arm in a throwaway copy of its fixture,
            longest first, and probe its trigger queries under each arm with the target
  triggers  measure whether trigger queries make the agent load the target (one arm)
  rules     check a triggered rule's offline cases with `omp ttsr test` (no model calls)
  recheck   replay saved patches and run the current checks without model calls
  hint      print the line the model sees for a skill

Arms: `with` (the working copy of the target, frozen when the invocation starts),
`without` (the target removed), `old=<git-rev>` (the target at that revision) and
`old=<git-rev>:<path>` (another file or skill at that revision, installed under the
target's name: the predecessor of a renamed or merged target; `<path>` is relative to the
repository root).

Eval files: a dev set (evals/<name>/evals.json, and other dev files beside it) and held-out
batches (evals/<name>/heldout-<K>/evals.json with "heldout": true, every case and query
with its author). A paid run or triggers invocation needs <file dir>/approval.json, written
by `approve` with the user's answer, for the file as it is now (its criteria: cases,
expectations, checks with what they read, fixtures and setups), the model, arms, reps and
budget it uses. A held-out batch decides one candidate: its first paid invocation records the
target in <batch dir>/decision.json and another target is refused; its one full run (every
case) is recorded in full-run.json as its first session starts, so later invocations rerun
only some cases and one that starts no session leaves the batch untouched.

A paid invocation spends from its approval's journal, ${XDG_CACHE_HOME:-~/.cache}/omp-trials/
approvals/<sha256 of approval.json>/spend.db, shared by every invocation under it. A session
starts only when the budget left covers its whole cap; its cap counts until its cost settles,
also when its invocation died. Sessions in flight start at 4, grow by one per run up to
--jobs and halve when the provider throttles.

Isolation (run, triggers, recheck): each session, its setup and its checks run in a
bubblewrap sandbox on a pasta network (sandbox.py): own PID namespace, read-only host root,
empty HOME, no host sockets, host loopback only on the eval set's host_ports. The provider
credential stays on the host with a broker that gives each session its own bearer, limited
to its cost cap. Without bwrap, pasta or the broker the run refuses to start; --no-sandbox
runs on the host instead. Trigger probes offer only read, grep, glob and find. Sessions read
the user's guidance as copied to <out>/guidance at the start and the arms as frozen then, so
the guard watches only what later runs read from the host: the eval file's directory, its
fixtures, these scripts and --sandbox-ro paths; --no-sandbox keeps the live guidance and
guards the user's guidance and the target's repository.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

import common
import evalfile
import guidance
import probes
import runner as trial_runner
import trial_sessions
import workspace

if TYPE_CHECKING:
    from collections.abc import Sequence


def prepare_args(args: argparse.Namespace) -> None:
    """Absolute paths (trials run elsewhere and overlays name them); refuse paid trials inside a trial."""
    for key in ("target", "evals", "out"):
        setattr(args, key, getattr(args, key).resolve())
    if not args.dry_run:
        if os.environ.get("OMP_TRIAL"):
            sys.exit(
                "this session is itself a trial: paid trials inside it are refused; use --dry-run or report the plan"
            )
        if not args.model or not args.model.strip():
            sys.exit("paid trials require --model")


def select_evals(args: argparse.Namespace, data: dict) -> tuple[list[dict], int]:
    """The evals this invocation runs, and how many the file holds before --eval and --limit."""
    every = data.get("evals", [])
    if args.eval and (unknown := sorted(set(args.eval) - {e["id"] for e in every})):
        sys.exit(f"unknown --eval id: {', '.join(unknown)}")
    selected = [e for e in every if not args.eval or e["id"] in args.eval][: args.limit]
    if not selected:
        sys.exit(f"no evals in {args.evals}")
    return selected, len(every)


def dry_run_line(args: argparse.Namespace, arms: Sequence[str], count: str) -> str:
    """The line `transcript.py dry-run` accepts as proof of a passing dry run."""
    return (
        f"dry run ok: target={args.target} evals={args.evals} "
        f"arms={','.join(arms)} {count}"
    )


def admit_invocation(
    args: argparse.Namespace, data: dict, arms: Sequence[str]
) -> tuple[dict, trial_runner.Runner]:
    """What the index records of the eval file, and the runner. A paid invocation must be
    approved and spends from its approval's journal; on a held-out batch it must not be
    spent and claims the batch's decision (run_iteration claims its one full run)."""
    batch = data.get("heldout") is True
    approval, journal = None, None
    if not args.dry_run:
        if batch and data.get("spent") is True:
            sys.exit(
                f"refused: {args.evals} is spent: it decided a candidate; write a fresh heldout-<K> batch"
            )
        approval, path = evalfile.check_approval(args, data, arms)
        journal = trial_runner.Journal(path)
    record = {
        "evals_file": str(args.evals),
        "heldout": batch,
        "spent": data.get("spent") is True,
        "approval": None
        if approval is None
        else {k: approval[k] for k in ("criteria", "model", "reps", "budget", "goal")},
        "target_id": evalfile.target_id(args.target),
    }
    if journal is not None and batch:
        evalfile.claim_decision(args.evals, record["target_id"])
    budget = Decimal(0) if approval is None else common.dollars(approval["budget"])
    return record, trial_runner.Runner(args, args.out, journal, budget)


def text_field(name: str, text: str) -> list[str]:
    first, *rest = text.splitlines() or [""]
    return [f"  {name}: {first}", *(f"    {line}" for line in rest)]


def author_text(item: dict) -> str:
    author = item.get("author")
    return f"{author['agent']} ({author['model']})" if author else "-"


def case_lines(e: dict) -> list[str]:
    """One case as approve shows it to the user."""
    facts = [
        f"{key} {value}"
        for key, value in (
            ("category", e.get("category")),
            ("family", e.get("family")),
            ("side", e.get("side")),
            ("author", e.get("author") and author_text(e)),
            ("origin", e.get("origin")),
        )
        if value
    ]
    lines = [e["id"] + (": " + ", ".join(facts) if facts else "")]
    for i, prior in enumerate(e.get("prior_prompts", []), 1):
        lines += text_field(f"prior prompt {i}", prior)
    lines += text_field("prompt", e["prompt"])
    if e.get("baseline_prompt"):
        lines += text_field("baseline_prompt", e["baseline_prompt"])
    expectations = e.get("expectations", [])
    lines.append("  expectations:" + ("" if expectations else " none"))
    lines += [f"    - {x}" for x in expectations]
    checks = [c["name"] for c in e.get("checks", [])]
    lines.append(f"  checks: {', '.join(checks) or 'none'}")
    if (repo := e.get("repo")) is not None:
        lines.append(f"  starts from: {repo}@{e.get('rev') or 'HEAD'}")
    else:
        lines.append(f"  starts from: {e.get('fixture') or 'an empty directory'}")
    if e.get("setup"):
        lines += text_field("setup", e["setup"])
    lines.append(f"  max_time: {e.get('max_time', evalfile.RUN_MAX_TIME)}")
    return lines


def approval_plan(args: argparse.Namespace, data: dict, kind: str) -> list[str]:
    """What approve shows the user: every case and query, the gaps and the sessions."""
    batch = data.get("heldout") is True
    evals, queries = data.get("evals", []), data.get("triggers", [])
    title = f"Held-out batch {args.evals.parent.name}" if batch else "Dev set"
    lines = [f"{title}: {args.evals}"]
    for e in evals:
        lines += case_lines(e)
    if queries:
        lines.append("Trigger queries:")
        lines += [
            f"  {'should load' if q['should_trigger'] else 'near miss'}, "
            f"author {author_text(q)}: {q['query']}"
            for q in queries
        ]
    lines += evalfile.composition(data)
    reps, iterations = args.reps, args.iterations
    runs = len(evals) * len(args.arm) * reps * iterations
    loading = [arm for arm in args.arm if arm != "without"]
    probe_count = (
        len(queries) * reps * iterations * len(loading) if kind != "command" else 0
    )
    lines.append(
        f"Sessions: {len(evals)} cases x {len(args.arm)} arms x {reps} reps x "
        f"{iterations} iterations = {runs}"
        + (
            f", plus {len(queries)} queries x {reps} reps x {iterations} iterations x "
            f"{len(loading)} arms with the target = {probe_count}"
            if probe_count
            else ""
        )
        + f"; {runs + probe_count} in total"
    )
    # Every session in flight reserves its whole cap: the budget needs that much on top.
    caps = [trial_runner.RUN_MAX_COST] if evals else []
    if largest := max(
        [*caps, *([probes.PROBE_MAX_COST] if probe_count else [])], default=0
    ):
        margin = largest * trial_runner.DEFAULT_JOBS
        lines.append(
            f"In flight: up to {trial_runner.DEFAULT_JOBS} sessions x ${largest:.2f}, the largest cap = "
            f"${margin:.2f} reserved; approve the expected spend plus ${margin:.2f}"
        )
    lines.append(
        f"Model {args.model}; arms {', '.join(args.arm)}; budget ${args.budget}; "
        f"goal: {args.goal}"
    )
    return lines


def cmd_approve(args: argparse.Namespace) -> None:
    """Show the user the eval file's criteria and plan; with --answer, record their answer."""
    args.evals = args.evals.resolve()
    kind, _ = guidance.target_kind(args.target)
    data = evalfile.load_evals(args.evals)
    print("\n".join(approval_plan(args, data, kind)))
    problems = [
        f"--{key} is empty"
        for key in ("model", "goal")
        if not getattr(args, key).strip()
    ]
    if args.answer is not None and not args.answer.strip():
        problems.append("--answer is empty")
    if bad := [arm for arm in args.arm if not guidance.valid_arm(arm)]:
        problems.append(
            f"--arm {', '.join(bad)}: with, without, old=<git-rev> or old=<git-rev>:<path>"
        )
    if data.get("heldout") is True:
        if args.iterations != 1:
            problems.append("a held-out batch decides once: --iterations 1")
        shared = sorted(
            {
                item["author"]["agent"]
                for item in [*data.get("evals", []), *data.get("triggers", [])]
                if item["author"]["model"] == args.model
            }
        )
        for agent in shared:  # no council: same-model subagents wrote the batch
            print(f"author {agent} shares the executor's model {args.model}")
        problems += evalfile.batch_overlaps(args.evals, data)
    if problems:
        sys.exit("not approved:\n" + "\n".join(problems))
    criteria = evalfile.criteria_id(args.evals, data)
    print(f"Criteria digest: {criteria}")
    if args.answer is None:
        print(
            "not approved: show the user this plan, then rerun with --answer <their reply>"
        )
        return
    approval = {
        "criteria": criteria,
        "model": args.model,
        "arms": args.arm,
        "reps": args.reps,
        "iterations": args.iterations,
        "budget": float(args.budget),
        "goal": args.goal,
        "answer": args.answer,
        "at": common.now(),
    }
    path = args.evals.parent / evalfile.APPROVAL
    path.write_text(json.dumps(approval, indent=2) + "\n")
    print(f"approved: {path}")


def run_arms(args: argparse.Namespace) -> list[str]:
    return args.arm or ["without", "with"]


def cmd_run(args: argparse.Namespace) -> None:
    prepare_args(args)
    data = evalfile.load_evals(args.evals)
    evals, eligible = select_evals(args, data)
    queries = [] if args.eval else data.get("triggers", [])[: args.limit]
    print(
        "\n".join(evalfile.composition(data))
        if args.dry_run
        else evalfile.composition_line(data)
    )
    record, runner = admit_invocation(args, data, run_arms(args))
    runner.claim()
    try:
        runner.isolate(
            trial_runner.start_isolation(
                args, args.out / "broker.log", args.out / "guidance"
            ),
            evalfile.live_inputs(args.evals, data, args.sandbox_ro),
            evalfile.writable_binds(args.evals, data),
        )
        run_iteration(args, runner, record, (evals, eligible, queries))
    finally:
        if runner.isolation is not None:
            runner.isolation.close()


def duration_estimates(out: Path, ids: Sequence[str]) -> dict[str, float]:
    """Each eval's median session seconds in the earlier invocations beside `out`."""
    estimates = {}
    for eval_id in ids:
        seconds = [
            s
            for m in out.parent.glob(f"*/runs/{eval_id}/*/metrics.json")
            if not m.is_relative_to(out) and (s := recorded_seconds(m)) is not None
        ]
        if seconds:
            estimates[eval_id] = statistics.median(seconds)
    return estimates


def recorded_seconds(metrics: Path) -> float | None:
    try:
        return float(json.loads(metrics.read_text())["seconds"])
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
    ):  # still being written, or no timing
        return None


def job_order(evals: list[dict], estimates: dict[str, float]) -> list[dict]:
    """Longest expected case first, so no slow case starts last; one without history counts
    its max_time."""
    return sorted(
        evals,
        key=lambda e: (
            -estimates.get(
                e["id"],
                common.duration_seconds(e.get("max_time", evalfile.RUN_MAX_TIME)),
            )
        ),
    )


def admit_paid(runner: trial_runner.Runner, largest: Decimal, *, full: bool) -> None:
    """Stop before any session when the `largest` cap never fits; for a held-out batch's
    `full` run, refuse one already taken and let the first session claim it."""
    batch = runner.args.evals.parent
    if full and (batch / evalfile.FULL_RUN).exists():
        sys.exit(f"refused: {evalfile.FULL_RUN_TAKEN}")
    if runner.affords(largest) and full:
        runner.full_run = batch


def run_iteration(
    args: argparse.Namespace,
    runner: trial_runner.Runner,
    record: dict,
    selection: tuple[list[dict], int, list[dict]],
) -> None:
    """Run the cases, longest first, then the trigger probes of every arm that installs a
    listed target, in one pool. `record`: admit_invocation's record of the eval file."""
    evals, eligible, queries = selection
    arms = run_arms(args)
    plan = trial_runner.Plan(args, arms, runner.isolation and runner.isolation.guidance)
    if (
        plan.kind == "command"
        and "without" in arms
        and any(not e.get("baseline_prompt") for e in evals)
    ):
        sys.exit("a command's without arm needs a baseline_prompt in every eval")
    reps = 1 if args.dry_run else args.reps  # isolation is the same in every rep
    ordered = job_order(evals, duration_estimates(args.out, [e["id"] for e in evals]))
    jobs = [
        (e, arm, rep) for e in ordered for rep in range(1, reps + 1) for arm in arms
    ]
    probing = (
        probes.probing_arms(plan, arms) if queries and plan.kind != "command" else []
    )
    trigger_jobs = probes.probe_jobs(probing, queries, reps)
    print(
        f"{plan.kind} {plan.name}: {len(evals)} evals x {len(arms)} arms x {reps} reps = "
        f"{len(jobs)} runs"
        + (
            f", {len(queries)} queries x {len(probing)} arms x {reps} reps = {len(trigger_jobs)} probes"
            if trigger_jobs
            else ""
        )
        + f"; {runner.budget_line()}"
    )
    root = args.evals.parent
    caps = [args.max_cost] * bool(evals) + [probes.PROBE_MAX_COST] * bool(trigger_jobs)
    if (
        not args.dry_run
    ):  # a held-out run of every case, however selected, is its full run
        admit_paid(runner, max(caps), full=record["heldout"] and len(evals) == eligible)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        cases = [
            pool.submit(trial_runner.run_one, runner, plan, root, job) for job in jobs
        ]
        if args.dry_run:
            checked = probes.preflight_triggers(pool, runner, plan, probing, queries)
            probed = []
        else:
            checked = []
            probed = [
                pool.submit(probes.probe_trigger, runner, plan, *job)
                for job in trigger_jobs
            ]
        results = [c.result() for c in cases]
        for check in checked:
            check.result()  # raises what preflight_probe does not report
        index = {
            "target": str(args.target),
            "kind": plan.kind,
            "name": plan.name,
            "arms": arms,
            "model": args.model,
            "references": [str(p) for p in plan.references],
            "arms_setup": {
                "hidden_skills": list(plan.hide_skills),
                "hidden_rules": list(plan.hide_rules),
            },
            **record,
            "eligible": eligible,
            "evals": {
                e["id"]: {
                    **evalfile.case_spec(e, root),
                    "max_cost": float(args.max_cost),
                }
                for e in evals
            },
            "runs": results,
        }
        write_index(args.out, index, runner, pending=bool(probed))
        if probed:
            print(
                f"Cases done: grade {args.out} now; trigger probes still run",
                flush=True,
            )
        probe_results = [p.result() for p in probed]
    if args.dry_run:
        if not runner.stopped:
            common.say(dry_run_line(args, arms, f"cases={len(evals)}/{eligible}"))
    else:  # after the probes, whose guard check can still stop the invocation
        report_cases(args.out, runner, results)
    if probed:
        paired = list(zip(trigger_jobs, probe_results, strict=True))
        probes.report_probes(runner, plan.name, paired, record)
        write_index(args.out, index, runner, pending=False)
    if runner.stopped or not args.dry_run:
        runner.finish()


def write_index(
    out: Path, index: dict, runner: trial_runner.Runner, *, pending: bool
) -> None:
    """index.json with the spend so far; while probes run (`pending`) it says so, and
    report.py refuses it. Replaced whole, so grading reads one version or the other."""
    spend = {"spent_usd": float(round(runner.spent, 4)), "stopped": runner.stopped}
    status = {"pending": "trigger probes"} if pending else {}
    partial = out / "index.json.partial"
    partial.write_text(json.dumps({**index, **spend, **status}, indent=2))
    partial.replace(out / "index.json")


def report_cases(out: Path, runner: trial_runner.Runner, results: list[dict]) -> None:
    if reason := trial_sessions.metric_blocker(results) or runner.stopped:
        print(f"Check results incomplete: {reason}")
    print(trial_runner.checks_line(out, results))


class Recheck:
    def __init__(
        self,
        iteration: Path,
        evals_path: Path,
        index: dict,
        isolation: trial_runner.Isolation | None = None,
    ) -> None:
        self.iteration = iteration
        self.eval_root = evals_path.parent
        self.cases = {
            case["id"]: case for case in evalfile.load_evals(evals_path)["evals"]
        }
        self.kind, self.name = index["kind"], index["name"]
        self.target = Path(index["target"])
        self.base = {"mcpServers": guidance.user_mcp_servers()}
        self.index = index
        self.isolation = isolation

    def prepare_overlay(
        self, work: Path, case: dict, arm: guidance.Arm, settings: dict
    ) -> workspace.Box:
        overlay = work.parent / "overlay.json"
        box, agent = trial_runner.trial_box(
            self.isolation, trial_runner.Trial(work, case, self.eval_root)
        )
        workspace.setup_work(box, case, self.eval_root)
        if (history := case.get("history")) is not None:
            workspace.link_history(agent, work, history)
        installed = guidance.install(
            arm, work, work.parent / "arm", agent / "skills", self.base
        )
        if self.kind == "skill":
            settings["skills"]["customDirectories"][0] = installed["skills"][
                "customDirectories"
            ][0]
        overlay.write_text(json.dumps(settings, indent=2))
        return box

    def checks_for(self, run: dict) -> tuple[Path, list[dict], list[dict]]:
        case = self.cases.get(run["eval"])
        if case is None:
            msg = "eval missing from the current set"
            raise ValueError(msg)
        run_dir = (self.iteration / run["dir"]).resolve()
        if run_dir == self.iteration or not run_dir.is_relative_to(self.iteration):
            msg = "run directory must stay inside the iteration"
            raise ValueError(msg)
        replay = workspace.read_replay(run_dir, case)
        old = json.loads((run_dir / "checks.json").read_text())
        settings = json.loads((run_dir / "overlay.json").read_text())
        source = guidance.frozen_arm_source(
            self.iteration / "arms", self.target, run["arm"]
        )
        work = workspace.prepare_work(case, self.eval_root)
        try:
            hide_skills, hide_rules = (
                self.hidden_in_without() if source is None else ((), ())
            )
            arm = guidance.Arm(
                self.kind,
                self.name,
                source,
                hide_skills,
                hide_rules,
                guidance.project_path(self.kind, self.target),
            )
            box = self.prepare_overlay(work, case, arm, settings)
            base = workspace.apply_replay(work, run_dir, replay)
            for artifact in ("final.md", "events.jsonl"):
                shutil.copyfile(run_dir / artifact, work.parent / artifact)
            if (run_dir / "session").is_dir():  # omp may exit before writing a session
                shutil.copytree(
                    run_dir / "session", work.parent / "session", symlinks=True
                )
            checks = trial_runner.run_checks(box, case, self.eval_root, base)
        finally:
            shutil.rmtree(work.parent)
        return run_dir, old, checks

    def hidden_in_without(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """User skills and rules the without arm hid."""
        hidden = self.index["arms_setup"]
        return tuple(hidden["hidden_skills"]), tuple(hidden["hidden_rules"])


def cmd_recheck(args: argparse.Namespace) -> None:
    iteration = args.iteration.resolve()
    index = json.loads((iteration / "index.json").read_text())
    if pending := index.get("pending"):
        sys.exit(f"{iteration}: run still has {pending} going; recheck once it exits")
    frozen = iteration / "guidance"  # what the runs saw, when they ran in the sandbox
    isolation = trial_runner.start_isolation(
        args, None, frozen if frozen.is_dir() else None
    )
    if isolation is not None:
        isolation.protected = evalfile.live_inputs(
            args.evals, evalfile.load_evals(args.evals), args.sandbox_ro
        )
    try:
        recheck_iteration(
            iteration, index, Recheck(iteration, args.evals.resolve(), index, isolation)
        )
    finally:
        if isolation is not None:
            isolation.close()


def recheck_iteration(iteration: Path, index: dict, recheck: Recheck) -> None:
    """Recheck every finished run, or none when one cannot be rebuilt as the iteration ran."""
    updates = []
    failed = False
    for run in index["runs"]:
        if run["status"] != "done":
            continue
        label = f"{run['eval']} {run['arm']} #{run['rep']}"
        try:
            run_dir, old, checks = recheck.checks_for(run)
            updates.append((run_dir, label, old, checks))
        except (
            ValueError,
            OSError,
            sqlite3.Error,
            subprocess.SubprocessError,
        ) as error:
            failed = True
            detail = (
                error.stderr
                if isinstance(error, subprocess.CalledProcessError)
                else None
            )
            print(f"{label}: {detail.strip() if detail else error}", file=sys.stderr)
    if failed:
        sys.exit(1)
    write_rechecks(iteration, index, recheck, updates)


def write_rechecks(
    iteration: Path, index: dict, recheck: Recheck, updates: list[tuple]
) -> None:
    changed = 0
    for run_dir, label, old, checks in updates:
        (run_dir / "checks.json").write_text(json.dumps(checks, indent=2))
        (run_dir / "grading.json").unlink(missing_ok=True)
        before, after = [verdict(c) for c in old], [verdict(c) for c in checks]
        with (run_dir / "rechecks.jsonl").open("a") as record:
            record.write(
                json.dumps({"at": common.now(), "before": before, "after": after})
                + "\n"
            )
        if before != after:
            changed += 1
            print(
                f"{label}: checks {trial_runner.tally(old)} -> {trial_runner.tally(checks)}"
            )
    if updates:
        for ev, spec in index["evals"].items():
            if ev in recheck.cases:
                spec["checks"] = evalfile.check_specs(
                    recheck.cases[ev], recheck.eval_root
                )
        (iteration / "index.json").write_text(json.dumps(index, indent=2))
        for artifact in ("benchmark.json", "benchmark.md", "report.html"):
            (iteration / artifact).unlink(missing_ok=True)
        print(
            f"Rechecked {len(updates)} runs, {changed} changed; rerun grading and report. "
            "A changed check needs the user's approval (`approve`) before the next paid run."
        )


def verdict(check: dict) -> dict:
    """A check result as rechecks.jsonl records it: its identity and verdict."""
    return {k: check.get(k) for k in ("name", "id", "passed")}


def cmd_triggers(args: argparse.Namespace) -> None:
    prepare_args(args)
    kind, _ = guidance.target_kind(args.target)
    if kind == "command":
        sys.exit("commands are started by the user; they have no trigger to test")
    if args.arm == "without":
        sys.exit(
            "triggers measure whether the agent loads the target: use --arm with or old=<git-rev>"
        )
    data = evalfile.load_evals(args.evals)
    every = data.get("triggers", [])
    queries = every[: args.limit]
    if not queries:
        sys.exit(f"no trigger queries in {args.evals}")
    print(
        "\n".join(evalfile.composition(data))
        if args.dry_run
        else evalfile.composition_line(data)
    )
    record, runner = admit_invocation(args, data, [args.arm])
    runner.claim()
    try:
        runner.isolate(
            trial_runner.start_isolation(
                args, args.out / "broker.log", args.out / "guidance"
            ),
            evalfile.live_inputs(args.evals, data, args.sandbox_ro),
            evalfile.writable_binds(args.evals, data),
        )
        trigger_iteration(runner, (queries, len(every)), record)
    finally:
        if runner.isolation is not None:
            runner.isolation.close()


def trigger_iteration(
    runner: trial_runner.Runner, selection: tuple[list[dict], int], record: dict
) -> None:
    """`selection`: the queries this invocation probes, and how many the file holds."""
    args = runner.args
    queries, eligible = selection
    plan = trial_runner.Plan(
        args, [args.arm], runner.isolation and runner.isolation.guidance
    )
    source = plan.sources[args.arm]
    if source is None or (reason := guidance.unlisted(plan.kind, source)):
        # nothing ran: --out stays reusable
        shutil.rmtree(args.out / "arms")
        shutil.rmtree(args.out / "guidance", ignore_errors=True)
        (args.out / "broker.log").unlink(missing_ok=True)
        (args.out / evalfile.CLAIM).unlink()
        sys.exit(f"{args.arm} arm: {reason if source else 'no target installed'}")
    probes.probing_arms(plan, [args.arm])  # prints the hint
    if args.dry_run:
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for check in probes.preflight_triggers(
                pool, runner, plan, [args.arm], queries
            ):
                check.result()
        if runner.stopped:
            runner.finish()
        else:
            common.say(
                dry_run_line(args, [args.arm], f"queries={len(queries)}/{eligible}")
            )
        return
    jobs = probes.probe_jobs([args.arm], queries, args.reps)
    print(
        f"{len(queries)} queries x {args.reps} reps = {len(jobs)} runs; {runner.budget_line()}"
    )
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(
            pool.map(lambda job: probes.probe_trigger(runner, plan, *job), jobs)
        )
    paired = list(zip(jobs, results, strict=True))
    probes.report_probes(runner, plan.name, paired, record)
    runner.finish()


RULE_CASE_ENVELOPE = re.compile(
    r"^(?:\[[^\]\r\n]+#[0-9A-F]{4}\]|\*\*\* (?:Begin Patch|(?:Update|Add) File: [^\r\n]+)|"
    r"PUT (?:[1-9]\d*(?:\.=[1-9]\d*|\*)|[<>][1-9]\d*|>[1-9]\d*\*|>\$)(?::| @[A-Za-z0-9_-]+)|"
    r"CUT [1-9]\d*(?:\.=[1-9]\d*|\*)(?: @[A-Za-z0-9_-]+)?)\r?$",
    re.MULTILINE,
)


def copy_rule_for_test(rule: Path, scratch: Path) -> tuple[Path, bool]:
    """Strip only the top-level question and its value, preserving the rest byte for byte."""
    lines = rule.read_bytes().splitlines(keepends=True)
    closing = next(
        (i for i, line in enumerate(lines[1:], 1) if line.rstrip(b"\r\n") == b"---"),
        None,
    )
    if closing is None or lines[0].rstrip(b"\r\n") != b"---":
        msg = f"{rule.name}: missing or unclosed frontmatter"
        raise ValueError(msg)
    question = next(
        (
            i
            for i in range(1, closing)
            if re.match(rb"""(?:question|'question'|"question")[ \t]*:""", lines[i])
        ),
        None,
    )
    if question is not None:
        end = question + 1
        for i in range(end, closing):
            if not lines[i].strip():
                continue
            if not lines[i].startswith((b" ", b"\t")):
                break
            end = i + 1
        del lines[question:end]
    copy = scratch / rule.name
    copy.write_bytes(b"".join(lines))
    return copy, question is not None


def rule_case_snippet(case: dict) -> str:
    snippet = case["snippet"]
    # Mined cases may hold an agent's mistaken paste.
    if "fires" in case and RULE_CASE_ENVELOPE.search(snippet):
        msg = "a rule case is what the matcher sees: the added lines of one file"
        raise ValueError(msg)
    return snippet


def rule_case_verdict(rule: Path, case: dict) -> str:
    snippet = rule_case_snippet(case)
    source = case.get("source", "tool")
    cmd = [
        "omp",
        "ttsr",
        "test",
        "--rule",
        str(rule),
        "--source",
        source,
        "--json",
        "--file",
        "-",
    ]
    if source == "tool":
        tool = case.get("tool", "edit")
        if tool in ("edit", "write") and not case.get("path"):
            msg = f"a {tool} rule case requires path"
            raise ValueError(msg)
        cmd += ["--tool", tool]
    for key in ("path", "agent"):
        if case.get(key):
            cmd += [f"--{key}", case[key]]
    out = subprocess.run(
        cmd,
        input=snippet,
        capture_output=True,
        text=True,
        cwd=rule.parent,
        timeout=10,
        check=False,
    )
    if out.returncode:
        msg = f"omp exited {out.returncode}: {out.stderr.strip() or out.stdout.strip()}"
        raise ValueError(msg)
    result = json.loads(out.stdout)
    triggered = result["triggered"]
    evaluated = triggered + result["notTriggered"]
    if len(evaluated) != 1 or evaluated[0]["name"] != rule.stem:
        msg = f"omp did not evaluate exactly the isolated rule {rule.stem}"
        raise ValueError(msg)
    if evaluated[0].get("question"):
        msg = "omp still sees a judge question; refusing to count this verdict"
        raise ValueError(msg)
    return "fires" if triggered else "quiet"


def live_rule_agreement(
    name: str, case: dict, verdict: str, *, judged: bool
) -> bool | None:
    """Whether the offline verdict matches live delivery, for a single-file edit with an exact
    delivery record (the others are not scored)."""
    if "delivered" not in case or case.get("delivery") != "exact" or judged:
        return None
    return verdict == ("fires" if name in case["delivered"] else "quiet")


def try_rule_case(rule: Path, case: dict) -> tuple[str | None, str | None]:
    """(verdict, None), or (None, why the case could not be tested)."""
    try:
        return rule_case_verdict(rule, case), None
    except (
        KeyError,
        OSError,
        TypeError,
        ValueError,
        subprocess.TimeoutExpired,
    ) as error:
        return None, str(error)


def score_rule_cases(
    rule: Path, cases: list[dict], name: str, *, judged: bool
) -> Counter[str]:
    """Test every case at once (each is one `omp ttsr test`); print only failures,
    disagreements with live delivery and errors; return the tallies."""
    with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
        outcomes = list(pool.map(lambda case: try_rule_case(rule, case), cases))
    tally: Counter[str] = Counter()
    for i, (case, (verdict, error)) in enumerate(zip(cases, outcomes, strict=True), 1):
        if verdict is None:
            tally["errors"] += 1
            print(f"ERROR: case {i}: {error}")
            continue
        sample = (
            f"{case.get('path', case.get('source', 'tool'))} {case['snippet'][:60]!r}"
        )
        if "fires" in case:
            want = "fires" if case["fires"] else "quiet"
            tally["expected"] += 1
            tally["passed"] += verdict == want
            if verdict != want:
                print(f"FAIL: expected {want}, got {verdict}: {sample}")
        elif (same := live_rule_agreement(name, case, verdict, judged=judged)) is None:
            tally["unscored"] += 1
            tally["unscored_fires"] += verdict == "fires"
        else:
            tally["compared"] += 1
            tally["agree"] += same
            if not same:
                live = "quiet" if verdict == "fires" else "fires"
                print(
                    f"DIFF: offline {verdict}, live {live}: {sample} "
                    f"({case.get('transcript', '?')}:L{case.get('line', '?')})"
                )
    return tally


def cmd_rules(args: argparse.Namespace) -> None:
    kind, name = guidance.target_kind(args.target)
    if kind != "rule":
        sys.exit("rules needs a rules/*.md target")
    cases = evalfile.load_evals(args.evals).get("rule_cases", [])
    if not cases:
        sys.exit("the eval set has no rule_cases")
    with tempfile.TemporaryDirectory(prefix="omp-rule-test-") as scratch:
        try:
            rule, judged = copy_rule_for_test(args.target, Path(scratch))
        except (OSError, ValueError) as error:
            sys.exit(error)
        mode = "scope+prefilter; judge not run" if judged else "scope+condition"
        print(f"{name}: {mode}")
        tally = score_rule_cases(rule, cases, name, judged=judged)
    if tally["expected"]:
        print(f"{name}: {tally['passed']}/{tally['expected']} passed ({mode})")
    if tally["compared"]:
        print(
            f"{name}: offline agrees with live delivery on {tally['agree']}/"
            f"{tally['compared']} single-file edits with exact delivery records ({mode})"
        )
    if tally["unscored"]:
        print(
            f"{name}: {tally['unscored']} cases not scored (no expected verdict, no exact "
            f"single-file delivery); {tally['unscored_fires']} fire offline"
        )
    if tally["errors"]:
        print(f"{name}: {tally['errors']} case(s) could not be tested")
    sys.exit(0 if tally["passed"] == tally["expected"] and not tally["errors"] else 1)


def cmd_hint(args: argparse.Namespace) -> None:
    kind, _ = guidance.target_kind(args.target)
    if kind != "skill":
        sys.exit("hint needs a skill; rule descriptions are listed verbatim")
    hint, origin, source_len = guidance.skill_hint(args.target / "SKILL.md")
    print(
        f"Source description: {source_len} characters\n{hint}\n[{origin}; {len(hint)} listing characters]"
    )


def cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    target_options = argparse.ArgumentParser(add_help=False)
    target_options.add_argument(
        "--target",
        type=guidance.target_path,
        required=True,
        help="skill dir or its SKILL.md, rules/<name>.md or commands/<name>.md",
    )
    isolation = argparse.ArgumentParser(add_help=False)
    isolation.add_argument(
        "--no-sandbox",
        action="store_true",
        help=(
            "run sessions and checks on the host as you, with your credentials, sockets and "
            "processes in reach (default: a bubblewrap sandbox on a pasta network with host "
            "loopback reachable only on the eval set's host_ports, and the provider "
            "credential kept outside by a broker; the run refuses to start without it)"
        ),
    )
    isolation.add_argument(
        "--sandbox-ro",
        action="append",
        type=Path,
        metavar="PATH",
        help="another host path the sandbox shows read-only (default: toolchains on PATH, "
        "~/.rustup, ~/.nvm/versions, omp plugins and user skill directories); repeatable",
    )
    approve = sub.add_parser(
        "approve",
        parents=[target_options],
        help="show the user an eval file's criteria and plan; record their approval",
        description=(
            "Validate the eval file, print every case and query with its criteria, the "
            "composition gaps, the session count and the criteria digest for the user to "
            "read; with --answer, write <file dir>/approval.json with their answer. A paid "
            "run or triggers needs it: the file as approved (checks and the scripts they "
            "reach included), the model, arms from --arm, at most --reps and at most "
            "--budget."
        ),
    )
    approve.add_argument(
        "--evals", type=Path, required=True, help="a dev set or heldout-<K>/evals.json"
    )
    approve.add_argument(
        "--model",
        required=True,
        help="provider/id the sessions run on (a held-out author on it is flagged)",
    )
    approve.add_argument(
        "--arm",
        action="append",
        required=True,
        help="an arm the runs may use (with, without, old=<git-rev>[:<path>]); repeatable",
    )
    approve.add_argument(
        "--reps",
        type=common.positive_int,
        required=True,
        help="most reps a run may use",
    )
    approve.add_argument(
        "--iterations",
        type=common.positive_int,
        required=True,
        help="iterations planned (a held-out batch: 1)",
    )
    approve.add_argument(
        "--budget",
        type=common.usd,
        required=True,
        help="total USD every paid run and trigger test under this approval may spend, "
        "whatever their --out",
    )
    approve.add_argument(
        "--goal", required=True, help="what the runs are to show, as the user put it"
    )
    approve.add_argument(
        "--answer",
        help="the user's reply to the printed plan, quoted verbatim; without it, approve "
        "prints the plan and its criteria digest and records nothing",
    )
    for name, helptext in (
        (
            "run",
            "run evals under each arm and probe the trigger queries (paid: needs approve)",
        ),
        (
            "triggers",
            "probe only the trigger queries, under one arm (read-only tools only; paid: needs approve)",
        ),
    ):
        p = sub.add_parser(name, parents=[target_options, isolation], help=helptext)
        p.add_argument("--evals", type=Path, required=True)
        p.add_argument(
            "--out",
            type=Path,
            required=True,
            help="a fresh directory for this iteration, outside the guarded trees",
        )
        p.add_argument("--model")
        p.add_argument(
            "--jobs",
            type=common.positive_int,
            default=trial_runner.DEFAULT_JOBS,
            help=f"most sessions at once (default {trial_runner.DEFAULT_JOBS}); the runner starts at "
            f"{trial_runner.START_JOBS} and halves when the provider throttles; fewer for fixtures "
            "that build or need much memory",
        )
    run = sub.choices["run"]
    run.add_argument(
        "--hide-references",
        action="store_true",
        help="in the without arm, also hide user skills and rules that link to the target",
    )
    run.add_argument(
        "--arm",
        action="append",
        help="with, without, old=<git-rev> or old=<git-rev>:<path> (a predecessor at a repo-relative path); repeatable (default: without, with)",
    )
    run.add_argument("--reps", type=common.positive_int, default=3)
    run.add_argument(
        "--eval",
        action="append",
        help="run only this eval id, and no trigger probes; repeatable",
    )
    run.add_argument(
        "--limit",
        type=common.positive_int,
        help="run only the first N evals and probe only the first N trigger queries",
    )
    run.add_argument(
        "--max-cost",
        type=common.cost_cap,
        default=trial_runner.RUN_MAX_COST,
        help=f"USD cap per session (default {trial_runner.RUN_MAX_COST}); raise it for "
        "whole-repository fixtures",
    )
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="install each arm and check its isolation; no model calls",
    )
    trig = sub.choices["triggers"]
    trig.set_defaults(
        hide_references=False
    )  # its arm installs the target: nothing to hide
    trig.add_argument("--arm", default="with")
    trig.add_argument("--reps", type=common.positive_int, default=3)
    trig.add_argument(
        "--limit", type=common.positive_int, help="probe only the first N queries"
    )
    trig.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the queries and check each one's isolation; no model calls",
    )
    rules = sub.add_parser(
        "rules", parents=[target_options], help="offline cases of a triggered rule"
    )
    rules.add_argument("--evals", type=Path, required=True)
    recheck = sub.add_parser(
        "recheck",
        parents=[isolation],
        help="replay saved patches and run the current checks",
    )
    recheck.add_argument("iteration", type=Path)
    recheck.add_argument("--evals", type=Path, required=True)
    sub.add_parser(
        "hint", parents=[target_options], help="the line the model sees for a skill"
    )
    return parser


def main() -> None:
    args = cli().parse_args()
    {
        "approve": cmd_approve,
        "run": cmd_run,
        "recheck": cmd_recheck,
        "triggers": cmd_triggers,
        "rules": cmd_rules,
        "hint": cmd_hint,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
