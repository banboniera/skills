#!/usr/bin/env python3
"""Local OMP triage: metadata and ranked leads, never incident verdicts."""

import argparse
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from session_facts import SUMMARY_LEADS, Evidence, Transcript, context, label
from session_sources import (
    agent_directory,
    decode,
    open_journal,
    source_id,
    sources,
    timestamp,
)

CONTEXT = (
    "AGENTS.md",
    "CLAUDE.md",
    "RULES.md",
    "WATCHDOG.md",
    "WATCHDOG.yml",
    "WATCHDOG.yaml",
)
NATIVE = (
    *CONTEXT,
    "config.yml",
    "config.yaml",
    "settings.json",
    "models.yml",
    "models.yaml",
    "models.json",
    "models.jsonc",
    "mcp.json",
    ".mcp.json",
    "skills/*/SKILL.md",
    "managed-skills/*/SKILL.md",
    "rules/*.md",
    "rules/*.mdc",
    "agents/*.md",
    "commands/*.md",
    "tools/*.ts",
    "tools/*.js",
    "extensions/*.ts",
    "extensions/*.js",
    "extensions/*/index.ts",
    "extensions/*/index.js",
    "hooks/pre/*.ts",
    "hooks/pre/*.js",
    "hooks/post/*.ts",
    "hooks/post/*.js",
)


def files(root, patterns):
    found = {}
    for pattern in patterns:
        for path in sorted(root.glob(pattern)):
            if path.is_file():
                key = "/".join(
                    label(part) if part != ".mcp.json" else part
                    for part in path.relative_to(root).parts
                )
                found[key] = path.stat().st_size
    return found


def inventory(args):
    agent = files(args.agent_dir, NATIVE)
    project = files(args.project, (*CONTEXT, "mcp.json", ".mcp.json"))
    local = files(args.project / ".omp", NATIVE)
    project.update({f".omp/{key}": size for key, size in local.items()})
    return {
        "local_files": {"agent": agent, "project": project},
        "overlapping_files": sorted(agent.keys() & local.keys()),
    }


def current_context():
    # Opt-in: use only session_init metadata and never add this run to the sample.
    current = os.environ.get("PI_SESSION_FILE")
    if not current:
        return {"status": "unset"}
    last = None
    try:
        journal = open_journal(Path(current))
    except FileNotFoundError:
        return {"status": "missing"}
    with journal as lines:
        for raw in lines:
            if (row := decode(raw)) and row["type"] == "session_init":
                last = row
    if last is None:
        return {"status": "no_session_init"}
    return {"status": "available", **context(last)}


def audit(args):
    evidence = Evidence(full=args.full)
    if args.locate:
        for path, *_ in sources(args, evidence.coverage):
            if source_id(path) == args.locate:
                return str(path)
        msg = "reference not found in scope"
        raise ValueError(msg)
    report = inventory(args) if args.full or args.inventory_only else {}
    if args.current:
        report["current_base"] = current_context()
    if args.inventory_only:
        return report
    for path, family, worker, slot in sources(args, evidence.coverage):
        try:
            Transcript(evidence, family).visit(path, args, worker=worker, slot=slot)
        except OSError, EOFError:
            evidence.coverage["gaps"]["unreadable"] += 1
    report["window"] = [args.since.isoformat(), args.until.isoformat()]
    return report | evidence.report()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--project",
        type=Path,
        default=Path.cwd(),
        help="project directory, including sessions started below it",
    )
    cli.add_argument(
        "--agent-dir", type=Path, help="OMP profile directory containing config.yml"
    )
    cli.add_argument(
        "--sessions",
        type=Path,
        help="sessions directory or one explicit .jsonl[.gz] file (any cwd)",
    )
    cli.add_argument(
        "--since",
        type=timestamp,
        help="inclusive UTC start (default 14 days before end)",
    )
    cli.add_argument(
        "--until",
        type=timestamp,
        default=datetime.now(UTC),
        help="exclusive UTC end (default now)",
    )
    cli.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="skip a journal by glob; repeatable; excluding the main file skips workers",
    )
    cli.add_argument(
        "--current",
        action="store_true",
        help="include last session_init metadata from PI_SESSION_FILE",
    )
    output = cli.add_mutually_exclusive_group()
    output.add_argument(
        "--full",
        action="store_true",
        help=f"all leads, inventory, contexts, tools, loads and usage instead of top {SUMMARY_LEADS}",
    )
    output.add_argument(
        "--inventory-only", action="store_true", help="skip historical journals"
    )
    output.add_argument(
        "--locate",
        metavar="ID",
        help="print only the private local path of one source as a JSON string",
    )
    args = cli.parse_args()
    try:
        args.agent_dir = (args.agent_dir or agent_directory()).expanduser().resolve()
        args.sessions = (
            (args.sessions or args.agent_dir / "sessions").expanduser().resolve()
        )
        args.project = args.project.expanduser().resolve()
        if not args.project.is_dir():
            cli.error("project must be a directory")
        if not args.since:
            args.since = args.until - timedelta(days=14)
        if args.since >= args.until:
            cli.error("empty or reversed window")
        json.dump(audit(args), sys.stdout, separators=(",", ":"), allow_nan=False)
        print()
    except (OSError, EOFError, OverflowError) as exc:
        cli.error(f"cannot inspect local inputs: {type(exc).__name__}")
    except ValueError as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
