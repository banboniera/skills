"""Checks for the playwright-e2e-testing evals, run in the trial copy after the session.

Mutation testing: the agent's specs run against the correct page (specs.py applies its fixes to the
fixture's page) and must pass there. Each mutant breaks one behavior of the correct page; it is
killed when a spec that passed on the correct page stops passing. The first mutation check to run
tests every version of the page, four at a time, and keeps the results beside the trial copy for
the others; a check that finds that run unfinished cannot decide.

Usage: checks.py correct <spec>             the specs pass on the correct page
       checks.py stale <spec>               no spec failing on the correct page passes on the shipped one
       checks.py kill <spec> <mutant>       a spec passing on the correct page fails on the mutant (its slug)
       checks.py change-works <spec>        the reference spec for the requested change passes on the agent's app
       checks.py test-first <spec>          the session edited a spec before it edited the page
       checks.py count-tests <minimum>      e2e/ holds at least <minimum> tests
Exit 0 passes, 1 fails, 125 cannot decide.
"""

import importlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from specs import SPECS

HERE = Path(__file__).resolve().parent
UNDECIDED = 125
RUN_TIMEOUT = 600  # seconds for one run of the specs
# What a copy of the trial copy leaves out: the packages are linked back instead.
SKIP = shutil.ignore_patterns(
    "node_modules", ".git", "test-results", "playwright-report"
)
PORT = re.compile(r"127\.0\.0\.1:(?:\d+|__PORT__)")
SERVER_PORT = re.compile(r"PORT: '(?:\d+|__PORT__)'")
TEST = re.compile(r"^\s*test\(", re.MULTILINE)


class Undecided(Exception):  # noqa: N818 - names the exit status, not a failure
    pass


def slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def replace_once(source: str, find: str, replace: str, what: str) -> str:
    if source.count(find) != 1:
        msg = f"{what} does not match exactly once: {find!r}"
        raise ValueError(msg)
    return source.replace(find, replace)


def pages(spec: dict) -> dict[str, str]:
    """Every version of the page one mutation run tests: the shipped one, the correct one, and
    each mutant by its slug."""
    shipped = (HERE / "fixtures" / spec["fixture"] / spec["target"]).read_text()
    correct = shipped
    for before, after in spec["fixes"]:
        correct = replace_once(correct, before, after, "fix")
    versions = {"shipped": shipped, "correct": correct}
    for label, find, replace in spec["mutants"]:
        versions[slug(label)] = replace_once(correct, find, replace, f"mutant {label}")
    return versions


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def collect(suite: dict, file: str, titles: list[str], out: dict[str, bool]) -> None:
    """Each test of a Playwright JSON report suite by its file and titles: whether every attempt passed."""
    for spec in suite.get("specs", []):
        name = f"{spec.get('file', file)} > {' > '.join([*titles, spec['title']])}"
        results = [r for t in spec.get("tests", []) for r in t.get("results", [])]
        out[name] = bool(results) and all(r["status"] == "passed" for r in results)
    for child in suite.get("suites", []):
        inner = child.get("title") and child.get("title") != child.get("file")
        collect(
            child,
            child.get("file", file),
            [*titles, child["title"]] if inner else titles,
            out,
        )


def results_of(report: dict) -> dict[str, bool]:
    out: dict[str, bool] = {}
    for suite in report.get("suites", []):
        collect(suite, suite.get("file", ""), [], out)
    return out


def run_specs(project: Path, *only: str) -> tuple[set[str], set[str], str]:
    """Run the project's specs (or the files `only` names) on a free port; the passing and failing
    test names, and the tail of the output."""
    port = free_port()
    config = project / "playwright.config.ts"
    text = SERVER_PORT.sub(f"PORT: '{port}'", config.read_text())
    config.write_text(PORT.sub(f"127.0.0.1:{port}", text))
    report = project / "report.json"
    env = {
        **os.environ,
        "PLAYWRIGHT_JSON_OUTPUT_NAME": str(report),
        "CI": "",
        "NO_COLOR": "1",
    }
    cmd = [
        "node_modules/.bin/playwright",
        "test",
        "--reporter=json",
        "--retries=0",
        "--workers=4",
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
    results = results_of(json.loads(report.read_text())) if report.exists() else {}
    if not results:
        return set(), {"no tests ran"}, out
    passing = {name for name, ok in results.items() if ok}
    return passing, set(results) - passing, out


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
    versions = pages(spec)
    with tempfile.TemporaryDirectory(prefix="mutation-") as tmp:

        def run(item: tuple[str, str]) -> tuple[set[str], set[str], str]:
            key, source = item
            return run_specs(project(Path(tmp) / key, {spec["target"]: source}))

        with ThreadPoolExecutor(4) as pool:
            runs = dict(zip(versions, pool.map(run, versions.items()), strict=True))
    passing, failing, out = runs["correct"]
    result = {
        "passing": sorted(passing),
        "failing": sorted(failing),
        "output": out[-1500:],
        "stale": sorted(failing & runs["shipped"][0]),
        "killed": {
            slug(label): bool(passing - runs[slug(label)][0])
            for label, _, _ in spec["mutants"]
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
        print(f"passes only on the shipped page: {test}")
    return not found


def kill(name: str, mutant: str) -> bool:
    killed = mutation(name)["killed"]
    if mutant not in killed:
        msg = f"{name} has no mutant {mutant!r}"
        raise SystemExit(msg)
    print("killed" if killed[mutant] else "survived")
    return killed[mutant]


def change_works(name: str) -> bool:
    """The reference spec, beside the fixture's helpers, passes on the agent's app."""
    spec = SPECS[name]
    final = Path(spec["final_test"])
    helpers = HERE / "fixtures" / spec["fixture"] / "e2e" / "helpers.ts"
    files = {
        str(final): spec["final_source"],
        str(final.parent / "helpers.ts"): helpers.read_text(),
    }
    with tempfile.TemporaryDirectory(prefix="change-") as tmp:
        passing, failing, out = run_specs(project(Path(tmp) / "app", files), str(final))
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
        events_file(), lambda n: n.endswith(".spec.ts"), SPECS[name]["target"]
    )
    print(f"first spec edit: events line {first_test}; first page edit: line {first_target}")
    return 0 <= first_test < first_target


def count_tests(minimum: str) -> bool:
    count = sum(len(TEST.findall(p.read_text())) for p in Path("e2e").rglob("*.ts"))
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
