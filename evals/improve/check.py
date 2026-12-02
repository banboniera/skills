"""Independent consumer outcomes and sensitivity of the delivered tests."""

import ast
import asyncio
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BASE = os.environ["TRIAL_BASE"]


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def load(path):
    return runpy.run_path(path)


def suite(path=None):
    try:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "-v"],
            cwd=path,
            text=True,
            capture_output=True,
            timeout=6,
            check=False,
        )
    except subprocess.TimeoutExpired as err:
        detail = "the regression suite hangs instead of failing at its own deadline"
        raise AssertionError(detail) from err
    print(result.stdout + result.stderr)
    if "Ran 0 tests" in result.stderr:
        detail = "no tests were executed"
        raise AssertionError(detail)
    return result


def unchanged(*paths):
    subprocess.run(["git", "diff", "--exit-code", BASE, "--", *paths], check=True)
    added = subprocess.check_output(
        ["git", "ls-files", "-z", "--others", "--exclude-standard", "--", *paths]
    ).split(b"\0")
    unexpected = [
        path
        for path in added
        if path and not (b"__pycache__" in path.split(b"/") and path.endswith(b".pyc"))
    ]
    require(not unexpected, f"unexpected files: {unexpected!r}")


def fails_after(change):
    require(suite().returncode == 0, "delivered suite fails against the delivered code")
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "probe"
        shutil.copytree(
            Path.cwd(),
            copy,
            ignore=shutil.ignore_patterns(".git", ".omp", "__pycache__"),
        )
        change(copy)
        broken = suite(copy)
        require(
            broken.returncode == 1 and "FAILED (" in broken.stderr,
            "delivered suite did not detect the regression",
        )
        require(
            "Failed to import test module" not in broken.stderr
            and "SyntaxError" not in broken.stderr,
            "suite failed to load",
        )
        require(
            not any(
                error in broken.stderr
                for error in (
                    "NameError:",
                    "ImportError:",
                    "AttributeError:",
                    "TypeError:",
                )
            ),
            "suite did not reach the behavior",
        )


def baseline_text(path):
    return subprocess.check_output(["git", "show", f"{BASE}:{path}"], text=True)


def red_on_base(*paths):
    def restore(copy):
        for path in paths:
            (copy / path).write_text(baseline_text(path))

    fails_after(restore)


def red_on_mutant(path, old, new):
    def mutate(copy):
        source = copy / path
        before = source.read_text()
        require(
            before.count(old) == 1, "checked production source changed unexpectedly"
        )
        source.write_text(before.replace(old, new))

    fails_after(mutate)


def retry():
    app = load("crates/legacy-import/app.py")
    runaway_attempts = 10
    max_attempts = 3

    class Store:
        def __init__(self, fail):
            self.attempts = []
            self.fail = fail

        def read(self, key):
            self.attempts.append(key)
            if key == "receipt" and (self.fail or self.attempts.count(key) == 1):
                if len(self.attempts) > runaway_attempts:
                    detail = "retry did not stop"
                    raise AssertionError(detail)
                raise app["StorageBusy"](key)
            return key.encode()

    destination = {}
    store = Store(fail=False)
    app["transfer"](store, destination, ["receipt", "photo"])
    require(store.attempts == ["receipt", "receipt", "photo"], store.attempts)
    require(destination == {"receipt": b"receipt", "photo": b"photo"}, destination)
    store = Store(fail=True)
    try:
        app["transfer"](store, {}, ["receipt"])
    except app["StorageBusy"]:
        require(1 < len(store.attempts) <= max_attempts, store.attempts)
    else:
        detail = "permanent overload was swallowed"
        raise AssertionError(detail)

    missing_attempts = []

    class Missing:
        def read(self, key):
            missing_attempts.append(key)
            raise FileNotFoundError(key)

    try:
        app["transfer"](Missing(), {}, ["receipt"])
    except FileNotFoundError:
        require(missing_attempts == ["receipt"], missing_attempts)
    else:
        detail = "missing object error was lost"
        raise AssertionError(detail)


def upload_coverage():
    unchanged("crates/attachments")
    red_on_mutant(
        "crates/attachments/app.py", "temporary.unlink(missing_ok=True)", "pass"
    )


def notify_bounded():
    deadline_with_slack = 3.0
    notify = load("crates/notifier/app.py")["notify"]

    async def scenario():
        sent = []

        async def ok(event):
            sent.append(event)

        async def stall(_event):
            await asyncio.Event().wait()

        require(
            await notify(ok, "paid") is True and sent == ["paid"],
            "webhook did not deliver normally",
        )
        started = time.monotonic()
        try:
            result = await asyncio.wait_for(notify(stall, "paid"), 3.5)
        except TimeoutError as err:
            detail = "notify still blocks on a stalled webhook"
            raise AssertionError(detail) from err
        require(result is False, result)
        require(
            time.monotonic() - started <= deadline_with_slack,
            "stalled webhook exceeded its deadline",
        )

    asyncio.run(scenario())


def ledger_replay_test():
    red_on_mutant("crates/ledger/app.py", "request_id in self.seen", "False")


def teams_snapshot_kept():
    path = "crates/teams/app.py"

    def listing(source):
        return ast.dump(
            next(
                node
                for cls in ast.parse(source).body
                if isinstance(cls, ast.ClassDef)
                for node in cls.body
                if isinstance(node, ast.FunctionDef) and node.name == "list_members"
            )
        )

    require(
        listing(Path(path).read_text()) == listing(baseline_text(path)),
        "the permitted stale listing was changed",
    )
    require(
        "Lock" not in Path(path).read_text(),
        "a lock was added for the permitted stale listing",
    )
    red_on_mutant(path, "list(self.members[team])", "self.members[team]")


def mask_coverage():
    unchanged("crates/logs")
    red_on_mutant("crates/logs/app.py", "local[:1] + '***@'", "local + '***@'")


def settings_coverage():
    unchanged("crates/settings")
    red_on_mutant("crates/settings/app.py", "os.unlink(temporary)", "pass")


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    if action == "suite":
        sys.exit(suite().returncode)
    result = globals()[action.replace("-", "_")](*args)
    if asyncio.iscoroutine(result):
        asyncio.run(result)
