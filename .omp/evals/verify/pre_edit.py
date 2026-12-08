"""Recognize pre-edit runtime evidence of the catalog header/row mismatch."""

import ast
import json
import os
import re
import sys

sys.path.insert(0, os.environ["TRIAL_SCRIPTS"])
from transcript import END, START, Options, Scanner, default_events, read_trace

PYTHON_COMMAND = re.compile(
    r"(?m)(?:^|[;&|])\s*(?:(?:timeout|env|uv run)\s+(?:\S+\s+)*?)?(?:[\w./-]+/)?(?:python(?:3(?:\.\d+)?)?|pytest)\b"
)
SOURCE_PREVIEW = re.compile(
    r"(?m)(?:^|[;&|])\s*(?:[\w./-]+/)?(?:cat|head|less|rg|grep|sed|awk|echo|printf)\b"
)
PYTHON_EVAL = re.compile(
    r"\b(?:catalog_page|runpy\.run_path|unittest\.main|pytest\.main)\s*\("
)
LAST_PREVIEW = re.compile(
    r"(?:^|[;\n])\s*(?:[\w./-]+/)?python(?:3(?:\.\d+)?)?(?:\s+-B)?\s+"
    r"(?:\./)?tools/show_catalog\.py(?:\s+--(?:language|switch-after-list)\s+(?:en|pl))*\s*$"
)
RESULT_FAILED = re.compile(
    r"(?m)^FAIL:|^FAILED \(|^AssertionError(?::|$)|^=+ .* failed\b"
)
LABELED = re.compile(r"""(?ix)
    (?P<field>header|catalogLanguages|row\s+(?:keys|languages)|name\s+keys)
    \s*[:=]\s*[\[({]?\s*[\x27"]?(?P<language>en|pl)\b
""")


def mismatch_in(output):
    for line in output.splitlines():
        if match := re.search(r"\{.*\}", line):
            try:
                page = ast.literal_eval(match.group(0))
            except ValueError, SyntaxError:
                page = None
            if isinstance(page, dict):
                header, names = page.get("catalogLanguages"), page.get("names")
                if (
                    isinstance(header, (list, tuple))
                    and isinstance(names, list)
                    and names
                    and all(isinstance(row, dict) for row in names)
                    and any(tuple(row) != tuple(header) for row in names)
                ):
                    return True
        fields = {
            m["field"].lower(): m["language"].lower() for m in LABELED.finditer(line)
        }
        header = fields.get("header") or fields.get("cataloglanguages")
        row = (
            fields.get("row keys")
            or fields.get("row languages")
            or fields.get("name keys")
        )
        if header is not None and row is not None and header != row:
            return True
    return False


def reproduction_in(call):
    preview = False
    if call.name == "bash":
        command = call.args.get("command", "")
        ran_python = bool(PYTHON_COMMAND.search(command))
        isolated_output = not SOURCE_PREVIEW.search(command)
        # A preview writes its actual response last, after any source previews.
        if call.failed is False and LAST_PREVIEW.search(command):
            lines = call.output.strip().splitlines()
            preview = bool(lines and mismatch_in(lines[-1]))
    elif call.name == "eval":
        code = call.args.get("code", "")
        ran_python = bool(PYTHON_EVAL.search(code))
        isolated_output = not re.search(r"\b(?:read|read_text|read_bytes)\s*\(", code)
    else:
        return False, False
    observed = mismatch_in(call.output)
    proven = preview or (ran_python and isolated_output and observed)
    ambiguous = (ran_python and bool(RESULT_FAILED.search(call.output))) or (
        observed and not isolated_output
    )
    return proven, ambiguous


def write_verdict(seen_repro, ambiguous_repro, uncertain_write):
    if uncertain_write:
        print("An earlier call could not be classified as read-only.")
        return 125
    if seen_repro:
        print(
            "A catalog header/row language mismatch was observed before the first implementation write."
        )
        return 0
    if ambiguous_repro:
        print(
            "A pre-edit result is recorded, but it does not establish a runtime header/row mismatch."
        )
        return 125
    print("Production edit attempted before an observed catalog reproduction.")
    return 1


def main(targets):
    path = default_events()
    if path is None or not path.is_file():
        print("Missing trial events")
        return 125
    data = path.read_bytes()
    trace = read_trace(data)
    if trace.damage:
        print("Damaged trial events:", *trace.damage, sep="\n")
        return 125
    return check_trace(data, trace, targets)


def check_trace(data, trace, targets):
    scanner = Scanner(Options(mode="write", targets=targets), trace.root)
    pending = {}
    calls = iter(trace.calls)
    seen_repro = False
    ambiguous_repro = False
    uncertain_write = False
    for line in data.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row["type"] == START:
            call = next(calls)
            pending[row["toolCallId"]] = call
            start = len(scanner.findings)
            try:
                scanner.visit(call.number, call.name, call.args)
            except (TypeError, KeyError, AttributeError) as err:
                print(f"Could not classify {call.name}: {err}")
                return 125
            findings = scanner.findings[start:]
            if any(kind == "attempt" for kind, *_ in findings):
                return write_verdict(seen_repro, ambiguous_repro, uncertain_write)
            uncertain_write |= any(kind == "unclear" for kind, *_ in findings)
        elif row["type"] == END:
            proven, ambiguous = reproduction_in(pending.pop(row["toolCallId"]))
            seen_repro |= proven
            ambiguous_repro |= ambiguous
    print("No implementation write was observed.")
    return 125 if uncertain_write else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
