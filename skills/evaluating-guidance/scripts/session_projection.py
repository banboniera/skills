"""Per-file subjects for documented omp edit/write payloads."""

import json
import os
import re
import shutil
import subprocess
import sys
from fnmatch import fnmatchcase
from functools import cache
from pathlib import Path, PurePath

from session_sources import URI

HASHLINE = re.compile(r"^\[([^\]]+)\]\s*$")
ANCHOR = re.compile(r"#[0-9a-fA-F]{4}$")
PATCH = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+)$")


def payload_headers(payload):
    for raw in payload.split("\n"):
        line = raw.removesuffix("\r")
        if hit := HASHLINE.fullmatch(line):
            yield "hashline", ANCHOR.sub("", hit[1])
        elif hit := PATCH.fullmatch(line):
            yield "apply_patch", hit[2]


def call_paths(args):
    if isinstance(payload := args.get("input"), str) and (
        paths := dict.fromkeys(path.strip('"') for _, path in payload_headers(payload))
    ):
        return list(paths)
    if isinstance(path := args.get("path"), str) and path:
        if hit := HASHLINE.fullmatch(path):
            path = ANCHOR.sub("", hit[1]).strip('"')
        return [path]
    return []


def matcher_mode(tool, args):
    if tool == "write":
        return "write" if isinstance(args.get("content"), str) else None
    if isinstance(payload := args.get("input"), str):
        modes = {mode for mode, _ in payload_headers(payload)}
        return modes.pop() if len(modes) == 1 else None
    if isinstance(edits := args.get("edits"), list) and edits:
        if all(
            isinstance(edit, dict)
            and (isinstance(edit.get("diff"), str) or edit.get("op") == "delete")
            for edit in edits
        ):
            return "patch"
        if all(
            isinstance(edit, dict) and isinstance(edit.get("new_string"), str)
            for edit in edits
        ):
            return "replace"
    if isinstance(args.get("new_string"), str):
        return "replace"
    return None


def matcher_request(tool, args, cwd):
    if mode := matcher_mode(tool, args):
        return {"mode": mode, "args": args, "cwd": str(cwd)}
    return None


def native_projections(requests):
    if any(requests):
        home = Path(os.environ.get("BUN_INSTALL") or Path.home() / ".bun")
        source = home / "install/global/node_modules/@oh-my-pi/pi-coding-agent/src"
        if source.is_dir() and (bun := shutil.which("bun")):
            result = subprocess.run(
                [
                    bun,
                    "--no-install",
                    str(Path(__file__).with_name("session_matcher.ts")),
                    str(source),
                ],
                input=json.dumps(requests, ensure_ascii=False),
                capture_output=True,
                encoding="utf-8",
                timeout=15,
                check=False,
            )
            if result.returncode == 0:
                return json.loads(result.stdout)
            detail = result.stderr.strip().splitlines()[:1]
            reason = detail[0] if detail else f"Bun exited {result.returncode}"
        else:
            reason = "Bun or the local omp package was not found"
        print(
            f"Installed omp matcher unavailable: {reason}. Not approximating matcher subjects.",
            file=sys.stderr,
        )
    return [None] * len(requests)


def matches_glob(value, pattern):
    parts, globs = PurePath(value).parts, PurePath(pattern).parts

    @cache
    def match(i, j):
        if j == len(globs):
            return i == len(parts)
        if globs[j] == "**":
            return match(i, j + 1) or (i < len(parts) and match(i + 1, j))
        return (
            i < len(parts) and fnmatchcase(parts[i], globs[j]) and match(i + 1, j + 1)
        )

    return match(0, 0)


def case_path(path, cwd, roots, globs):
    if URI.match(path):
        return None
    absolute = (cwd / Path(path).expanduser()).resolve()
    relative = next(
        (
            str(absolute.relative_to(root))
            for root in roots
            if absolute.is_relative_to(root)
        ),
        None,
    )
    return next(
        (
            candidate
            for candidate in (relative, path, str(absolute))
            if candidate is not None
            and any(matches_glob(candidate, glob) for glob in globs)
        ),
        None,
    )
