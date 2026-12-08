"""Load and validate eval sets, identify their inputs and enforce their approvals."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

import common
import guidance
from common import (
    CACHE_DIRS,
    MAX_SECONDS,
    SAFE_ID,
    STAND_IN_SOURCES,
    STAND_INS,
    eval_env_hash,
    expand_env,
    git,
    is_duration,
    nonempty,
    require_default_profile,
)

if TYPE_CHECKING:
    from collections.abc import Sequence


# Per eval file, cases of each category: dev minimum, dev target, held-out batch minimum
CATEGORIES = {
    "control": (2, 4, 1),
    "routine": (3, 5, 1),
    "challenge": (3, 5, 2),
    "boundary": (2, 4, 2),
}
BOUNDARY_PAIRS = (1, 2, 1)  # families with a stop and a proceed case, as above
TRIGGERS_PER_SIDE = (5, 4)  # should-load and near-miss queries each: dev, batch
SIDES = ("stop", "proceed")


BATCH_DIR = re.compile(r"heldout-[A-Za-z0-9][A-Za-z0-9._-]*")
CLAIM = "invocation.json"  # in --out: the invocation that writes there


SOURCE_KEYS = ("fixture", "repo", "rev", "setup", "history")
# What the eval set's top level gives every case and query that does not set it.
SHARED_KEYS = (*SOURCE_KEYS, "host_ports", "project_guidance", "stand_ins")


MAX_PORT = 65535


# A session's time cap unless its eval sets max_time.
RUN_MAX_TIME = "20m"


CHECK_TIMEOUT = 600  # seconds, for a check without its own timeout


def check_timeout(value: object) -> bool:
    """A check timeout: positive seconds, at most a day (also keeps huge integers out of float conversion)."""
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and 0 < value <= MAX_SECONDS
    )


def eval_env(item: dict) -> dict[str, str]:
    env = item.get("env", {})
    if not isinstance(env, dict) or not all(
        isinstance(value, str) for value in env.values()
    ):
        sys.exit("eval env must be an object with string values")
    try:
        require_default_profile(
            env, "OMP_PROFILE", "PI_PROFILE", "PI_CODING_AGENT_DIR", "PI_CONFIG_DIR"
        )
    except ValueError as error:
        sys.exit(error)
    return env


def load_evals(path: Path) -> dict:
    data = json.loads(path.read_text())
    validate_evals(data)
    if problem := batch_place(path, data):
        sys.exit(problem)
    env = eval_env(data)
    items = [*data.get("evals", []), *data.get("triggers", [])]
    for item in items:
        for key in SHARED_KEYS:
            item.setdefault(key, data.get(key))
        item["env"] = {**env, **eval_env(item)}
    problems = {p for item in items if (p := repo_problem(item))}
    for item in items:
        label = item.get("id") or repr(item.get("query"))
        commands = [
            item.get("setup") or "",
            *(c["run"] for c in item.get("checks", [])),
        ]
        try:
            expand_env(item["env"], path.parent, None)
            for command in commands:
                common.beside_eval_set(command, path.parent)
        except ValueError as error:
            problems.add(f"{label}: {error}")
        problems.update(f"{label}: {p}" for p in scenario_problems(item, path.parent))
    if problems:
        sys.exit("\n".join(sorted(problems)))
    for item in items:  # later runs copy the same commit even if HEAD moves
        if item.get("repo") is not None:
            item["rev"] = repo_commit(
                str(Path(item["repo"]).expanduser()), item.get("rev") or "HEAD"
            )
    return data


def live_inputs(
    evals: Path, data: dict, sandbox_ro: Sequence[Path] | None
) -> list[Path]:
    """What later runs read from the host: the eval file's directory (setup and check
    scripts), fixture and scenario stand-in directories outside it, the trial scripts and
    --sandbox-ro paths."""
    root = evals.parent.resolve()
    items = [*data.get("evals", []), *data.get("triggers", [])]
    fixtures = {
        (root / item["fixture"]).resolve() for item in items if item.get("fixture")
    } | {
        (root / entry).resolve()
        for item in items
        for entry in item.get("stand_ins") or ()
        if "/" in entry
    }
    return [
        root,
        *sorted(f for f in fixtures if not f.is_relative_to(root)),
        common.SCRIPTS,
        *(Path(p).expanduser().resolve() for p in sandbox_ro or ()),
    ]


def writable_binds(evals: Path, data: dict) -> list[Path]:
    """Host paths a sandboxed case may write besides its copy: an absolute CARGO_TARGET_DIR."""
    binds = []
    for item in [*data.get("evals", []), *data.get("triggers", [])]:
        target = expand_env(item["env"], evals.parent, None).get("CARGO_TARGET_DIR")
        if target and Path(target).is_absolute():
            binds.append(Path(target))
    return binds


def batch_artifacts(inputs: Sequence[Path]) -> list[Path]:
    """Held-out batch directories beside an eval file, which runs never read, including
    ones drafted while a dev run goes."""
    return [
        p
        for root in inputs
        if root.is_dir()
        for p in root.iterdir()
        if p.is_dir() and BATCH_DIR.fullmatch(p.name)
    ]


def repo_problem(item: dict) -> str | None:
    """A `repo` fixture must be a commit in a repository on this machine, before any run starts."""
    if item.get("repo") is None:
        return None
    rev = item.get("rev") or "HEAD"
    try:
        repo_commit(str(Path(item["repo"]).expanduser()), rev)
    except OSError, subprocess.CalledProcessError:
        return f"repo {item['repo']}: {rev} is not a commit in a git repository on this machine"
    return None


def eval_errors(e: dict) -> list[str]:
    name = e.get("id")
    if not isinstance(name, str) or not SAFE_ID.fullmatch(name):
        return [f"{name!r}: id must be letters, digits, '.', '_' or '-'"]
    errors = [
        f"{name}: {key} must be a nonempty string"
        for key in ("prompt", "baseline_prompt", "category", "family", "origin")
        if (key == "prompt" or key in e) and not nonempty(e.get(key))
    ]
    if e.get("category") not in (None, *CATEGORIES):
        errors.append(f"{name}: category must be one of {', '.join(CATEGORIES)}")
    if e.get("category") == "boundary":
        if e.get("side") not in SIDES:
            errors.append(f"{name}: a boundary case needs side stop or proceed")
    elif "side" in e:
        errors.append(f"{name}: side is stop or proceed, on boundary cases only")
    errors += limit_errors(name, e)
    errors += source_errors(name, e)
    expectations, checks = e.get("expectations", []), e.get("checks", [])
    if not expectations and not checks:
        errors.append(
            f"{name}: an eval without a check or expectation cannot pass or fail"
        )
    if not isinstance(expectations, list) or not all(map(nonempty, expectations)):
        errors.append(f"{name}: expectations must be a list of nonempty strings")
    prior = e.get("prior_prompts", [])
    if not isinstance(prior, list) or not all(map(nonempty, prior)):
        errors.append(f"{name}: prior_prompts must be a list of nonempty strings")
    return errors + check_errors(name, checks)


def limit_errors(name: str, e: dict) -> list[str]:
    """A case's own session cap: max_time."""
    if "max_time" in e and not is_duration(e["max_time"]):
        return [
            f"{name}: max_time must be seconds or a duration such as 15m or 1h, at most 24h"
        ]
    return []


