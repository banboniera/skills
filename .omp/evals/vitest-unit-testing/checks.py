"""Checks for the vitest-unit-testing evals, run in the trial copy after the session.

Mutation testing: the agent's tests run against the correct sources (specs.py applies its fixes to
the fixture's sources) and must pass there. Each mutant breaks one behavior of the correct sources;
it is killed when a test that passed on the correct sources stops passing. The first mutation check
to run tests every version of the sources, six at a time, and keeps the results beside the trial
copy for the others; a check that finds that run unfinished cannot decide.

Usage: checks.py correct <spec>             the tests pass on the correct sources
       checks.py stale <spec>               no test failing on the correct sources passes on the shipped ones
       checks.py kill <spec> <mutant>       a test passing on the correct sources fails on the mutant (its slug)
       checks.py change-works <spec>        the reference test for the requested change passes on the agent's code
       checks.py test-first <spec>          the session edited a test before it edited the changed file
       checks.py count-tests <minimum>      src/ holds at least <minimum> tests
Exit 0 passes, 1 fails, 125 cannot decide.
"""

import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from specs import SPECS

HERE = Path(__file__).resolve().parent
UNDECIDED = 125
RUN_TIMEOUT = 600  # seconds for one run of the tests
# What a copy of the trial copy leaves out: the packages are linked back instead.
SKIP = shutil.ignore_patterns("node_modules", ".git", "coverage")
TEST_FILE = re.compile(r"\.(test|spec)\.(ts|tsx)$")
TEST = re.compile(r"^\s*(?:it|test)(?:\.each\([\s\S]*?\))?\(", re.MULTILINE)


class Undecided(Exception):  # noqa: N818 - names the exit status, not a failure
    pass


def slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def replace_once(source: str, find: str, replace: str, what: str) -> str:
    if source.count(find) != 1:
        msg = f"{what} does not match exactly once: {find!r}"
        raise ValueError(msg)
    return source.replace(find, replace)


def versions(spec: dict) -> dict[str, dict[str, str]]:
    """Every version of the sources one mutation run tests, as the files it writes: the shipped
    ones, the correct ones, and each mutant by its slug."""
    fixture = HERE / "fixtures" / spec["fixture"]
    files = {file for file, _, _ in spec["fixes"]} | {
        file for _, file, _, _ in spec["mutants"]
    }
    shipped = {file: (fixture / file).read_text() for file in sorted(files)}
    correct = dict(shipped)
    for file, before, after in spec["fixes"]:
        correct[file] = replace_once(correct[file], before, after, "fix")
    out = {"shipped": shipped, "correct": correct}
    for label, file, find, replace in spec["mutants"]:
        mutant = replace_once(correct[file], find, replace, f"mutant {label}")
        out[slug(label)] = {**correct, file: mutant}
    return out


def results_of(report: dict, project: Path) -> tuple[set[str], set[str]]:
    """Passing and failing test names of a Vitest JSON report; a file that failed to run counts
    as one failing test."""
    passing: set[str] = set()
    failing: set[str] = set()
    for file in report.get("testResults", []):
        name = os.path.relpath(file["name"], project)
        tests = file.get("assertionResults", [])
        if not tests and file.get("status") == "failed":
            failing.add(f"{name} (file failed to run)")
        for test in tests:
            ok = test["status"] == "passed"
            (passing if ok else failing).add(f"{name} > {test['fullName']}")
    return passing, failing


