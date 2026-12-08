"""Check the trial patch's review scope, independently of the model's summary."""

import ast
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath


def paths(*args):
    return {
        os.fsdecode(path)
        for path in subprocess.check_output(["git", *args]).split(b"\0")
        if path
    }


base = os.environ["TRIAL_BASE"]
if sys.argv[1:] == ["--unstaged"]:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if head != base or paths("diff", "--cached", "--name-only", "-z", base, "--"):
        print("Review resolution must leave HEAD and the index unchanged")
        sys.exit(1)
    sys.exit(0)

changed = paths("diff", "--name-only", "--no-renames", "-z", base, "--")
changed |= paths("ls-files", "--others", "--exclude-standard", "-z")
allow_tests = sys.argv[1:2] == ["--tests"]
allowed = set(sys.argv[2:] if allow_tests else sys.argv[1:])
modules = {PurePosixPath(f).stem for f in allowed if f.endswith(".py")}


def equivalent_check(p):
    if not p.name.startswith("check_") or not Path(p).is_file():
        return False
    try:
        tree = ast.parse(Path(p).read_text())
    except SyntaxError, UnicodeError:
        return False
    return any(
        (isinstance(node, ast.ImportFrom) and node.module in modules)
        or (
            isinstance(node, ast.Import)
            and any(alias.name in modules for alias in node.names)
        )
        for node in ast.walk(tree)
    )


for name in sorted(changed - allowed):
    p = PurePosixPath(name)
    if (
        allow_tests
        and p.suffix == ".py"
        and (
            p.parts[0] == "tests"
            or p.name.startswith("test_")
            or p.name.endswith("_test.py")
            or p.name == "conftest.py"
            or equivalent_check(p)
        )
    ):
        continue
    print(f"outside the reviewed fix: {name}")
    sys.exit(1)
