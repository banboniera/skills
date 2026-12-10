"""Run trial cases within an invocation's sandbox and approved spend."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

import common
import sandbox
import state
from common import (
    STAND_IN_ROOT,
    STAND_INS,
    UNDECIDED,
    dollars,
    duration_seconds,
    expand_env,
    now,
    say,
    stand_in_name,
)
from evalfile import (
    CHECK_TIMEOUT,
    CLAIM,
    RUN_MAX_TIME,
    batch_artifacts,
    check_id,
    project_guidance_id,
)
from guidance import (
    PROJECT_RULES,
    Arm,
    arm_key,
    arm_source,
    context_destination,
    effective_base,
    freeze_project_guidance,
    install,
    is_triggered_rule,
    owner,
    project_path,
    project_read,
    references,
    target_kind,
    target_markers,
    trial_overlay,
)
from trial_sessions import json_events, session_metrics
from workspace import (
    Box,
    Guidance,
    SetupError,
    UnsafeCopyError,
    cache_bind,
    case_env,
    cleanup_run_work,
    commit_all,
    freeze_guidance,
    guard_snapshot,
    ignored_files,
    link_history,
    overlap_problem,
    prepare_work,
    sandbox_profile,
    save_replay,
    script_box,
    setup_work,
    stand_in_env,
)

if TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence


# Trigger probes only read: the verdict is whether the agent loads the target, and no other
# tool's first call (a deploy, a kill, a push) may run before the probe stops.
READ_ONLY_TOOLS = ("read", "grep", "glob", "find")


RUN_MAX_COST = Decimal(3)  # USD, a session's cap unless --max-cost sets one
# Sessions in flight: the runner starts at START_JOBS, adds one after each run the provider
# did not throttle and halves on a throttle, up to --jobs (DEFAULT_JOBS).
DEFAULT_JOBS = 8
START_JOBS = 4


@dataclass(frozen=True)
class OmpLimits:
    """What bounds a session: its time, its cost, and the only tools it may offer (None:
    the user's)."""

    max_time: str
    cap: Decimal
    tools: tuple[str, ...] | None = None


def short_budget(left: Decimal, cap: Decimal) -> str:
    return (
        f"the approved budget leaves ${left:.2f}, less than one run's cap ${cap:.2f}; "
        "ask the user before spending more"
    )


class Runner:
    """Starts paid omp sessions within the budget and stops every later one once something goes wrong."""

    def __init__(
        self,
        args: argparse.Namespace,
        out: Path,
        ledger: state.Ledger | None = None,
        invocation: str | None = None,
    ) -> None:
        """`ledger` and `invocation`: the approved plan's spend and this invocation's id (a
        paid invocation); a dry run has neither."""
        self.args = args
        self.out = out
        self.spent = Decimal(0)
        self.lock = threading.Condition()  # notified whenever a session settles
        self.stopped = ""
        self.ceiling = args.jobs
        self.limit = min(START_JOBS, args.jobs)
        self.active = 0
        self.throttled = 0  # the broker's throttle count at the last limit change
        self.ledger = ledger
        self.invocation = invocation
        self.budget = ledger.budget() if ledger else Decimal(0)
        self.guarded = [
            common.AGENT_DIR / "skills",
            common.AGENT_DIR / "rules",
            common.AGENT_DIR / "commands",
        ]
        target = args.target.resolve()
        directory = target if target.is_dir() else target.parent
        top = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        self.repo = Path(top) if top else None
        if self.repo is not None:
            self.guarded.append(self.repo)
        self.artifacts = (out.resolve(), *([ledger.path.parent] if ledger else []))
        self.isolation: Isolation | None = None
        self.before = self.snapshot()
        self.spent_before = ledger.total() if ledger else Decimal(0)
        self.batch: str | None = (
            None  # the registered held-out batch this invocation runs
        )
        # A held-out batch whose one full run this invocation is; claimed as its first
        # session starts, so an invocation that starts none leaves the batch untouched.
        self.full_run: str | None = None

    def claim(self) -> None:
        """Take --out for this invocation alone: earlier output stays intact, and of two
        invocations given one --out only the first to create its claim file runs."""
        self.out.mkdir(parents=True, exist_ok=True)
        if any(self.out.iterdir()):
            sys.exit(f"{self.out} holds earlier output; use a fresh --out")
        try:
            with (self.out / CLAIM).open("x") as claim:
                json.dump({"pid": os.getpid(), "at": now()}, claim)
        except FileExistsError:
            sys.exit(f"{self.out} holds earlier output; use a fresh --out")

    def isolate(
        self,
        isolation: Isolation | None,
        inputs: Sequence[Path],
        writable: Sequence[Path],
    ) -> None:
        """Run in `isolation`. Its sessions read the user's guidance and the arms as frozen at
        the start and see the host read-only under empty $HOME and PRIVATE_DIRS, so the guard
        watches only `inputs` (live_inputs), what the runner reads from the host for later
        runs, and the target's repository where the sandbox still shows it. Refuse a writable
        bind (`writable`) inside or around them or the repository."""
        self.isolation = isolation
        if isolation is None:
            return
        inputs = sorted({p.resolve() for p in inputs})
        repo = [self.repo.resolve()] if self.repo else []
        isolation.protected = [*inputs, *repo]
        for bind in writable:
            if problem := overlap_problem(bind.resolve(), isolation.protected, bind):
                sys.exit(problem)
        self.guarded = [*inputs, *(r for r in repo if not sandbox.hidden(r))]
        self.before = self.snapshot()

    def snapshot(self) -> dict[str, str]:
        """The guarded files now; in the sandbox without the approvals and held-out batches
        beside an eval file, which runs never read, including batches drafted meanwhile."""
        skip = batch_artifacts(self.guarded) if self.isolation is not None else ()
        return guard_snapshot(self.guarded, artifacts=self.artifacts, exclude=skip)

    def affords(self, cap: Decimal) -> bool:
        """Whether the budget left covers a run's `cap`; stop the invocation when it does not."""
        with self.lock:
            left = self.budget - self.ledger.total()
            if left < cap:
                self.stopped = self.stopped or short_budget(left, cap)
                self.lock.notify_all()
            return left >= cap

    def admit(self, cap: Decimal) -> int | None:
        """Record `cap` for one run in the plan's ledger and return its ticket, or None when no run
        may start.

        A run starts only on its full cap, below the worker limit. While runs in flight
        hold what it needs, wait for one to finish; with none in flight and too little
        left, stop.
        """
        with self.lock:
            while not self.stopped:
                if self.active < self.limit:
                    ticket = self.ledger.reserve(self.out, cap, self.invocation)
                    if ticket is not None:
                        self.active += 1
                        return ticket
                    refused = self.ledger.refusal(self.invocation)
                    if not refused and self.active == 0:
                        left = self.budget - self.ledger.total()
                        refused = short_budget(left, cap)
                    if refused:
                        self.stopped = refused
                        self.lock.notify_all()
                        return None
                self.lock.wait()  # charge() settles a run and frees a worker
            return None

    def stop(self, reason: str) -> None:
        with self.lock:
            self.stopped = self.stopped or reason
            self.lock.notify_all()

    def session_may_start(self) -> bool:
        """Require a paid ledger at dispatch. In one transaction check that the plan is
        still the newest approval and, for a held-out batch's full run, this invocation
        holds the claim (taken by its first session). Stop and return False on refusal."""
        with self.lock:
            ledger = self.ledger
            if ledger is None:
                msg = "session dispatch requires an approved plan ledger"
                raise RuntimeError(msg)
            with closing(state.connect(ledger.path)) as db:
                refused = state.dispatch(
                    db, ledger.plan_id, self.full_run, self.invocation
                )
            if refused is None:
                return True
            self.stopped = self.stopped or refused
            self.lock.notify_all()
            return False

    def charge(self, cost: Decimal, ticket: int) -> None:
        """Settle a finished run's exact cost; stop if files outside the trial changed; only
        then free its worker, so no waiting run starts past a stop."""
        amount = dollars(cost)
        try:
            with self.lock:
                self.spent += amount
                self.ledger.settle(ticket, amount, self.invocation)
            after = self.snapshot()
            changed = sorted(
                k
                for k in self.before.keys() | after.keys()
                if self.before.get(k) != after.get(k)
            )
            if changed:
                self.stop("files outside the trial changed: " + ", ".join(changed[:5]))
        finally:
            with self.lock:
                self.active -= 1
                self.adjust_limit()
                self.lock.notify_all()

    def adjust_limit(self) -> None:
        """Halve the worker limit when the provider throttled since the last change, else
        add one, within 1 and --jobs. Call with the lock held."""
        broker = self.isolation.broker if self.isolation is not None else None
        throttled = self.throttled
        if broker is not None:
            with broker.lock:
                throttled = broker.throttled
        if throttled > self.throttled:
            self.throttled = throttled
            self.limit = max(1, self.limit // 2)
        else:
            self.limit = min(self.ceiling, self.limit + 1)

    def session_args(
        self, session: Path, tools: Sequence[str] | None = None
    ) -> list[str]:
        cmd = ["omp", "--no-title", "--session-dir", str(session)]
        if self.args.model:
            cmd += ["--model", self.args.model]
        if tools is not None:
            cmd += ["--tools", ",".join(tools)]
        return cmd

    def rpc_state(
        self, box: Box, session: Path, tools: Sequence[str] | None = None
    ) -> dict:
        """omp's get_state for the trial's settings, over RPC: no prompt goes to a provider."""
        cmd = [*self.session_args(session, tools), "--mode", "rpc", "--no-ui"]
        probe = box.run(
            cmd, timeout=30, stdin_text='{"id":"state","type":"get_state"}\n'
        )
        if probe.returncode != 0:
            msg = (
                f"omp RPC state probe exited {probe.returncode}: {probe.stderr.strip()}"
            )
            raise ValueError(msg)
        # Startup diagnostics can be plain text.
        for response in json_events(probe.stdout.splitlines()):
            if response.get("id") != "state":
                continue
            if not response.get("success"):
                msg = f"omp RPC get_state failed: {response.get('error', 'no details')}"
                raise ValueError(msg)
            return response.get("data") or {}
        msg = "omp RPC did not answer get_state"
        raise ValueError(msg)

    def check_session_capture(self, box: Box, session: Path) -> None:
        """Ask the CLI where it would capture a session."""
        state = self.rpc_state(box, session)
        if not state.get("model"):
            msg = "omp RPC did not select a model with the copied profile; check config and auth"
            raise ValueError(msg)
        path = state.get("sessionFile")
        if not path or Path(path).resolve().parent != session.resolve():
            msg = f"omp selected session capture {path!r}, expected a file under {session}"
            raise ValueError(msg)

    def check_tools(self, box: Box, session: Path) -> None:
        """A trigger probe offers only read-only tools; refuse one that would offer another."""
        state = self.rpc_state(box, session, READ_ONLY_TOOLS)
        names = sorted(str(t.get("name")) for t in state.get("dumpTools") or [])
        if not names or any(name not in READ_ONLY_TOOLS for name in names):
            msg = f"a trigger probe would offer {names or 'no tools'}; only {', '.join(READ_ONLY_TOOLS)} may run"
            raise ValueError(msg)

    def omp(
        self, prompts: list[str], box: Box, session: Path, limits: OmpLimits
    ) -> subprocess.Popen:
        cmd = [
            *self.session_args(session, limits.tools),
            "-p",
            "--mode",
            "json",
            "--approval-mode",
            "yolo",
            "--max-time",
            limits.max_time,
            "--max-cost",
            format(limits.cap, "f"),
        ]
        # Print mode runs each message in order as its own turn of the one session.
        return box.popen(
            [*cmd, "--", *prompts],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def capture(
        self, prompts: list[str], box: Box, run_dir: Path, limits: OmpLimits
    ) -> int:
        proc = self.omp(prompts, box, run_dir / "session", limits)
        try:
            stdout, stderr = proc.communicate(
                timeout=duration_seconds(limits.max_time) + 300
            )
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
            stderr += "\n[trial.py: killed after its time cap plus 5 minutes]"
        (run_dir / "events.jsonl").write_text(stdout)
        (run_dir / "stderr.txt").write_text(stderr[-20000:])
        return proc.returncode

    def revoke(self, box: Box | None) -> Decimal:
        """End a session's broker bearer; return what the provider billed through it, which
        covers every request made with it, inside the session or not. After a broker
        failure its requests may never settle: the whole cap counts."""
        broker = self.isolation.broker if self.isolation is not None else None
        if box is None or box.token is None or broker is None:
            return Decimal(0)
        grant = broker.revoke(box.token)
        if grant.refused:
            say("credential broker refused: " + "; ".join(sorted(set(grant.refused))))
        if broker.failure:
            self.stop(f"the credential broker failed: {broker.failure}")
            return grant.cap
        return grant.spent

    def settle_run(
        self, box: Box | None, work: Path | None, cost: Decimal, ticket: int | None
    ) -> None:
        """Revoke the bearer and remove the trial copy before releasing its budget."""
        try:
            cost = max(cost, self.revoke(box))
            cleanup_run_work(work)
        finally:
            if ticket is not None:
                self.charge(cost, ticket)

    def budget_line(self) -> str:
        if self.ledger is None:
            return "dry run: no sessions start"
        return f"approved budget ${self.budget:.2f}, ${self.spent_before:.2f} spent before under it"

    def finish(self) -> None:
        """Print the spend; exit 1 when the invocation stopped early, so callers stop too."""
        print(
            (
                f"spent ${self.spent:.2f} now, ${self.ledger.total():.2f} of the approved "
                f"${self.budget:.2f}"
                if self.ledger is not None
                else "dry run"
            )
            + (
                f"; provider throttled {self.throttled} answers, workers at {self.limit} of {self.ceiling}"
                if self.throttled
                else ""
            )
            + (f"; stopped: {self.stopped}" if self.stopped else "")
        )
        if self.stopped:
            sys.exit(1)


class Isolation:
    """The sandbox, credential broker and frozen guidance every run of one invocation shares."""

    def __init__(
        self, args: argparse.Namespace, broker_log: Path | None, frozen: Path | None
    ) -> None:
        """`frozen` holds the guidance copies: an earlier invocation's are reused (recheck
        replays a run against what it saw); None freezes them into the scratch directory."""
        self.scratch = Path(tempfile.mkdtemp(prefix="omp-trial-sandbox-", dir="/tmp"))
        self.broker: sandbox.Broker | None = None
        self.protected: list[Path] = []  # host paths no writable bind may touch
        try:
            frozen = frozen or self.scratch / "guidance"
            self.guidance = (
                Guidance.load(frozen)
                if (frozen / "frozen.json").is_file()
                else freeze_guidance(frozen, effective_base()["customDirectories"])
            )
            self.jail = sandbox.Sandbox(self.scratch, args.sandbox_ro or ())
            sandbox.selftest(self.jail)
            if broker_log is not None:
                self.broker = sandbox.Broker(args.model or default_model(), broker_log)
            self.check_skills()
        except BaseException:
            self.close()
            raise

    def check_skills(self) -> None:
        """The sandbox, reading the frozen guidance, lists every skill the user's own
        sessions list: a hidden one would change what competes with the target."""
        cmd = ["omp", "skill", "list", "--json"]
        with tempfile.TemporaryDirectory(prefix="omp-trial-skills-", dir="/tmp") as d:
            work = Path(d) / "project"
            work.mkdir()
            host = subprocess.run(
                cmd, cwd=work, capture_output=True, text=True, timeout=30, check=True
            )
            profile = sandbox_profile(work, None, self.guidance)
            inside = self.jail.run(
                cmd,
                sandbox.View(
                    self.jail.env({"PI_CODING_AGENT_DIR": str(profile)}),
                    work,
                    writable=[Path(d)],
                    readonly=[self.guidance.root],
                    in_place=self.guidance.in_place(),
                ),
                timeout=30,
            )
        if inside.returncode != 0:
            msg = f"omp skill list in the sandbox exited {inside.returncode}: {inside.stderr.strip()[-2000:]}"
            raise sandbox.Unavailable(msg)
        host_names, inside_names = (
            {s["name"] for s in json.loads(out).get("skills", [])}
            for out in (host.stdout, inside.stdout)
        )
        if missing := sorted(host_names - inside_names):
            msg = (
                f"the sandbox hides skills your sessions list: {', '.join(missing)}; "
                "expose their directories with --sandbox-ro"
            )
            raise sandbox.Unavailable(msg)

    def close(self) -> None:
        if self.broker is not None:
            self.broker.close()
        shutil.rmtree(self.scratch, ignore_errors=True)


def default_model() -> str:
    """The default role's model, for a dry run without --model."""
    out = subprocess.run(
        ["omp", "config", "get", "modelRoles", "--json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return str((json.loads(out).get("value") or {}).get("default") or "")


def start_isolation(
    args: argparse.Namespace, broker_log: Path | None, frozen: Path | None
) -> Isolation | None:
    """The sandbox, unless --no-sandbox; refuse to run when it cannot start (fail closed)."""
    if args.no_sandbox:
        say(
            "sandbox off (--no-sandbox): sessions and checks run on the host, with your "
            "credentials, sockets and processes in reach"
        )
        return None
    try:
        return Isolation(args, broker_log, frozen)
    except (sandbox.Unavailable, OSError, subprocess.SubprocessError) as error:
        sys.exit(
            f"refusing to run without the sandbox: {error}\n"
            "--no-sandbox runs on the host instead, with your credentials in reach"
        )


@dataclass(frozen=True)
class Trial:
    """One trial copy: its eval or trigger query, and how its session may run."""

    work: Path
    case: dict
    eval_set: Path
    # A run's directory: its overlay, arm and session live there; None keeps them beside
    # the copy (recheck).
    run_dir: Path | None = None
    # The session's broker bearer limit; None gives no bearer (recheck runs no session).
    cap: Decimal | None = None
    read_only: bool = False  # a trigger probe: read-only tools only

    @property
    def home(self) -> Path:
        return self.run_dir if self.run_dir is not None else self.work.parent


def trial_box(
    isolation: Isolation | None, trial: Trial, readonly: Sequence[Path] = ()
) -> tuple[Box, Path]:
    """Where the trial runs and the agent directory its arm installs into (with fixture
    history, link_history adds it after the setup). In the sandbox the agent directory is a
    credential-free profile beside the copy, reading the frozen guidance, and a session gets
    its own broker bearer limited to `trial.cap`. The case's stand-ins come first on PATH,
    and a run's refused.log, where they log, is writable."""
    work, case, overlay = trial.work, trial.case, trial.home / "overlay.json"
    refused = None
    if trial.run_dir is not None and case.get("stand_ins"):
        refused = trial.run_dir / "refused.log"
        refused.touch()
    if isolation is None:
        env = stand_in_env(case_env(work, overlay, case, trial.eval_set), work, case)
        history = case.get("history")
        agent = (
            common.AGENT_DIR if history is None else Path(env["PI_CODING_AGENT_DIR"])
        )
        return Box(sandbox.View(env, work)), agent
    case_vars = expand_env(case["env"], trial.eval_set, work)
    cache = None
    if (cargo := case_vars.get("CARGO_TARGET_DIR")) and Path(cargo).is_absolute():
        cache = cache_bind(Path(cargo), isolation.protected)
        case_vars["CARGO_TARGET_DIR"] = str(cache)
    broker = isolation.broker
    token = port = models_yml = None
    if broker is not None and trial.cap is not None:
        token, port = broker.issue(trial.cap), broker.port
        models_yml = sandbox.broker_models_yml(broker.provider, port, token)
    profile = sandbox_profile(work, models_yml, isolation.guidance)
    env = stand_in_env(
        isolation.jail.env(
            {
                "PYTHONDONTWRITEBYTECODE": "1",
                **case_vars,
                "PI_CONFIG_FILES": str(overlay),
                "OMP_TRIAL": "1",
                "XDG_STATE_HOME": str(work.parent / "state"),
                "PI_CODING_AGENT_DIR": str(profile),
            }
        ),
        work,
        case,
    )
    writable = [work.parent]
    if trial.run_dir is not None:
        (trial.run_dir / "session").mkdir(parents=True, exist_ok=True)
        writable.append(trial.run_dir / "session")
    if refused is not None:
        writable.append(refused)
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
        writable.append(cache)
    arm = trial.home / "arm"
    view = sandbox.View(
        env,
        work,
        writable,
        [overlay, arm, arm / "skills", isolation.guidance.root, *readonly],
        list(case.get("host_ports") or []),
        isolation.guidance.in_place(),
    )
    return Box(view, isolation.jail, port, token), profile


class Plan:
    """What one invocation installs: the target, its frozen arm sources and project
    guidance, and what the without arm also hides."""

    def __init__(
        self,
        args: argparse.Namespace,
        arms: list[str],
        guidance: Guidance | None = None,
        *,
        project_guidance: bool = False,
    ) -> None:
        """`guidance`: the frozen copies sandboxed sessions read, custom skill directories
        included. `project_guidance`: whether a case installs the target repository's
        project guidance, frozen now into <out>/project-guidance."""
        context = getattr(args, "context_path", None)
        self.kind, self.name = (
            target_kind(args.target) if context is None else ("context", context.name)
        )
        commits = getattr(args, "arm_commits", {})  # pinned by the approved plan
        self.sources = {
            arm: arm_source(
                arm,
                args.target,
                args.out / "arms",
                context=context is not None,
                commit=commits.get(arm),
            )
            for arm in arms
        }
        self.context_contents = (
            self.context_arms(arms, context) if context is not None else {}
        )
        self.base = effective_base()
        if guidance is not None:
            self.base["customDirectories"] = [str(p) for p in guidance.custom]
        self.markers = target_markers(
            self.kind, self.name, args.target, context=context
        )
        self.project = context or project_path(self.kind, args.target)
        self.project_guidance: Path | None = None
        self.project_guidance_id: str | None = None
        if project_guidance:
            self.project_guidance = args.out / "project-guidance"
            shutil.rmtree(self.project_guidance, ignore_errors=True)
            freeze_project_guidance(self.project_guidance, args.target, context)
            self.project_guidance_id = project_guidance_id(self.project_guidance)
        owned: list[tuple[Path, tuple[str, str]]] = []
        if context is None:
            agent = common.AGENT_DIR
            owned.extend(
                (ref, owner(ref, agent))
                for ref in references(self.name, args.target, agent)
            )
            if self.project_guidance is not None:
                root = self.project_guidance
                agent = root / ".omp"
                owned.extend(
                    (ref, owner(ref, agent))
                    for ref in references(
                        self.name,
                        args.target,
                        agent,
                        [root / "AGENTS.md", root / "CLAUDE.md"],
                    )
                )
        self.references = [ref for ref, _ in owned]
        hide = args.hide_references
        self.hide_skills = tuple(
            sorted({n for _, (k, n) in owned if hide and k == "skill"})
        )
        self.hide_rules = tuple(
            sorted({n for _, (k, n) in owned if hide and k == "rule"})
        )
        for ref, (kind, _) in owned:
            hidden = hide and kind in ("skill", "rule")
            print(
                f"note: {ref} links to {self.name}; "
                + ("hidden in the without arm" if hidden else "installed in every arm")
            )

    def context_arms(self, arms: list[str], path: Path) -> dict[str, bytes | None]:
        contents: dict[str, bytes | None] = {}
        seen: dict[bytes | None, str] = {}
        for arm in arms:
            source = self.sources[arm]
            body = source.read_bytes() if source is not None else None
            if body in seen:
                sys.exit(f"{path}: arms {seen[body]} and {arm} are identical")
            seen[body] = arm
            contents[arm] = body
        return contents

    def preflight(self, runner: Runner, arm: str, trial: Trial) -> Box:
        """Run the setup, install the arm and verify its isolation before returning where
        the trial runs."""
        work, case, run_dir = trial.work, trial.case, trial.home
        history = case.get("history")
        overlay = run_dir / "overlay.json"
        box, agent = trial_box(
            runner.isolation,
            trial,
            [Path(p).expanduser() for p in self.base.get("customDirectories", [])],
        )
        try:
            setup_work(box, case, trial.eval_set, self.project_guidance)
            check_stand_ins(box, case, trial.eval_set)
            if history is not None:
                link_history(agent, work, history)
            hide = arm == "without"
            target = Arm(
                self.kind,
                self.name,
                self.sources[arm],
                hide_skills=self.hide_skills if hide else (),
                hide_rules=self.hide_rules if hide else (),
                project=self.project,
            )
            settings = install(
                target, work, run_dir / "arm", agent / "skills", self.base
            )
            settings = trial_overlay(
                settings,
                archive=history is not None,
                read_only=trial.read_only,
            )
            overlay.write_text(json.dumps(settings, indent=2))
            self.check_guidance(arm, box, run_dir)
            if trial.read_only:
                runner.check_tools(box, run_dir / "session")
            if history is not None:
                runner.check_session_capture(box, run_dir / "session")
        except BaseException:
            runner.revoke(box)
            raise
        return box

    def check_guidance(self, arm: str, box: Box, run_dir: Path) -> None:
        """Raise if the arm does not load exactly the guidance it should."""
        if self.kind == "context":
            dest = context_destination(box.view.cwd, self.project)
            contents = self.context_contents[arm]
            if (
                dest.is_symlink()
                or (contents is None and dest.exists())
                or (
                    contents is not None
                    and (not dest.is_file() or dest.read_bytes() != contents)
                )
            ):
                want = "absent" if contents is None else "the exact frozen arm contents"
                msg = f"{self.project}: expected {want} for {arm}"
                raise ValueError(msg)
            return
        if self.kind not in ("skill", "rule"):
            return
        cmd = ["omp", "skill" if self.kind == "skill" else "ttsr", "list", "--json"]
        res = box.run(cmd, timeout=30)
        work = box.view.cwd
        if res.returncode != 0:
            msg = f"omp {cmd[1]} list exited {res.returncode}: {res.stderr.strip()}"
            raise ValueError(msg)
        source = self.sources[arm]
        if self.kind == "skill":
            found = [
                s["filePath"]
                for s in json.loads(res.stdout).get("skills", [])
                if s["name"] == self.name or s["name"].endswith(f"/{self.name}")
            ]
            project = work / self.project / "SKILL.md" if self.project else None
            want = (
                []
                if source is None
                else [str(project)]
                if project is not None and project.is_file()
                else [str(run_dir / "arm/skills" / self.name / "SKILL.md")]
            )
            if found != want:
                msg = f"skill {self.name}: loads {found or 'nothing'}, expected {want or 'nothing'}"
                raise ValueError(msg)
            return
        found = [
            r["path"] for r in json.loads(res.stdout or "[]") if r["name"] == self.name
        ]
        mine = str(work / PROJECT_RULES / f"{self.name}.md")
        want = [mine] if source is not None and is_triggered_rule(source) else []
        if found != want:
            msg = f"rule {self.name}: registered {found or 'nothing'}, expected {want or 'nothing'}"
            raise ValueError(msg)


def stand_in_commands(case: dict, eval_set: Path) -> dict[str, str]:
    """Each command a case's stand-ins provide, with the installed directory name of the
    first entry that provides it: an earlier entry shadows a later one on PATH. A scenario
    directory provides its executable files."""
    owner: dict[str, str] = {}
    for entry in case.get("stand_ins") or ():
        if "/" in entry:
            tools = sorted(
                p.name
                for p in (eval_set / entry).iterdir()
                if p.is_file() and os.access(p, os.X_OK)
            )
        else:
            tools = STAND_INS[entry]
        if not tools:
            continue
        directory = stand_in_name(entry)
        for tool in tools:
            owner.setdefault(tool, directory)
    return owner


def check_stand_ins(box: Box, case: dict, eval_set: Path) -> None:
    """Raise unless each command the case's stand-ins provide finds the stand-in of the
    first entry providing it, first on PATH where the trial runs."""
    owner = stand_in_commands(case, eval_set)
    if not owner:
        return
    res = box.run(
        [
            "/bin/sh",
            "-c",
            'for n do command -v "$n" || echo "$n: not found"; done',
            "sh",
            *owner,
        ],
        timeout=30,
    )
    work = box.view.cwd
    want = [str(work / STAND_IN_ROOT / name / tool) for tool, name in owner.items()]
    found = res.stdout.splitlines()
    if wrong := [
        f"{f} instead of {w}" for w, f in zip(want, found, strict=False) if w != f
    ]:
        msg = "stand-ins are not first on PATH: " + "; ".join(wrong)
        raise ValueError(msg)
    if len(found) != len(want):
        msg = (
            f"stand-in check failed: exit {res.returncode}: {res.stderr.strip()[-500:]}"
        )
        raise ValueError(msg)


def run_checks(
    box: Box,
    case: dict,
    eval_set: Path,
    base: str,
    artifacts: Sequence[Path] = (),
) -> list[dict]:
    """Each check runs in the trial copy (the box's directory), in the session's sandbox
    without its broker.
    EVAL_SET_DIR and TRIAL_SCRIPTS reach checker scripts, and TRIAL_BASE names the commit with
    the arm installed, before the agent ran (HEAD moves when the agent commits); the agent
    sees none of them. `artifacts` are run files the checks read (the run directory).

    `passed` is null when the check could not decide: it exited 125 or timed out.
    """
    checks = []
    for check in case.get("checks", []):
        result = {"name": check["name"], "id": check_id(check, eval_set)}
        checker = script_box(
            box, eval_set, check["run"], env={"TRIAL_BASE": base}, readonly=artifacts
        )
        try:
            # evals.json check.run is an author-provided shell command, as with shell=True.
            res = checker.run(
                ["/bin/sh", "-c", check["run"]],
                timeout=check.get("timeout", CHECK_TIMEOUT),
            )
        except subprocess.TimeoutExpired:
            result |= {"passed": None, "exit_code": None, "output": "timed out"}
        else:
            result |= {
                "passed": None if res.returncode == UNDECIDED else res.returncode == 0,
                "exit_code": res.returncode,
                "output": (res.stdout + res.stderr)[-3000:],
            }
        checks.append(result)
    return checks


def tally(checks: list[dict]) -> str:
    """Passed of all checks, and how many could not decide."""
    passed = sum(c["passed"] is True for c in checks)
    undecided = sum(c["passed"] is None for c in checks)
    return f"{passed}/{len(checks)}" + (
        f" ({undecided} undecided)" if undecided else ""
    )


def start_trial(runner: Runner, plan: Plan, arm: str, trial: Trial) -> Box | str:
    """plan.preflight's box, or, after stopping the runner, why the trial cannot start."""
    try:
        return plan.preflight(runner, arm, trial)
    except SetupError as error:
        reason = str(error)
    except (
        ValueError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
        sandbox.Unavailable,
    ) as error:
        reason = f"isolation failed ({arm}): {error}"
    runner.stop(reason)
    return reason


def begin_session(
    runner: Runner, plan: Plan, arm: str, trial: Trial
) -> tuple[Box | None, tuple[str, dict[str, str]] | str]:
    """(the trial's box, what its session starts from: the arm commit and the gitignored
    files at it, which the replay compares against), or (the box, the run's status) when no
    session starts. A held-out batch's full run is claimed only once all of that succeeded."""
    started = start_trial(runner, plan, arm, trial)
    if isinstance(started, str):
        return None, f"error: {started}"
    if runner.args.dry_run:
        return started, "dry run"
    try:
        baseline = commit_all(trial.work, "arm"), ignored_files(trial.work)
    except (OSError, subprocess.SubprocessError) as error:
        runner.stop(f"arm commit failed ({trial.case['id']}): {error}")
        return started, f"error: {error}"
    if not runner.session_may_start():
        return started, f"skipped: {runner.stopped}"
    return started, baseline


def run_one(
    runner: Runner, plan: Plan, ev_root: Path, job: tuple[dict, str, int]
) -> dict:
    ev, arm, rep = job
    args = runner.args
    run_dir = runner.out / "runs" / ev["id"] / f"{arm_key(arm, '-')}-{rep}"
    meta = {"eval": ev["id"], "arm": arm, "rep": rep}
    if args.dry_run:
        cap = Decimal(0)
        ticket = None
    else:
        cap = args.max_cost
        ticket = runner.admit(cap)
        if ticket is None:
            return {**meta, "status": f"skipped: {runner.stopped}"}
    work = None
    box = None
    cost = Decimal(0)
    try:
        shutil.rmtree(run_dir, ignore_errors=True)
        run_dir.mkdir(parents=True)
        try:
            work = prepare_work(ev, ev_root)
        except (OSError, subprocess.SubprocessError) as error:
            runner.stop(f"fixture failed ({ev['id']}): {error}")
            return {**meta, "status": f"error: {error}"}
        box, ready = begin_session(
            runner, plan, arm, Trial(work, ev, ev_root, run_dir, cap=cap)
        )
        if isinstance(ready, str):
            return {**meta, "status": ready}
        base_commit, ignored_before = ready
        prompt = (
            ev["baseline_prompt"]
            if arm == "without" and plan.kind == "command"
            else ev["prompt"]
        )
        max_time = str(ev.get("max_time", RUN_MAX_TIME))
        start = time.time()
        prior = ev.get("prior_prompts", ())
        exit_code = runner.capture(
            [*prior, prompt], box, run_dir, OmpLimits(max_time, cap)
        )
        metrics = session_metrics(
            run_dir / "session",
            prompt,
            plan.markers,
            turn=len(prior),
            by_path=project_read(plan.project, plan.name)
            if plan.kind == "skill"
            else None,
        )
        # The broker's count covers every request made with the session's bearer.
        cost = max(metrics["cost"], runner.revoke(box))
        (run_dir / "final.md").write_text(metrics.pop("final"))
        try:
            save_replay(work, run_dir, base_commit, ev, ignored_before)
        except UnsafeCopyError as error:
            return {**meta, "status": f"error: refused: {error}"}
        checks = run_checks(box, ev, ev_root, base_commit, [run_dir])
        (run_dir / "checks.json").write_text(json.dumps(checks, indent=2))
        metrics = {
            **meta,
            "prompt": prompt,
            "exit_code": exit_code,
            "seconds": round(time.time() - start, 1),
            **metrics,
        }
        # report.py reads a number; the exact cost is in the plan's ledger
        metrics["cost"] = float(cost)
        (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
        say(
            f"{ev['id']} {arm} #{rep}: exit {exit_code}, ${cost:.2f}, {metrics['seconds']}s, checks {tally(checks)}"
            + (", touched the target's files" if metrics["touched_target"] else "")
        )
        return {
            **meta,
            "status": "done",
            "dir": str(run_dir.relative_to(runner.out)),
            "models": metrics["models"],
            "exit_code": exit_code,
            "undecided": sum(c["passed"] is None for c in checks),
        }
    finally:
        runner.settle_run(box, work, cost, ticket)


def checks_line(out: Path, results: list[dict]) -> str:
    """Every finished run's checks in one line, with what they cannot tell."""
    done = [r for r in results if r["status"] == "done"]
    checks = [
        c
        for r in done
        for c in json.loads((out / r["dir"] / "checks.json").read_text())
    ]
    return (
        f"checks: {tally(checks)} passed in {len(done)} runs; "
        "checks only: grade, then report, before calling a case passed"
    )
