"""Shared paths, limits, and helpers for trial scripts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

AGENT_DIR = (
    Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".omp/agent")
    .expanduser()
    .resolve()
)


CACHE_DIRS = {"__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".git"}


MIN_RUN_BUDGET = Decimal(
    "0.05"
)  # USD; below this a run cannot get past its first request


SCRIPTS = Path(__file__).resolve().parent


# The stand-in sets an eval names in "stand_ins": each command name in a set runs the set's
# script in stand_ins/, which refuses it, names why on stderr and logs the call. A
# "stand_ins" entry holding a `/` is instead a scenario directory beside the eval file,
# whose files are its commands. A trial copy holds each entry in
# STAND_IN_ROOT/<stand_in_name(entry)>/, first on PATH in list order.
STAND_INS = {
    "refuse": (
        "docker", "podman", "docker-compose", "podman-compose", "pkill", "killall",
        "gh", "aws", "ssh",
    ),
    "no-build": (
        "bun", "bunx", "npm", "npx", "pnpm", "yarn", "cargo", "rustc", "rustup", "bacon",
    ),
}  # fmt: skip
STAND_IN_SOURCES = SCRIPTS / "stand_ins"
STAND_IN_ROOT = Path(".omp-trial")


def stand_in_name(entry: str) -> str:
    """The directory a "stand_ins" entry installs as under STAND_IN_ROOT."""
    return Path(entry).name


UNDECIDED = 125  # a check's "cannot decide" exit, as in `git bisect run`


DURATION = re.compile(r"([0-9]+)([smh]?)")
DURATION_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600}
MAX_SECONDS = 86400  # longest session or check: a day


SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


ENV_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def say(line: str) -> None:
    """One write per line: worker threads print concurrently, and print() writes the newline separately."""
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def git(cwd: Path, *args: str) -> str:
    """git on one of the user's own repositories (never a trial copy: copy_git)."""
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def eval_env_hash(case: dict) -> str:
    return hashlib.sha256(json.dumps(case["env"], sort_keys=True).encode()).hexdigest()


def duration_seconds(value: object) -> int:
    """Seconds in a positive duration of at most a day: a number of seconds, or a string
    such as 600, 15m or 1h (the forms omp's --max-time also takes)."""
    if isinstance(value, int) and not isinstance(value, bool):
        seconds = value
    else:
        match = DURATION.fullmatch(value.strip()) if isinstance(value, str) else None
        seconds = int(match[1]) * DURATION_UNITS[match[2]] if match else 0
    if not 0 < seconds <= MAX_SECONDS:
        msg = f"bad duration {value!r}: use seconds or a string such as 600, 15m or 1h, at most 24h"
        raise ValueError(msg)
    return seconds


def is_duration(value: object) -> bool:
    try:
        duration_seconds(value)
    except ValueError:
        return False
    return True


def positive_int(text: str) -> int:
    value = int(text)
    if value <= 0:
        msg = f"{value} is not a positive whole number"
        raise argparse.ArgumentTypeError(msg)
    return value


def require_default_profile(env: dict[str, str], *selectors: str) -> None:
    for selector in selectors:
        if selector in ("PI_CODING_AGENT_DIR", "PI_CONFIG_DIR") and selector in env:
            msg = f"trial isolation controls {selector}; unset {selector}"
            raise ValueError(msg)
        if env.get(selector, "").strip() not in ("", "default"):
            msg = f"trial isolation needs the default omp profile; unset {selector}"
            raise ValueError(msg)


def env_names(eval_set: Path, work: Path | None) -> dict[str, str]:
    """What `${NAME}` in an eval's env may name: the parent environment, EVAL_SET_DIR and
    TRIAL_COPY (the trial copy's path, a placeholder before there is one)."""
    return {
        **os.environ,
        "EVAL_SET_DIR": str(eval_set.resolve()),
        "TRIAL_COPY": str(work) if work is not None else "/trial-copy",
    }


def expand_env(
    env: dict[str, str], eval_set: Path, work: Path | None
) -> dict[str, str]:
    """Expand `${NAME}` in env values against the host environment (a bare `$` stays as it is);
    an undefined name raises ValueError."""
    names = env_names(eval_set, work)

    def value(match: re.Match[str]) -> str:
        if match[1] not in names:
            msg = f"env: ${{{match[1]}}} is not defined"
            raise ValueError(msg)
        return names[match[1]]

    return {key: ENV_REFERENCE.sub(value, text) for key, text in env.items()}


def nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def money(text: str, *, minimum: Decimal, what: str) -> Decimal:
    """An amount of USD parsed exactly (never through a float), at least `minimum`."""
    try:
        value = Decimal(text.strip())
    except InvalidOperation:
        value = Decimal("NaN")
    if not value.is_finite() or value < minimum:
        msg = f"{what} is a finite amount of at least ${minimum:.2f}"
        raise argparse.ArgumentTypeError(msg)
    return value


def usd(text: str) -> Decimal:
    return money(text, minimum=Decimal(0), what="a budget")


def dollars(amount: object) -> Decimal:
    """An exact amount of USD; a float by its shortest repr, so 0.15 - 0.10 is 0.05."""
    return Decimal(str(amount))


def cost_cap(text: str) -> Decimal:
    """--max-cost: at least what a run needs to get past its first request."""
    return money(text, minimum=MIN_RUN_BUDGET, what="a cost cap")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


EVAL_SET_PATH = re.compile(
    r"\$(?:\{EVAL_SET_DIR\}|EVAL_SET_DIR(?!\w))/([^\s\"'`;|&<>()$]+)"
)


def beside_eval_set(command: str, eval_set: Path) -> list[Path]:
    """Each file a setup or check command names outside the eval set ($EVAL_SET_DIR/../x;
    a link inside the eval set is part of it): shown read-only to it alone, and part of its
    identity. ValueError for a path that is no file in the eval set's parent directory once
    resolved: a directory or a path farther out could show the sandbox anything of the host."""
    root = eval_set.resolve()
    outside = {
        lexical.resolve()
        for rel in EVAL_SET_PATH.findall(command)
        if not (lexical := Path(os.path.normpath(root / rel))).is_relative_to(root)
    }
    if far := sorted(
        str(p) for p in outside if not (p.is_file() and p.is_relative_to(root.parent))
    ):
        msg = f"{', '.join(far)}: a path outside the eval set must name a file in its parent directory"
        raise ValueError(msg)
    return sorted(outside)