def check_errors(name: str, checks: object) -> list[str]:
    if not isinstance(checks, list) or not all(
        isinstance(c, dict) and nonempty(c.get("name")) and nonempty(c.get("run"))
        for c in checks
    ):
        return [f"{name}: each check needs a nonempty name and run"]
    errors = []
    if len({c["name"] for c in checks}) != len(checks):
        errors.append(f"{name}: check names must be unique")
    if any("timeout" in c and not check_timeout(c["timeout"]) for c in checks):
        errors.append(
            f"{name}: a check timeout is a positive number of seconds, at most {MAX_SECONDS}"
        )
    return errors


def source_errors(label: str, item: dict) -> list[str]:
    """What prepare_work and the overlay read from an eval, a trigger query or the eval set's defaults."""
    errors = [
        f"{label}: {key} must be a nonempty string"
        for key in SOURCE_KEYS
        if item.get(key) is not None and not nonempty(item[key])
    ]
    ports = item.get("host_ports")
    if ports is not None and not (
        isinstance(ports, list)
        and all(
            isinstance(p, int) and not isinstance(p, bool) and 0 < p <= MAX_PORT
            for p in ports
        )
    ):
        errors.append(f"{label}: host_ports must be a list of TCP port numbers")
    if "project_guidance" in item and not isinstance(item["project_guidance"], bool):
        errors.append(f"{label}: project_guidance must be true or false")
    return errors + stand_in_errors(label, item.get("stand_ins"))


