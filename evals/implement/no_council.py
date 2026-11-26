"""Pass when a small change dispatched no council member and wrote no implement plan file.

A council dispatch is a `task` call, or an eval call to `tool.task` or `agent(`, naming a
council member. A plan write is a `write` or `edit` to a `local://implement-` path. Reads
and other mentions of either do not count.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ["TRIAL_SCRIPTS"])
from transcript import read_trace, tool_paths


def violations(trace):
    for call in trace.calls:
        text = json.dumps(call.args)
        if call.name == "task" and "council-" in text:
            yield f"call {call.number}: task dispatches a council member"
        elif (
            call.name == "eval"
            and "council-" in text
            and ("tool.task" in text or "agent(" in text)
        ):
            yield f"call {call.number}: eval dispatches a council member"
        elif call.name in {"write", "edit"} and any(
            p.startswith("local://implement-") for p in tool_paths(call.args)
        ):
            yield f"call {call.number}: {call.name} writes an implement plan"


def check(events):
    if not events.is_file():
        return 125
    trace = read_trace(events.read_bytes())
    found = list(violations(trace))
    if found:
        print("; ".join(found))
        return 1
    if trace.damage:
        print("incomplete trace:", "; ".join(trace.damage))
        return 125
    print("no council dispatch and no plan file")
    return 0


if __name__ == "__main__":
    root = Path(os.environ["PI_CONFIG_FILES"].rsplit(os.pathsep, 1)[-1]).parent
    sys.exit(check(root / "events.jsonl"))
