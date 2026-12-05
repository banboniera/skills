"""Check the order of writes and command runs in the trial transcript.

red-green PATH [TEXT]: a test run failed before the first write to PATH, with
TEXT in its output, and a test run passed after the last write.
ran-after SCRIPT: a run of SCRIPT exited 0 after the last write to the project.
"""

import json
import os
import runpy
import sys
from pathlib import Path

from trace_argv import simple_commands

mode, target = sys.argv[1], sys.argv[2]
api = runpy.run_path(str(Path(os.environ["TRIAL_SCRIPTS"]) / "transcript.py"))
data = api["default_events"]().read_bytes()
trace = api["read_trace"](data)
if trace.damage:
    print("Transcript incomplete:", "; ".join(trace.damage))
    sys.exit(125)
scanner = api["Scanner"](
    api["Options"]("write", targets=[target])
    if mode == "red-green"
    else api["Options"]("project", reads=[target, "unittest", "pytest"]),
    trace.root,
)


def is_test(argv):
    program = Path(argv[0]).name if argv else ""
    if program == "pytest":
        return True
    return program.startswith("python") and any(
        a in ("unittest", "pytest")
        or (Path(a).name.startswith("test_") and a.endswith(".py"))
        or Path(a).parts[:1] == ("tests",)
        for a in argv[1:]
    )


def statuses(result, wanted):
    for argv, st in simple_commands(result):
        if wanted(argv):
            yield st


def runs_script(argv):
    return any(Path(a).name == target for a in argv[1:])


wanted = is_test if mode == "red-green" else runs_script
expect = (sys.argv[3:] or [""])[0]
calls = iter(trace.calls)
started = {}
wrote = False
red = False
green = False
for row in map(json.loads, (line for line in data.splitlines() if line.strip())):
    if row["type"] == "tool_execution_start":
        call = started[row["toolCallId"]] = next(calls)
        scanner.visit(call.number, call.name, call.args)
        for kind, reason, _ in scanner.findings:
            if kind == "unclear":
                print("Could not classify a call:", reason)
                sys.exit(125)
            wrote = True
            green = False
        scanner.findings.clear()
    elif (
        row["type"] == "tool_execution_end"
        and started[row["toolCallId"]].name == "bash"
    ):
        call = started[row["toolCallId"]]
        for st in statuses(row["result"], wanted):
            if st != 0 and not wrote and expect in call.output:
                red = True
            if st == 0 and wrote and (red or mode == "ran-after"):
                green = True

if mode == "red-green" and not red:
    print(f"No test run failed before the first write to {target}")
    sys.exit(1)
if not green:
    print(
        f"No passing test run after the last write to {target}"
        if mode == "red-green"
        else f"No passing run of {target} after the last project write"
    )
    sys.exit(1)