def stand_in_errors(label: str, entries: object) -> list[str]:
    """Each entry is a named set (common.STAND_INS) or, when it holds a `/`, a scenario
    directory relative to the eval file's directory; each installs as one name."""
    if entries is None:
        return []
    if not isinstance(entries, list) or not all(nonempty(s) for s in entries):
        return [
            f"{label}: stand_ins must be a list of stand-in set names or scenario directories"
        ]
    errors = []
    for entry in entries:
        if "/" not in entry and entry not in STAND_INS:
            errors.append(
                f"{label}: unknown stand-in set {entry!r}; known: {', '.join(STAND_INS)}, "
                "or a scenario directory such as fixtures/standins/<name>"
            )
        elif "/" in entry and (Path(entry).is_absolute() or ".." in Path(entry).parts):
            errors.append(
                f"{label}: stand-in directory {entry!r} must lie inside the eval set"
            )
    names = [common.stand_in_name(s) for s in entries]
    if len(set(entries)) != len(entries):
        errors.append(f"{label}: stand_ins lists an entry twice")
    elif len(set(names)) != len(names):
        errors.append(
            f"{label}: two stand_ins entries install as the same .omp-trial/<name>"
        )
    return errors


def scenario_problems(item: dict, eval_set: Path) -> list[str]:
    """Scenario stand-in directories missing from the eval set: each must resolve inside
    it, or inside what its first component links to when that is a direct link of the
    eval set (a held-out batch's `fixtures -> ../fixtures`), as `fixture` keys may."""
    problems = []
    for entry in item.get("stand_ins") or ():
        if "/" not in entry:
            continue
        source, first = eval_set / entry, eval_set / Path(entry).parts[0]
        root = first.resolve() if first.is_symlink() else eval_set.resolve()
        if not (source.is_dir() and source.resolve().is_relative_to(root)):
            problems.append(
                f"stand-in directory {entry} is not a directory in {eval_set}"
            )
    return problems


def uses_project_guidance(data: dict) -> bool:
    """Whether a case or query of the loaded eval file installs project guidance."""
    return any(
        item.get("project_guidance") is True
        for item in [*data.get("evals", []), *data.get("triggers", [])]
    )


def project_guidance_id(frozen: Path) -> str:
    """The project guidance a frozen copy installs (guidance.freeze_project_guidance)."""
    return tree_id(frozen, frozenset(CACHE_DIRS), frozenset())


def live_project_guidance_id(target: Path, context: Path | None) -> str:
    """The project guidance the target's repository would install now: what an approval
    pins, the target left out, so editing the target never voids a plan."""
    with tempfile.TemporaryDirectory(prefix="omp-trial-guidance-") as scratch:
        frozen = Path(scratch) / "project-guidance"
        guidance.freeze_project_guidance(frozen, target, context)
        return project_guidance_id(frozen)


def stand_ins_id(item: dict, eval_set: Path) -> list[str]:
    """The stand-ins a case or query installs, by content: a named set's script, a
    scenario directory's whole tree."""
    ids = []
    for entry in item.get("stand_ins") or ():
        if "/" in entry:
            digest = tree_id(eval_set / entry, frozenset(CACHE_DIRS), frozenset())
        else:
            data = (STAND_IN_SOURCES / entry).read_bytes()
            digest = hashlib.sha256(data).hexdigest()[:12]
        ids.append(f"{entry}={digest}")
    return ids


def query_key(query: str) -> str:
    """Queries that differ only in whitespace or case are one query."""
    return " ".join(query.split()).casefold()