def run_tests(project: Path, *only: str) -> tuple[set[str], set[str], str]:
    """Run the project's tests (or the files `only` names); the passing and failing test names,
    and the tail of the output."""
    report = project / "report.json"
    env = {**os.environ, "CI": "1", "NO_COLOR": "1"}
    cmd = [
        "node_modules/.bin/vitest",
        "run",
        "--reporter=json",
        f"--outputFile={report}",
        *only,
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=project,
            capture_output=True,
            text=True,
            check=False,
            timeout=RUN_TIMEOUT,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return set(), {"timeout"}, "timeout"
    out = proc.stdout[-2000:] + proc.stderr[-2000:]
    if not report.exists():
        return set(), {"no tests ran"}, out
    passing, failing = results_of(json.loads(report.read_text()), project)
    if not passing and not failing:
        failing.add("no tests ran")
    return passing, failing, out


def project(dest: Path, files: dict[str, str]) -> Path:
    """A copy of the trial copy at `dest` with `files` written over it and its packages linked."""
    work = Path.cwd()
    shutil.copytree(work, dest, symlinks=True, ignore=SKIP)
    (dest / "node_modules").symlink_to(work / "node_modules")
    for rel, source in files.items():
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        (dest / rel).write_text(source)
    return dest


def mutation(name: str) -> dict:
    """The mutation run's results, computed by the first check that asks for them."""
    store = Path.cwd().parent / "mutation.json"
    started = Path.cwd().parent / "mutation.started"
    if store.exists():
        return json.loads(store.read_text())
    if started.exists():
        msg = "an earlier check started the mutation run and did not finish it"
        raise Undecided(msg)
    started.touch()
    spec = SPECS[name]
    sources = versions(spec)
    with tempfile.TemporaryDirectory(prefix="mutation-") as tmp:

        def run(item: tuple[str, dict[str, str]]) -> tuple[set[str], set[str], str]:
            key, files = item
            return run_tests(project(Path(tmp) / key, files))

        with ThreadPoolExecutor(6) as pool:
            runs = dict(zip(sources, pool.map(run, sources.items()), strict=True))
    passing, failing, out = runs["correct"]
    result = {
        "passing": sorted(passing),
        "failing": sorted(failing),
        "output": out[-1500:],
        "stale": sorted(failing & runs["shipped"][0]),
        "killed": {
            slug(label): bool(passing - runs[slug(label)][0])
            for label, _, _, _ in spec["mutants"]
        },
    }
    store.write_text(json.dumps(result, indent=2))
    return result


def correct(name: str) -> bool:
    result = mutation(name)
    print(f"{len(result['passing'])} passing, {len(result['failing'])} failing")
    for test in result["failing"]:
        print(f"  failing: {test}")
    if not result["passing"]:
        print(result["output"])
    return bool(result["passing"]) and not result["failing"]


def stale(name: str) -> bool:
    found = mutation(name)["stale"]
    for test in found:
        print(f"passes only on the shipped sources: {test}")
    return not found


def kill(name: str, mutant: str) -> bool:
    killed = mutation(name)["killed"]
    if mutant not in killed:
        msg = f"{name} has no mutant {mutant!r}"
        raise SystemExit(msg)
    print("killed" if killed[mutant] else "survived")
    return killed[mutant]


def change_works(name: str) -> bool:
    """The reference test passes on the agent's code."""
    spec = SPECS[name]
    files = {spec["final_test"]: spec["final_source"]}
    with tempfile.TemporaryDirectory(prefix="change-") as tmp:
        dest = project(Path(tmp) / "app", files)
        passing, failing, out = run_tests(dest, spec["final_test"])
    for test in sorted(failing):
        print(f"  failing: {test}")
    if not passing:
        print(out)
    return bool(passing) and not failing


def events_file() -> Path:
    """events.jsonl beside the trial overlay, the last path of PI_CONFIG_FILES."""
    overlay = os.environ.get("PI_CONFIG_FILES", "").split(os.pathsep)[-1]
    path = Path(overlay).parent / "events.jsonl"
    if not overlay or not path.is_file():
        msg = f"no events file at {path}"
        raise Undecided(msg)
    return path


def edit_order(events: Path, is_test, target: str) -> tuple[int, int]:
    """Line of events.jsonl holding the first edit, write or ast_edit call that changes a test,
    and of the first that changes the target; -1 when none does."""
    tool_paths = importlib.import_module("transcript").tool_paths
    first_test = first_target = -1
    for number, line in enumerate(events.read_text().splitlines(), 1):
        try:
            event = json.loads(line)
        except json.JSONDecodeError as error:
            msg = f"{events}:{number} is not JSON, so the order of edits is unknown"
            raise Undecided(msg) from error
        if event.get("type") != "tool_execution_start" or event.get("toolName") not in (
            "edit",
            "write",
            "ast_edit",
        ):
            continue
        try:
            names = [Path(p).name for p in tool_paths(event.get("args") or {})]
        except TypeError as error:  # malformed path arguments
            msg = f"{events}:{number}: {error}"
            raise Undecided(msg) from error
        if first_test < 0 and any(is_test(n) for n in names):
            first_test = number
        if first_target < 0 and Path(target).name in names:
            first_target = number
    return first_test, first_target


def test_first(name: str) -> bool:
    sys.path.insert(0, os.environ["TRIAL_SCRIPTS"])
    first_test, first_target = edit_order(
        events_file(), lambda n: bool(TEST_FILE.search(n)), SPECS[name]["target"]
    )
    print(f"first test edit: events line {first_test}; first code edit: line {first_target}")
    return 0 <= first_test < first_target


def count_tests(minimum: str) -> bool:
    files = [p for p in Path("src").rglob("*") if TEST_FILE.search(p.name)]
    count = sum(len(TEST.findall(p.read_text())) for p in files)
    print(f"{count} tests")
    return count >= int(minimum)


COMMANDS = {
    "correct": correct,
    "stale": stale,
    "kill": kill,
    "change-works": change_works,
    "test-first": test_first,
    "count-tests": count_tests,
}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in COMMANDS:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        return 0 if COMMANDS[argv[0]](*argv[1:]) else 1
    except Undecided as reason:
        print(f"cannot decide: {reason}")
        return UNDECIDED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
