"""Simple commands of one bash result's trace, as (argv, exit status).

omp traces may omit a node's argv; then it is read from the command's span
of the traced script.
"""

import shlex


def simple_commands(result):
    trace = result.get("details", {}).get("trace", {})
    script = trace.get("script", "").encode()
    for unit in trace.get("units", []):
        for node in unit["nodes"]:
            if node.get("k") != "simple" or "st" not in node:
                continue
            argv = node.get("argv")
            if argv is None:
                start = unit["at"] + node["lo"]
                text = script[start : unit["at"] + node["hi"]].decode(errors="replace")
                try:
                    argv = shlex.split(text)
                except ValueError:
                    argv = text.split()
                while argv and "=" in argv[0] and not argv[0].startswith("-"):
                    argv = argv[1:]
            yield argv, node["st"]