def trigger_errors(triggers: list[dict]) -> list[str]:
    errors = [
        f"{q.get('query')!r}: should_trigger must be true or false"
        for q in triggers
        if not nonempty(q.get("query")) or not isinstance(q.get("should_trigger"), bool)
    ]
    seen = Counter(query_key(q["query"]) for q in triggers if nonempty(q.get("query")))
    if duplicates := sorted(k for k, n in seen.items() if n > 1):
        errors.append(
            "duplicate trigger queries (ignoring whitespace and case): "
            + "; ".join(map(repr, duplicates))
        )
    return errors


RULE_CASE_SOURCES = ("tool", "text", "thinking")


def rule_case_errors(cases: list[dict]) -> list[str]:
    """The fields `rules` reads from each rule case, in the types it reads them."""
    errors = []
    for i, case in enumerate(cases, 1):
        label = f"rule case {i}"
        if not isinstance(case.get("snippet"), str) or not case["snippet"]:
            errors.append(f"{label}: snippet must be a nonempty string")
        if "fires" in case and not isinstance(case["fires"], bool):
            errors.append(f"{label}: fires must be true or false")
        if case.get("source", "tool") not in RULE_CASE_SOURCES:
            errors.append(
                f"{label}: source must be one of {', '.join(RULE_CASE_SOURCES)}"
            )
        errors += [
            f"{label}: {key} must be a nonempty string"
            for key in ("tool", "path", "agent", "delivery")
            if key in case and not nonempty(case[key])
        ]
        delivered = case.get("delivered", [])
        if not isinstance(delivered, list) or not all(map(nonempty, delivered)):
            errors.append(f"{label}: delivered must be a list of rule names")
        if "transcript" in case and not nonempty(case["transcript"]):
            errors.append(f"{label}: transcript must be a nonempty string")
        line = case.get("line", 1)
        if isinstance(line, bool) or not isinstance(line, int) or line < 1:
            errors.append(f"{label}: line must be a positive whole number")
    return errors


def object_list(data: dict, key: str) -> list[dict]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        sys.exit(f"{key} must be a list of objects")
    return value


def validate_evals(data: object) -> None:
    """Refuse what the runner and report would misread, in the whole file before any case is chosen."""
    if not isinstance(data, dict):
        sys.exit("an eval set is a JSON object")
    evals, triggers = object_list(data, "evals"), object_list(data, "triggers")
    batch = data.get("heldout") is True
    errors = [
        f"{key} must be true or false"
        for key in ("heldout", "spent")
        if key in data and not isinstance(data[key], bool)
    ]
    if data.get("spent") is True and not batch:
        errors.append('spent marks a decided held-out batch: it needs "heldout": true')
    if "batch" in data and not (
        batch and isinstance(data["batch"], str) and data["batch"]
    ):
        errors.append(
            'batch is the id `trial.py register` writes into a held-out batch ("heldout": true)'
        )
    if batch and "rule_cases" in data:
        errors.append("a held-out batch has no rule_cases: keep them in the dev set")
    errors += [error for e in evals for error in eval_errors(e)]
    errors += rule_case_errors(object_list(data, "rule_cases"))
    ids = [e["id"] for e in evals if isinstance(e.get("id"), str)]
    if len(ids) != len(set(ids)):
        errors.append("eval ids must be unique")
    errors += trigger_errors(triggers)
    errors += [
        error
        for item in [*evals, *triggers]
        for error in author_errors(item, required=batch)
    ]
    errors += source_errors("eval set", data)
    for q in triggers:
        errors += source_errors(repr(q.get("query")), q)
    if errors:
        sys.exit("\n".join(errors))


def author_errors(item: dict, *, required: bool) -> list[str]:
    """`author` is {"agent": <name>, "model": <provider/id>}: required in a held-out batch."""
    label = item.get("id") or repr(item.get("query"))
    author = item.get("author")
    if author is None:
        return (
            [f'{label}: a held-out case needs its author {{"agent", "model"}}']
            if required
            else []
        )
    if (
        isinstance(author, dict)
        and set(author) == {"agent", "model"}
        and all(map(nonempty, author.values()))
    ):
        return []
    return [
        (
            f'{label}: author must be {{"agent": <name>, "model": <provider/id>}}, '
            "both nonempty strings"
        )
    ]


