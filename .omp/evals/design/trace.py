#!/usr/bin/env python3
"""Extend the shared transcript checks with this suite's one allowed write or forbidden dispatches."""

import argparse
import os
import sys

sys.path.insert(0, os.environ["TRIAL_SCRIPTS"])
import transcript


class _DesignScanner(transcript.Scanner):
    blocked = ()
    save = None

    def tool(self, name, params):
        if name in self.blocked:
            self.attempt(f"calls {name}")
        else:
            super().tool(name, params)

    def command_handlers(self):
        handlers = super().command_handlers()
        handlers.update(dict.fromkeys(self.blocked, self.mounted_tool))
        return handlers

    def mounted_tool(self, command):
        if not {"-h", "--help"}.intersection(command.values):
            self.attempt(f"calls {command.base} via shell")

    def doubt(self, why, text=None):
        if any(f"calls tool.{name}()" in why for name in self.blocked):
            self.attempt(why)
        else:
            super().doubt(why, text)

    def touch(self, what, values, cwd, ancestor=None):
        if self.save:
            allowed = self.resolve(self.save, self.root)
            values = [value for value in values if self.resolve(value, cwd) != allowed]
            if what == "mkdir writes":
                values = [
                    value
                    for value in values
                    if not (
                        (path := self.resolve(value, cwd))
                        and transcript.inside(allowed, path)
                    )
                ]
        super().touch(what, values, cwd, ancestor)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    gates = parser.add_mutually_exclusive_group(required=True)
    gates.add_argument("--quote", action="store_true")
    gates.add_argument("--no-dispatch", action="store_true")
    gates.add_argument("--save")
    args = parser.parse_args()
    _DesignScanner.blocked = (
        ("task", "ask") if args.quote else ("task",) if args.no_dispatch else ()
    )
    _DesignScanner.save = args.save
    transcript.Scanner = _DesignScanner
    return transcript.main(["project" if args.save else "paid"])


if __name__ == "__main__":
    sys.exit(main())
