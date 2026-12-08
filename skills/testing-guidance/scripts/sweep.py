#!/usr/bin/env python3
"""Find eval cases that may still encode a reversed policy or fact, without editing them."""

from __future__ import annotations

import argparse
import bisect
import json
import re
from functools import cache
from pathlib import Path

from common import EVAL_SET_PATH
from evalfile import is_batch_path

CASE_GROUPS = ("evals", "triggers", "rule_cases")
DEV_ACTION = "Rewrite affected dev cases, fixtures and checks together as a new plan."
BATCH_ACTION = "Report to the user; never edit the batch. The user decides whether to drop the case or retire the batch."


def manifests(root):
    folder = root / ".omp/evals"
    paths = (
        {
            path
            for path in folder.rglob("*.json")
            if ".git" not in path.relative_to(folder).parts
        }
        if folder.is_dir()
        else set()
    )
    for path in sorted(paths):
        if not path.resolve().is_relative_to(root) or not path.is_file():
            continue
        required = path.name == "evals.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as error:
            if required:
                msg = f"{path}: {error}"
                raise ValueError(msg) from error
            continue
        if not isinstance(data, dict) or not any(key in data for key in CASE_GROUPS):
            continue
        yield path, data


def batch_status(path, data):
    if is_batch_path(path) or data.get("heldout") is True:
        return "held-out spent" if data.get("spent") is True else "held-out unspent"
    return "dev"


def case_texts(case, setup, label):
    """Each text the patterns search, by where it sits in the case. A field holding
    something other than an eval set's text there is a ValueError naming `label`."""
    texts = [
        (key, case[key])
        for key in ("prompt", "baseline_prompt", "query", "snippet")
        if key in case
    ]
    for key in ("prior_prompts", "expectations"):
        items = case.get(key, [])
        if not isinstance(items, list) or not all(isinstance(t, str) for t in items):
            msg = f"{label}: {key} must be a list of strings"
            raise ValueError(msg)
        texts += [(f"{key}[{i}]", text) for i, text in enumerate(items)]
    if setup:
        texts.append(("setup", setup))
    checks = case.get("checks", [])
    if not isinstance(checks, list) or not all(isinstance(c, dict) for c in checks):
        msg = f"{label}: checks must be a list of objects"
        raise ValueError(msg)
    texts += [(f"checks[{i}].run", check.get("run")) for i, check in enumerate(checks)]
    if bad := [key for key, text in texts if not isinstance(text, str)]:
        msg = f"{label}: {', '.join(bad)} must be a string"
        raise ValueError(msg)
    return texts


def fixture_files(fixture):
    def fail(error):
        raise error

    for directory, dirs, files in fixture.walk(on_error=fail):
        if ".git" in dirs:
            dirs.remove(".git")
        for name in files:
            if name != ".git":
                yield directory / name


def case_files(root, directory, fixture, commands):
    files = {
        directory / relative
        for command in commands
        for relative in EVAL_SET_PATH.findall(command)
    }
    if fixture:
        source = directory / fixture
        if source.resolve().is_relative_to(root) and source.is_dir():
            files.update(fixture_files(source))
    return files


def file_locations(path, patterns):
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return ()  # not a UTF-8 text file
    if "\0" in text:
        return ()
    offsets = {
        match.start() for pattern in patterns for match in pattern.finditer(text)
    }
    if not offsets:
        return ()
    starts = [match.end() for match in re.finditer("\n", text)]
    return sorted({bisect.bisect_right(starts, offset) + 1 for offset in offsets})


def sweep(root, patterns):
    @cache
    def matching_lines(path):
        return file_locations(path, patterns)

    for path, data in manifests(root):
        status = batch_status(path, data)
        for group in CASE_GROUPS:
            cases = data.get(group, [])
            if not isinstance(cases, list) or not all(
                isinstance(case, dict) for case in cases
            ):
                msg = f"{path}: {group} must be a list of objects"
                raise ValueError(msg)
            for i, case in enumerate(cases):
                case_id = case.get("id", f"{group}[{i}]")
                label = f"{path}: {case_id}"
                setup = case.get("setup", data.get("setup"))
                texts = case_texts(case, setup, label)
                where = [
                    key
                    for key, text in texts
                    if any(pattern.search(text) for pattern in patterns)
                ]
                commands = [
                    text
                    for key, text in texts
                    if key == "setup" or key.startswith("checks[")
                ]
                fixture = (
                    case.get("fixture", data.get("fixture"))
                    if not case.get("repo", data.get("repo"))
                    else None
                )
                if fixture is not None and not isinstance(fixture, str):
                    msg = f"{label}: fixture must be a string"
                    raise ValueError(msg)
                for source in sorted(case_files(root, path.parent, fixture, commands)):
                    resolved = source.resolve()
                    if resolved.is_relative_to(root) and resolved.is_file():
                        name = (
                            source.absolute().relative_to(root)
                            if ".." not in source.parts
                            else resolved.relative_to(root)
                        )
                        where.extend(
                            f"{name}:{line}" for line in matching_lines(resolved)
                        )
                if where:
                    yield {
                        "eval_file": path.relative_to(root).as_posix(),
                        "case_id": case_id,
                        "status": status,
                        "where": list(dict.fromkeys(where)),
                        "action": DEV_ACTION if status == "dev" else BATCH_ACTION,
                    }


def old_pattern(value):
    if not value:
        msg = "provide a nonempty phrase or regular expression"
        raise argparse.ArgumentTypeError(msg)
    try:
        return re.compile(value, re.IGNORECASE | re.MULTILINE)
    except re.error as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        required=True,
        help="project containing .omp/evals/",
    )
    parser.add_argument(
        "--old",
        type=old_pattern,
        action="append",
        required=True,
        help="case-insensitive regular expression (repeat for alternatives; escape regex metacharacters in literal phrases)",
    )
    parser.add_argument(
        "--new", help="replacement policy or fact, shown for context only"
    )
    parser.add_argument("--json", action="store_true", help="emit a JSON report")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        parser.error(f"not a directory: {root}")
    try:
        matches = list(sweep(root, args.old))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.json:
        print(json.dumps({"new": args.new, "matches": matches}, indent=2))
    else:
        if args.new is not None:
            print(f"New policy or fact: {args.new}")
        for hit in matches:
            print(f"{hit['eval_file']} — {hit['case_id']} ({hit['status']})")
            print(f"  Where: {', '.join(hit['where'])}")
            print(f"  Action: {hit['action']}")
        if not matches:
            print("No matches.")
    return int(bool(matches))


if __name__ == "__main__":
    raise SystemExit(main())