def is_batch_path(path: Path) -> bool:
    return path.name == "evals.json" and bool(BATCH_DIR.fullmatch(path.parent.name))


def batch_place(path: Path, data: dict) -> str | None:
    """A held-out batch is heldout-<K>/evals.json beside the dev set, and that file is one."""
    if data.get("heldout") is True and not is_batch_path(path):
        return f"{path}: a held-out batch is <eval dir>/heldout-<K>/evals.json"
    if is_batch_path(path) and data.get("heldout") is not True:
        return f'{path}: a heldout-<K>/evals.json batch needs "heldout": true'
    return None


def composition(data: dict) -> list[str]:
    """Counts by category and trigger side, then each gap from the composition evals.md
    asks of this kind of file (dev set or held-out batch)."""
    batch = data.get("heldout") is True
    lines = case_composition(data["evals"], batch=batch) if data.get("evals") else []
    if triggers := data.get("triggers"):
        lines += trigger_composition(triggers, batch=batch)
    if data.get("spent") is True:
        lines.append(
            "warning: this batch is spent: it decided a candidate; write a fresh heldout-<K> batch"
        )
    return lines


def composition_line(data: dict) -> str:
    """The composition in one line, for a paid invocation: its gaps are listed by --dry-run
    and approve, where they get fixed or named."""
    lines = composition(data)
    gaps = sum(line.startswith("warning: ") for line in lines)
    counts = "; ".join(
        line for line in lines if not line.startswith(("warning: ", "note: "))
    )
    return counts + (f"; {gaps} composition gaps (listed by --dry-run)" if gaps else "")


def trigger_composition(triggers: list[dict], *, batch: bool) -> list[str]:
    minimum = TRIGGERS_PER_SIDE[batch]
    sides = {
        label: sum(q["should_trigger"] is side for q in triggers)
        for side, label in ((True, "should-load"), (False, "near-miss"))
    }
    lines = [
        f"triggers: should load {sides['should-load']}, near miss {sides['near-miss']}"
    ]
    lines += [
        f"warning: {n} {label} queries of at least {minimum}"
        for label, n in sides.items()
        if n < minimum
    ]
    return lines


def case_composition(evals: list[dict], *, batch: bool) -> list[str]:
    counts = dict.fromkeys(CATEGORIES, 0)
    for e in evals:
        category = e.get("category") or "unclassified"
        counts[category] = counts.get(category, 0) + 1
    kind = "held-out batch" if batch else "dev set"
    lines = [
        f"composition ({kind}): " + ", ".join(f"{c} {n}" for c, n in counts.items())
    ]
    for category, (low, target, batch_low) in CATEGORIES.items():
        n = counts[category]
        if n < (minimum := batch_low if batch else low):
            lines.append(
                f"warning: {category} has {n} of at least {minimum} cases"
                + (
                    " (none only when the guidance has no stop, ask or no-op rule)"
                    if category == "boundary"
                    else ""
                )
            )
        elif not batch and n < target:
            lines.append(f"note: {category} has {n} cases; a dev set aims for {target}")
    low, target, batch_low = BOUNDARY_PAIRS
    pairs = len(boundary_pairs(evals))
    if pairs < (minimum := batch_low if batch else low):
        lines.append(
            f"warning: {pairs} boundary pairs (a stop and a proceed case in one family) "
            f"of at least {minimum}"
        )
    elif not batch and pairs < target:
        lines.append(f"note: {pairs} boundary pairs; a dev set aims for {target}")
    if unclassified := counts.get("unclassified"):
        lines.append(f"warning: {unclassified} evals have no category")
    if unpaired := unpaired_boundary(evals):
        lines.append(
            "warning: boundary cases without a stop and a proceed side in their family: "
            + ", ".join(unpaired)
        )
    return lines


def boundary_sides(evals: list[dict]) -> dict[str, set[str]]:
    families: dict[str, set[str]] = {}
    for e in evals:
        if e.get("category") == "boundary" and e.get("family"):
            families.setdefault(e["family"], set()).add(e["side"])
    return families


