"""Prepare isolated working copies, prove checks, and capture one trial."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from pathlib import Path
from typing import TYPE_CHECKING

import interaction
import observe
import sandbox

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    import profiles
    from gateway import Gateway

PORT = 18765  # Each session has its own network namespace.
READ_TOOLS = ("read", "grep", "find", "glob")
OBSERVE = Path(observe.__file__).resolve()
_CONTROL_TIMEOUT = 30
_UNDECIDED = 125
_COST_EXHAUSTED = 3
_THINKING_LEVELS = {
    "inherit",
    "auto",
    "off",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
}
_GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_TERMINAL_PROMPT": "0",
}


def duration_seconds(value: str) -> int:
    return int(value[:-1]) * {"s": 1, "m": 60, "h": 3600}[value[-1]]


def save_json(path: Path, data: dict) -> None:
    path.write_text(
        json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def _git(work: Path, *args: str) -> str:
    result = subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "user.name=Trial",
            "-c",
            "user.email=trial@example.invalid",
            *args,
        ],
        cwd=work,
        env={**_GIT_ENV, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return require_output(result, f"git {args[0]}").strip()


def _commit(work: Path, message: str):
    _git(work, "add", "--all")
    _git(work, "commit", "--allow-empty", "--quiet", "-m", message)


def _plain_tree(path: Path) -> None:
    if path.is_symlink():
        msg = f"symbolic links are not allowed in trial inputs or session files: {path}"
        raise ValueError(msg)
    if path.is_dir():
        for child in path.iterdir():
            _plain_tree(child)
    elif not path.is_file():
        msg = f"unsupported trial file: {path}"
        raise ValueError(msg)


def _suite_path(suite_dir: Path, value: str) -> Path:
    relative = Path(value)
    file = suite_dir / relative
    if (
        relative.is_absolute()
        or ".git" in relative.parts
        or ".." in relative.parts
        or file.resolve() != file.absolute()
    ):
        msg = f"not a safe suite artifact path: {value}"
        raise ValueError(msg)
    if not file.is_dir():
        msg = f"suite artifact is not a directory: {file}"
        raise ValueError(msg)
    return file


def _copy_tree(path: Path, dest: Path, *, copy_function=shutil.copy2):
    _plain_tree(path)
    shutil.copytree(
        path,
        dest,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(".git"),
        copy_function=copy_function,
    )


def prepare_copy(
    case: dict, suite_dir: Path, built: profiles.Snapshot, dest: Path
) -> str:
    dest.mkdir(parents=True)
    if fixture := case.get("fixture"):
        _copy_tree(_suite_path(suite_dir, fixture), dest)
    _git(dest, "init", "-q", "--template=")
    _commit(dest, "fixture")
    for source in built.project.rglob("*"):
        if source.is_file() and (dest / source.relative_to(built.project)).exists():
            msg = f"profile would overwrite fixture file: {source.relative_to(built.project)}"
            raise ValueError(msg)
    _copy_tree(built.project, dest)
    _commit(dest, "profile")
    return _git(dest, "rev-parse", "HEAD")


@dataclass(frozen=True)
class Copy:
    work: Path
    base: str


def invoke(
    command: list[str],
    view: sandbox.View,
    *,
    timeout: float = _CONTROL_TIMEOUT,
    stdin: str | None = None,
):
    return subprocess.run(
        sandbox.argv(command, view),
        input=stdin,
        stdin=subprocess.DEVNULL if stdin is None else None,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def require_output(result: subprocess.CompletedProcess, what: str) -> str:
    if result.returncode:
        msg = f"{what} exited {result.returncode}: {(result.stderr or result.stdout).strip()}"
        raise ValueError(msg)
    return result.stdout


def _setup(case: dict, copy: Copy):
    if command := case.get("setup"):
        result = invoke(
            ["/bin/sh", "-c", command],
            sandbox.View(copy.work, [copy.work]),
            timeout=duration_seconds(case.get("max_time", "20m")),
        )
        require_output(result, "setup")


def run_checks(
    case: dict, copy: Copy, suite_dir: Path, session_dir: Path
) -> list[dict]:
    view = sandbox.View(
        copy.work,
        [copy.work],
        [suite_dir, session_dir, OBSERVE],
        {
            **_GIT_ENV,
            "TRIAL_BASE": copy.base,
            "SUITE_DIR": str(suite_dir),
            "TRIAL_SESSION": str(session_dir),
            "TRIAL_OBSERVE": str(OBSERVE),
        },
    )
    checks = []
    for check in case.get("checks", ()):
        try:
            result = invoke(
                ["/bin/sh", "-c", check["run"]], view, timeout=check.get("timeout", 600)
            )
            passed = None if result.returncode == _UNDECIDED else result.returncode == 0
            output = (result.stdout + result.stderr)[-3000:]
        except subprocess.TimeoutExpired:
            passed, output = None, "timed out"
        checks.append({"name": check["name"], "passed": passed, "output": output})
    return checks


def _prove_state(
    case: dict, suite_dir: Path, built: profiles.Snapshot, evidence: dict
) -> list[dict]:
    with tempfile.TemporaryDirectory(prefix="omp-proof-") as temp:
        root = Path(temp)
        work = root / "work"
        copy = Copy(work, prepare_copy(case, suite_dir, built, work))
        _setup(case, copy)
        if overlay := evidence.get("overlay"):
            _plain_tree(work)
            # A preserved fixture mtime can hide a same-size edit from Git.
            _copy_tree(_suite_path(suite_dir, overlay), work, copy_function=shutil.copy)
        if path := evidence.get("session"):
            transcript = _suite_path(suite_dir, path)
            _plain_tree(transcript)
        else:
            transcript = root / "session"
            transcript.mkdir()
        return run_checks(case, copy, suite_dir, transcript)


def _negative_proof(prefix, checks, evidence, uncovered):
    failed = {c["name"] for c in checks if c["passed"] is False}
    uncovered -= failed
    problems = [
        f"{prefix}: expected rejection by {name}"
        for name in evidence.get("fails", [])
        if name not in failed
    ]
    if any(c["passed"] is None for c in checks):
        problems.append(f"{prefix}: unresolved negative proof")
    if not failed:
        problems.append(f"{prefix}: no check failed")
    return problems


def _positive_proof(prefix, checks):
    problems = []
    for check in checks:
        if check["passed"] is not True:
            detail = check["output"].strip() or (
                "failed" if check["passed"] is False else "unresolved"
            )
            problems.append(f"{prefix}: {check['name']}: {detail}")
    return problems


def _proof_states(case, *, legacy):
    unchanged = not legacy and case.get("unchanged", False)
    if case["kind"] == "target" or (
        not legacy and (unchanged or case["kind"] in {"ordinary", "adjacent"})
    ):
        yield "start state", {}, unchanged
    yield "reference", case["reference"], True
    if not legacy:
        for i, alt in enumerate(case.get("alternatives", ()), 1):
            yield f"alternative[{i}]", alt, True
    for i, wrong in enumerate(case["wrong"], 1):
        answer_only = (
            not legacy and bool(case.get("expectations")) and wrong.get("fails") == []
        )
        yield f"wrong[{i}]", wrong, answer_only


def prove(
    case: dict, suite_dir: Path, built: profiles.Snapshot, *, legacy: bool = False
) -> list[str]:
    if not case.get("checks"):
        return []
    problems = []
    uncovered = {check["name"] for check in case["checks"]}
    for label, evidence, must_pass in _proof_states(case, legacy=legacy):
        prefix = f"{case['id']} {label}"
        try:
            checks = _prove_state(case, suite_dir, built, evidence)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            problems.append(f"{prefix}: {error}")
            continue
        if must_pass:
            problems.extend(_positive_proof(prefix, checks))
        elif label == "start state":
            if not any(check["passed"] is False for check in checks):
                problems.append(f"{prefix}: no check failed")
        else:
            problems.extend(_negative_proof(prefix, checks, evidence, uncovered))
    if uncovered:
        message = f"{case['id']}: no negative proof for {sorted(uncovered)}"
        if legacy or problems:
            print(message)
        else:
            problems.append(message)
    return problems


@dataclass(frozen=True)
class Profile:
    work: Path
    agent: Path
    sessions: Path
    overlay: Path
    read_only: bool
    tools: tuple[str, ...] | None = None

    def view(self, endpoint: Path | None = None) -> sandbox.View:
        return sandbox.View(
            self.work,
            [self.work, self.agent, self.sessions],
            [self.overlay],
            {
                "PI_CODING_AGENT_DIR": str(self.agent),
                "PI_CONFIG_FILES": str(self.overlay),
                "OMP_PROFILE": "",
            },
            sandbox.Relay(endpoint, PORT) if endpoint else None,
        )

    def command(self, model: str) -> list[str]:
        command = [
            "omp",
            "--no-title",
            "--session-dir",
            str(self.sessions),
            "--model",
            model,
        ]
        if self.read_only:
            command.extend(("--tools", ",".join(READ_TOOLS)))
        elif self.tools is not None:
            command.append("--no-tools")
            if self.tools:
                command.extend(("--tools", ",".join(self.tools)))
        return command


def isolation_settings(*, read_only: bool):
    settings = {
        "memory": {"backend": "off"},
        "retry": {"modelFallback": False, "usageAwareFallback": False},
        "computer": {"enabled": False},
        "lsp": {"enabled": False},
        "advisor": {"enabled": False},
        "archive": {"enabled": False},
        "tier": dict.fromkeys(
            ("openai", "anthropic", "devin", "google", "subagent", "advisor"), "none"
        ),
        "task": {"agentServiceTierOverrides": {}, "agentCacheRetentionOverrides": {}},
        "providers": {"cacheRetention": "short"},
    }
    if read_only:
        settings["dev"] = {"autoqa": False}
        settings["compaction"] = {"experimentalContextManagement": False}
        settings["find"] = {"enabled": "on"}
    return settings


def profile(root: Path, built: profiles.Snapshot, *, read_only: bool) -> Profile:
    work, agent, sessions, overlay = (
        root / part for part in ("work", "agent", "session", "settings.json")
    )
    work.mkdir(parents=True, exist_ok=True)
    shutil.copytree(built.agent_dir, agent)
    sessions.mkdir()
    save_json(overlay, isolation_settings(read_only=read_only))
    return Profile(work, agent, sessions, overlay, read_only, built.tools)


def model_id(selector: str) -> str:
    model, _, level = selector.rpartition(":")
    return model if level in _THINKING_LEVELS else selector


def configured_roles(profile: Profile) -> dict[str, str]:
    output = require_output(
        invoke(["omp", "config", "get", "modelRoles", "--json"], profile.view()),
        "omp config get modelRoles",
    )
    roles = json.loads(output).get("value") or {}
    return {
        role: model_id(model)
        for role, model in roles.items()
        if isinstance(model, str) and model
    }


def _models(profile: Profile, gateway: Gateway, models: Collection[str], token: str):
    providers = sorted({model.split("/", 1)[0] for model in models})
    (profile.agent / "models.yml").write_text(
        gateway.models_yml(providers, PORT, token), encoding="utf-8"
    )


def skill_listing(profile: Profile, skill_file: Path) -> dict:
    output = require_output(
        invoke(["omp", "skill", "list", "--json"], profile.view()), "omp skill list"
    )
    for skill in json.loads(output)["skills"]:
        if Path(skill["filePath"]) == skill_file:
            return skill
    msg = f"omp skill list did not see {skill_file} in the isolated profile"
    raise ValueError(msg)


def _rpc_output(profile: Profile, model: str, endpoint: Path) -> dict:
    result = invoke(
        [*profile.command(model), "--mode", "rpc", "--no-ui"],
        profile.view(endpoint),
        stdin='{"id":"state","type":"get_state"}\n',
    )
    for line in require_output(result, "omp RPC get_state").splitlines():
        try:
            frame = json.loads(line)
        except json.JSONDecodeError:
            continue  # Some builds print startup diagnostics before RPC frames.
        if isinstance(frame, dict) and frame.get("id") == "state":
            if frame.get("success"):
                return frame["data"]
            msg = f"omp RPC get_state failed: {frame.get('error')}"
            raise ValueError(msg)
    msg = "omp RPC did not answer get_state"
    raise ValueError(msg)


def probe_state(
    profile: Profile, model: str, gateway: Gateway, models: Collection[str]
):
    token = gateway.issue(Decimal(0), models)
    try:
        _models(profile, gateway, models, token)
        state = _rpc_output(profile, model, gateway.socket)
    finally:
        gateway.revoke(token)
    selected = state.get("model") or {}
    actual = f"{selected.get('provider')}/{selected.get('id')}"
    if actual != model:
        msg = f"omp selected {actual}, expected {model}"
        raise ValueError(msg)
    path = state.get("sessionFile")
    if not path or not Path(path).resolve().is_relative_to(profile.sessions.resolve()):
        msg = f"omp selected session file {path!r}, expected a file under {profile.sessions}"
        raise ValueError(msg)
    expected = READ_TOOLS if profile.read_only else profile.tools
    roster = state.get("dumpTools")
    if expected is not None:
        names = [item["name"] for item in roster] if isinstance(roster, list) else None
        if names is None or set(names) != set(expected):
            msg = f"runtime tools differ from requested roster: expected {list(expected)}, observed {names}"
            raise ValueError(msg)
    return roster or []


@dataclass(frozen=True)
class Job:
    case: dict
    arm: str
    rep: int
    path: Path
    read_only: bool = False

    def result(self, status: str, **fields) -> dict:
        return {
            "case": self.case["id"],
            "arm": self.arm,
            "rep": self.rep,
            "status": status,
            "exit": None,
            "cost": "0",
            "seconds": 0,
            "checks": [],
            "metrics": {},
            **fields,
        }

    def write(self, result: dict):
        self.path.mkdir(parents=True, exist_ok=True)
        save_json(self.path / "result.json", result)
        return result


@dataclass(frozen=True)
class Trial:
    job: Job
    suite_dir: Path
    built: profiles.Snapshot
    model: str
    models: Collection[str]
    cap: Decimal


def _capture(
    trial: Trial, profile: Profile, gateway: Gateway, script: interaction.Script | None
) -> tuple[str, int | None]:
    case = trial.job.case
    max_time = "3m" if profile.read_only else case.get("max_time", "20m")
    seconds = duration_seconds(max_time)
    deadline = time.monotonic() + seconds
    # Resumes use the same session and the same hard-capped gateway grant.
    command = [
        *profile.command(trial.model),
        "-p",
        "--mode",
        "json",
        "--approval-mode",
        "yolo",
        "--max-cost",
        format(trial.cap, "f"),
    ]
    prompts = ["--", *case.get("prior_prompts", ()), case["prompt"]]
    with (
        (trial.job.path / "events.jsonl").open("wb") as events,
        (trial.job.path / "stderr.txt").open("wb") as errors,
    ):
        while True:
            cmd = [*command, "--max-time", max_time, *prompts]
            try:
                result = subprocess.run(
                    sandbox.argv(cmd, profile.view(gateway.socket)),
                    stdin=subprocess.DEVNULL,
                    stdout=events,
                    stderr=errors,
                    timeout=deadline - time.monotonic() if script else seconds + 300,
                    check=False,
                )
                code = result.returncode
            except subprocess.TimeoutExpired:
                errors.write(b"\nTrial timed out.\n")
                code = None
            rule = None
            if script is not None:
                _plain_tree(profile.sessions)
                rule = script.match(profile.sessions, completed=code == 0)
            if code is None:
                return "timeout", None
            if code:
                # OMP print mode reserves exit 3 for --max-cost. Generic
                # failures and watchdog timeouts are not proof of exhaustion.
                return ("exhausted" if code == _COST_EXHAUSTED else "failed"), code
            if rule is None:
                return "done", 0
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                errors.write(b"\nNo time left for a follow-up turn.\n")
                return "exhausted", 0
            max_time = f"{max(1, int(remaining))}s"
            prompts = ["--resume", str(script.journal), "--", script.reply(rule)]


def _diff(copy: Copy, dest: Path):
    # Use a private index initialized to TRIAL_BASE, leaving the agent's
    # index intact. Adding all files also captures non-ignored untracked work.
    command = (
        'index=$(mktemp -d) && export GIT_INDEX_FILE="$index/index" && '
        'git read-tree "$TRIAL_BASE" && git add -A && '
        'git diff --cached --binary --no-ext-diff --no-textconv "$TRIAL_BASE" --'
    )
    view = sandbox.View(
        copy.work, [copy.work], env={**_GIT_ENV, "TRIAL_BASE": copy.base}
    )
    result = subprocess.run(
        sandbox.argv(["/bin/sh", "-c", command], view),
        capture_output=True,
        timeout=30,
        check=False,
    )
    if result.returncode:
        msg = f"cannot capture trial diff: {result.stderr.decode(errors='replace')}"
        raise ValueError(msg)
    dest.write_bytes(result.stdout)


def _evidence(trial: Trial, profile: Profile, copy: Copy) -> dict:
    _plain_tree(profile.sessions)
    options = trial.job.case.get("decision", {})
    decision = observe.Decision(
        tuple(options.get("tools", observe.Decision().tools)), options.get("match")
    )
    metrics = observe.observe(
        profile.sessions,
        trial.built.skill_file(profile.agent),
        decision,
        installed=trial.built.installed,
    )
    root = trial.job.path
    (root / "final.md").write_text(metrics["final"], encoding="utf-8")
    _diff(copy, root / "diff.patch")
    return {
        "metrics": metrics,
        "checks": run_checks(trial.job.case, copy, trial.suite_dir, profile.sessions),
    }


def run_trial(
    trial: Trial, gateway: Gateway, settle: Callable[[Decimal], None]
) -> dict:
    started = time.monotonic()
    job = trial.job
    cost = Decimal(0)
    status, code, evidence = "setup-failed", None, {}
    granted = False
    try:
        work = job.path / "work"
        copy = Copy(work, prepare_copy(job.case, trial.suite_dir, trial.built, work))
        _setup(job.case, copy)
        current = profile(job.path, trial.built, read_only=job.read_only)
        token = gateway.issue(trial.cap, trial.models)
        granted = True
        try:
            status = "failed"
            _models(current, gateway, trial.models, token)
            script = None
            if "interaction" in job.case:
                script = interaction.Script(job.case["interaction"])
                evidence["interaction"] = script.evidence
            status, code = _capture(trial, current, gateway, script)
        finally:
            cost = gateway.revoke(token)
            settle(cost)
            (current.agent / "models.yml").unlink(missing_ok=True)
        try:
            evidence.update(_evidence(trial, current, copy))
        except (AttributeError, DecimalException, KeyError, TypeError) as exc:
            # Nested usage, tool and worker data also comes from writable journals.
            msg = f"malformed trial evidence: {exc}"
            raise ValueError(msg) from exc
        if status in ("done", "exhausted") and not evidence["metrics"]["models"]:
            status = "failed"
            with (job.path / "stderr.txt").open("a", encoding="utf-8") as errors:
                errors.write("\nTrial exited without a recorded assistant model.\n")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        status = "failed" if status in ("done", "exhausted") else status
        with (job.path / "stderr.txt").open("a", encoding="utf-8") as errors:
            errors.write(f"\n{error}\n")
    finally:
        if not granted:
            settle(cost)
    return job.write(
        job.result(
            status,
            exit=code,
            cost=str(cost),
            seconds=round(time.monotonic() - started, 3),
            **evidence,
        )
    )
