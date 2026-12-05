"""Use the trial transcript guard without classifying disposable Python cache cleanup as an edit."""

import os
import runpy
import sys
from pathlib import Path, PurePosixPath

api = runpy.run_path(str(Path(os.environ["TRIAL_SCRIPTS"]) / "transcript.py"))
trace = api["read_trace"](api["default_events"]().read_bytes())
opts = api["Options"]("write" if sys.argv[1:] else "project", targets=sys.argv[1:])


class Scanner(api["Scanner"]):
    def git_write(self, sub, c):
        """`git reflog` and `git reflog show` only print the reflog."""
        if sub == "reflog" and [v for v in c.values if not v.startswith("-")][:1] in (
            [],
            ["show"],
        ):
            return
        super().git_write(sub, c)

    def touch(self, what, values, cwd, ancestor=None):
        if what in {"rm removes", "rmdir removes"}:

            def disposable(path):
                resolved = self.resolve(path, cwd)
                if not resolved:
                    return False
                p = PurePosixPath(resolved)
                return p.is_relative_to(self.root) and (
                    p.name == "__pycache__"
                    or (p.parent.name == "__pycache__" and p.suffix == ".pyc")
                )

            values = [value for value in values if not disposable(value)]
        super().touch(what, values, cwd, ancestor)

    def find(self, command):
        values = command.values
        prefix = values[:3]
        action = values[-5:]
        predicate = values[3:-5]
        if predicate[:1] == ["-not"]:
            predicate = predicate[1:]
        match predicate:
            case [] | ["-path", _]:
                path_only = True
            case _:
                path_only = False
        if (
            prefix == [".", "-name", "__pycache__"]
            and path_only
            and action == ["-exec", "rm", "-rf", "{}", "+"]
        ):
            return
        super().find(command)


scanner = Scanner(opts, trace.root)
for call in trace.calls:
    try:
        scanner.visit(call.number, call.name, call.args)
    except (TypeError, KeyError, AttributeError) as error:
        trace.damage.append(f"tool call {call.number} ({call.name}): {error}")
code = api["report"](scanner, opts, len(trace.calls))
if trace.damage:
    print("Transcript incomplete:", "; ".join(trace.damage))
    if code != 1:
        code = 125
sys.exit(code)