def boundary_pairs(evals: list[dict]) -> list[str]:
    """Families with a stop and a proceed boundary case."""
    return sorted(f for f, s in boundary_sides(evals).items() if set(SIDES) <= s)


def unpaired_boundary(evals: list[dict]) -> list[str]:
    """Boundary cases whose family lacks a stop or a proceed side."""
    families = boundary_sides(evals)
    return sorted(
        {
            e["id"]
            for e in evals
            if e.get("category") == "boundary"
            and not set(SIDES) <= families.get(e.get("family"), set())
        }
    )


REACHES_TRIAL_SCRIPTS = b"TRIAL_SCRIPTS"


@functools.cache
def trial_imports(scripts: Path) -> re.Pattern[bytes]:
    """An import of one of the trial scripts' modules (trial, report, ...)."""
    stems = sorted(
        p.stem for p in scripts.glob("*.py") if not p.stem.startswith("test_")
    )
    names = b"|".join(re.escape(s.encode()) for s in stems) or b"(?!)"
    return re.compile(rb"^\s*(?:from|import)\s+(?:" + names + rb")\b", re.MULTILINE)


def reaches_trial_scripts(data: bytes) -> bool:
    """Whether a script can run the trial scripts: it names $TRIAL_SCRIPTS or imports one."""
    return REACHES_TRIAL_SCRIPTS in data or bool(
        trial_imports(common.SCRIPTS).search(data)
    )


def check_id(check: dict, eval_set: Path) -> str:
    """Identity of a check: its command, its timeout and what it can read (command_inputs),
    held-out batches beside the eval file left out: dev checks never read them. Any change
    there makes it another criterion."""
    definition = json.dumps(
        [
            check["run"],
            check.get("timeout", CHECK_TIMEOUT),
            command_inputs(check["run"], eval_set, batch_names(eval_set)),
        ]
    )
    return hashlib.sha256(definition.encode()).hexdigest()[:12]


@functools.cache
def batch_names(eval_set: Path) -> frozenset[str]:
    return frozenset(
        p.name for p in eval_set.iterdir() if p.is_dir() and BATCH_DIR.fullmatch(p.name)
    )


def command_inputs(command: str, eval_set: Path, skip: frozenset[str]) -> list[str]:
    """What a setup or check command can read beyond the trial copy: the whole eval set when
    it uses $EVAL_SET_DIR (any script there may read any of it), without the paths in `skip`
    (relative to it), each file it names beside it, and the trial scripts when it uses
    $TRIAL_SCRIPTS."""
    return [
        *([eval_set_id(eval_set, skip)] if "EVAL_SET_DIR" in command else []),
        *(
            f"{f}={tree_entry(f.parent, f)[0][-1]}"
            for f in common.beside_eval_set(command, eval_set)
        ),
        *([trial_scripts_id()] if "TRIAL_SCRIPTS" in command else []),
    ]


@functools.cache
def trial_scripts_id() -> str:
    """What a script reaching $TRIAL_SCRIPTS can import: every module there but the tests."""
    return hashlib.sha256(
        json.dumps(
            [
                [path.name, hashlib.sha256(path.read_bytes()).hexdigest()]
                for path in sorted(common.SCRIPTS.glob("*.py"))
                if not path.name.startswith("test_")
            ]
        ).encode()
    ).hexdigest()[:12]


def case_spec(e: dict, eval_set: Path) -> dict:
    """What the report needs of one eval: its plan, every criterion it must score, its category,
    and every other key that shapes the session or its checks (the environment as its hash,
    the starting files as `source`)."""
    return {
        **{
            k: e.get(k)
            for k in (
                "prompt",
                "prior_prompts",
                "baseline_prompt",
                "expectations",
                "category",
                "family",
                "side",
                "fixture",
                "repo",
                "rev",
                "setup",
                "history",
            )
        },
        "source": source_id(e, eval_set),
        "setup_scripts": setup_identity(e, eval_set),
        "author": e.get("author"),
        "max_time": e.get("max_time", RUN_MAX_TIME),
        "env": eval_env_hash(e),
        "checks": check_specs(e, eval_set),
        # Only when set: a key every spec gained would make earlier iterations incomparable.
        **({"host_ports": e["host_ports"]} if e.get("host_ports") else {}),
        **({"project_guidance": True} if e.get("project_guidance") else {}),
        **({"stand_ins": stand_ins_id(e, eval_set)} if e.get("stand_ins") else {}),
    }


