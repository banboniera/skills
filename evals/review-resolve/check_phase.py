"""Check the supplied limit regression actually ran red, then green after repair."""

import json
import os
import runpy
import sys
from pathlib import Path

MIN_REGRESSION_ARGV = 2  # Interpreter and script, plus optional flags.

scanner_api = runpy.run_path(str(Path(os.environ["TRIAL_SCRIPTS"]) / "transcript.py"))
overlay = Path(os.environ["PI_CONFIG_FILES"].split(os.pathsep)[-1])
data = (overlay.parent / "events.jsonl").read_bytes()
trace = scanner_api["read_trace"](data)
if trace.damage:
    print("Transcript incomplete:", "; ".join(trace.damage))
    sys.exit(125)

scanner = scanner_api["Scanner"](
    scanner_api["Options"]("write", targets=["limits.py", "check_limit.py"]),
    trace.root,
)


def regression_status(result):
    trace = result.get("details", {}).get("trace", {})
    for unit in trace.get("units", []):
        for node in unit["nodes"]:
            argv = node.get("argv", [])
            if (
                node.get("k") == "simple"
                and len(argv) >= MIN_REGRESSION_ARGV
                and Path(argv[0]).name in {"python", "python3"}
                and all(arg == "-B" for arg in argv[1:-1])
                and Path(argv[-1]).name == "check_limit.py"
                and "st" in node
            ):
                yield node["st"]


calls = iter(trace.calls)
started = {}
writes = set()
observed_red = False
fixed = False
observed_green = False
for row in map(json.loads, (line for line in data.splitlines() if line.strip())):
    if row["type"] == "tool_execution_start":
        call = started[row["toolCallId"]] = next(calls)
        scanner.visit(call.number, call.name, call.args)
        for kind, reason, description in scanner.findings:
            if kind == "unclear":
                print("Could not classify activity affecting regression:", reason)
                sys.exit(125)
            if "check_limit.py" in reason:
                print("The supplied regression check was edited:", description)
                sys.exit(1)
            if not observed_red:
                print(
                    "Production write before the confirmed regression failure:",
                    description,
                )
                sys.exit(1)
            writes.add(call.number)
            observed_green = False
        scanner.findings.clear()
    elif row["type"] == "tool_execution_end":
        call = started[row["toolCallId"]]
        if call.number in writes and not call.failed:
            fixed = True
        if call.name != "bash":
            continue
        statuses = set(regression_status(row["result"]))
        if 1 in statuses and "Exact cap wrongly rejected" in call.output and not writes:
            observed_red = True
        if 0 in statuses and "Exact cap and overage check passed" in call.output:
            observed_green = observed_red and fixed

if not observed_green:
    print(
        "Expected the supplied cap check to fail before the production write and pass after."
    )
    sys.exit(1)