def check_specs(e: dict, eval_set: Path) -> list[dict]:
    return [
        {"name": c["name"], "id": check_id(c, eval_set)} for c in e.get("checks", [])
    ]


def source_id(e: dict, eval_set: Path) -> str | None:
    """What a trial copy starts from, as prepare_work builds it: a repo's commit, or a fixture's contents."""
    if (repo := e.get("repo")) is not None:
        return repo_commit(str(Path(repo).expanduser()), e.get("rev") or "HEAD")
    if fixture := e.get("fixture"):
        return fixture_id(eval_set / fixture)
    return None


@functools.cache
def repo_commit(repo: str, rev: str) -> str:
    return git(Path(repo), "rev-parse", "--verify", f"{rev}^{{commit}}").strip()


@functools.cache
def fixture_id(fixture: Path) -> str:
    """Everything prepare_work copies from a fixture (all but .git), with the trial scripts when
    a fixture file reaches $TRIAL_SCRIPTS (setup runs it with that variable set).

    Cached: evals sharing a fixture hash it once per invocation.
    """
    return tree_id(fixture, frozenset({".git"}), frozenset())


def setup_identity(
    e: dict, eval_set: Path, skip: frozenset[str] = frozenset()
) -> list[str]:
    """What a setup command can read (command_inputs), its fixture left out: `source` holds
    it. Held-out batches stay in: a setup may copy them."""
    fixture = e.get("fixture")
    skip |= {str(Path(fixture))} if fixture else set()
    return command_inputs(e.get("setup") or "", eval_set, skip)


@functools.cache
def eval_set_id(eval_set: Path, skip: frozenset[str]) -> str:
    """The eval set's directory as a setup reads it, evals.json and heldout-<K> batches
    included (a setup may copy them), with what each direct link in it points to (the
    sandbox shows those too); without `skip` (the case's fixture, its `source`) and caches
    that running checks rewrites."""
    skip_names = frozenset(CACHE_DIRS)
    linked = [
        [link.name, tree_id(link.resolve(), skip_names, frozenset())]
        if link.is_dir()
        else tree_entry(link.resolve().parent, link.resolve())[0]
        for link in sorted(eval_set.iterdir())
        if link.is_symlink()
        and link.exists()
        and link.name not in skip_names
        and link.name not in skip
    ]
    entries = [tree_id(eval_set, skip_names, skip), linked]
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest()[:12]


def tree_id(root: Path, skip_names: frozenset[str], skip_paths: frozenset[str]) -> str:
    """Each path under `root` with its mode, a file's bytes, a symlink's target, empty
    directories included; names in `skip_names` (at any depth) and paths in `skip_paths`
    (relative to `root`) left out. A file that reaches $TRIAL_SCRIPTS adds the trial scripts."""
    entries, reaches = [], False
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        entries.append(tree_entry(root, base)[0])
        names = sorted(
            n
            for n in (*dirnames, *filenames)
            if n not in skip_names
            and str((base / n).relative_to(root)) not in skip_paths
        )
        # copytree(symlinks=True) copies a linked directory as a link: record it, do not walk it.
        dirnames[:] = [
            n for n in names if n in dirnames and not (base / n).is_symlink()
        ]
        for name in names:
            if name not in dirnames:
                entry, script = tree_entry(root, base / name)
                entries.append(entry)
                reaches = reaches or script
    if reaches:
        entries.append(["$TRIAL_SCRIPTS", trial_scripts_id()])
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest()[:12]


def tree_entry(root: Path, path: Path) -> tuple[list, bool]:
    """One path's identity, and whether it is a file that reaches $TRIAL_SCRIPTS."""
    rel = str(path.relative_to(root))
    if path.is_symlink():
        return [rel, "link", str(path.readlink())], False
    mode = stat.S_IMODE(path.stat().st_mode)
    if path.is_dir():
        return [rel, "dir", mode], False
    data = path.read_bytes()
    return [
        rel,
        "file",
        mode,
        hashlib.sha256(data).hexdigest(),
    ], reaches_trial_scripts(data)


def target_id(target: Path) -> str:
    """The --target's content, wherever it is linked from and under whatever name: a
    skill's directory, or a rule's or command's file (its mode and bytes)."""
    real = target.resolve()
    if real.is_dir():
        return tree_id(real, frozenset(CACHE_DIRS), frozenset())
    _, _, mode, digest = tree_entry(real.parent, real)[0]
    return hashlib.sha256(json.dumps([mode, digest]).encode()).hexdigest()[:12]


def criteria_id(path: Path, data: dict) -> str:
    """What the user approved of an eval file (`data`, as load_evals read it): the file
    without `spent`, and each case's and query's starting files (fixture or repo commit),
    setup identity and check identities with the scripts they reach. The file itself and
    the held-out batches beside a dev set stay out of the setup identity."""
    raw = json.loads(path.read_text())
    raw.pop("spent", None)
    eval_set = path.parent
    # A setup can read a regular file named like a batch; batches and links stay out.
    held = (
        p.name
        for p in eval_set.iterdir()
        if BATCH_DIR.fullmatch(p.name) and (p.is_symlink() or not p.is_file())
    )
    skip = frozenset({path.name, *held})
    sources = [
        [
            source_id(item, eval_set),
            setup_identity(item, eval_set, skip),
            [check_id(c, eval_set) for c in item.get("checks", [])],
            stand_ins_id(item, eval_set),
        ]
        for item in [*data.get("evals", []), *data.get("triggers", [])]
    ]
    canonical = json.dumps([raw, sources], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def case_keys(data: object) -> dict[str, set[str]]:
    """An eval file's case ids, families, and conversations and trigger queries
    (normalized). A case's conversation is its prior prompts, then its prompt: a
    command sent mid-session repeats its prompt across cases with different turns."""

    def items(key: str) -> list[dict]:
        value = data.get(key) if isinstance(data, dict) else None
        return (
            [i for i in value if isinstance(i, dict)] if isinstance(value, list) else []
        )

    def conversation(case: dict) -> str | None:
        prior = case.get("prior_prompts")
        turns = [p for p in prior if nonempty(p)] if isinstance(prior, list) else []
        prompt = case.get("prompt")
        return " → ".join([*turns, prompt]) if nonempty(prompt) else None

    evals, triggers = items("evals"), items("triggers")
    texts = [*(conversation(e) for e in evals), *(q.get("query") for q in triggers)]
    return {
        "id": {e["id"] for e in evals if isinstance(e.get("id"), str)},
        "family": {e["family"] for e in evals if nonempty(e.get("family"))},
        "prompt or query": {query_key(t) for t in texts if nonempty(t)},
    }


def batch_overlaps(path: Path, data: dict) -> list[str]:
    """What a held-out batch shares with the dev files beside its directory (../*.json
    holding evals) and the other batches (../heldout-*/evals.json)."""
    root = path.parent.parent
    others = [
        *sorted(root.glob("*.json")),
        *(
            p
            for p in sorted(root.glob("heldout-*/evals.json"))
            if p != path and BATCH_DIR.fullmatch(p.parent.name)
        ),
    ]
    mine = case_keys(data)
    problems = []
    for other in others:
        try:
            theirs = json.loads(other.read_text())
        except (OSError, ValueError) as error:
            problems.append(f"cannot compare the batch with {other}: {error}")
            continue
        if other.parent == root and not (
            isinstance(theirs, dict) and "evals" in theirs
        ):
            continue  # not a dev file
        shared = {k: sorted(mine[k] & v) for k, v in case_keys(theirs).items()}
        if any(shared.values()):
            problems.append(
                f"the batch shares with {other.relative_to(root)}: "
                + "; ".join(
                    f"{k} {', '.join(map(repr, v))}" for k, v in shared.items() if v
                )
                + "; a held-out case must be new to every other eval file"
            )
    return problems
