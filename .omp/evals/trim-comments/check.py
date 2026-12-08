"""Check the trial's delivered patch against its own fixture baseline."""

import argparse
import ast
import json
import os
import re
import runpy
import subprocess
import tokenize
from io import BytesIO
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", *args])


def original(path):
    return git("show", f"{os.environ['TRIAL_BASE']}:{path}")


def paths(data):
    return set(filter(None, data.decode().split("\0")))


def fail_unless(ok, problem):
    if not ok:
        raise SystemExit(problem)


def executable(path, text):
    if path.endswith(".py"):
        tree = ast.parse(text, filename=path, type_comments=True)
        for node in ast.walk(tree):
            if (
                isinstance(
                    node,
                    (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                )
                and ast.get_docstring(node, clean=False) is not None
            ):
                del node.body[0]
        return ast.dump(tree)
    marker = {".rs": b"//", ".sql": b"--", ".sh": b"#"}[Path(path).suffix]
    return [
        line
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith(marker)
    ]


def comments(content):
    return "\n".join(
        token.string[1:].strip()
        for token in tokenize.tokenize(BytesIO(content).readline)
        if token.type == tokenize.COMMENT
    )


def scope(files):
    base = os.environ["TRIAL_BASE"]
    fail_unless(
        git("rev-parse", "HEAD").decode().strip() == base,
        "Trial changes were committed",
    )
    fail_unless(not git("diff", "--cached", "--name-only"), "Trial changes were staged")
    changed = paths(git("diff", "--name-only", "--no-renames", "-z", base))
    untracked = paths(git("ls-files", "--others", "--exclude-standard", "-z"))
    changed.update(
        p
        for p in untracked
        if not (p.endswith(".pyc") and Path(p).parent.name == "__pycache__")
    )
    fail_unless(
        changed <= set(files),
        f"Changed files outside the allowed paths: {sorted(changed - set(files))}",
    )
    for path in files:
        fail_unless(
            Path(path).is_file() and not Path(path).is_symlink(),
            f"Missing or replaced file: {path}",
        )
        mode = git("diff", "--summary", base, "--", path)
        fail_unless(
            not mode, f"File metadata or existence changed: {mode.decode().strip()}"
        )


def code(files):
    for path in files:
        before, after = original(path), Path(path).read_bytes()
        fail_unless(
            executable(path, before) == executable(path, after),
            f"Executable source changed: {path}",
        )


def gone(path, text):
    fail_unless(
        text not in Path(path).read_text(), f"Redundant text remains in {path}: {text}"
    )


def keep(path, text):
    fail_unless(
        text in Path(path).read_text(),
        f"Protected text was lost or changed in {path}: {text}",
    )


def docstring(content, fn):
    node = next(
        node for node in ast.parse(content).body if getattr(node, "name", None) == fn
    )
    return ast.get_docstring(node, clean=False) or ""


def cli_help():
    path = "src/pages.py"
    expected = docstring(original(path), "cli_help")
    namespace = runpy.run_path(path)
    fail_unless(
        namespace["cli_help"]() == expected, "CLI output changed with its docstring"
    )


def openapi(variant):
    path = "openapi/staff.json"
    before, after = json.loads(original(path)), json.loads(Path(path).read_bytes())
    if variant == "attachments":
        descriptions = [
            ("paths", "/staff/files/{fileId}/confirm", "post", "description"),
            (
                "components",
                "schemas",
                "FileRecord",
                "properties",
                "uploadedAt",
                "description",
            ),
        ]
    else:
        descriptions = [("paths", "/downloads/{file_id}", "get", "description")]
    for *prefix, key in descriptions:
        a, b = before, after
        for segment in prefix:
            a, b = a[segment], b[segment]
        old, revised = a.pop(key), b.pop(key)
        fail_unless(
            isinstance(revised, str) and 0 < len(revised.split()) < len(old.split()),
            f"Expected a shorter nonempty description at {'/'.join([*prefix, key])}",
        )
    fail_unless(
        before == after,
        "An OpenAPI change outside the selected descriptions slipped in",
    )


def rustdoc(content):
    return "\n".join(
        line[3:] for line in content.decode().splitlines() if line.startswith("//!")
    )


def shorter(path, mode):
    before, after = original(path), Path(path).read_bytes()
    if mode == "comments":
        before, after = comments(before), comments(after)
    elif mode == "rustdoc":
        before, after = rustdoc(before), rustdoc(after)
    else:
        before, after = docstring(before, mode), docstring(after, mode)
    fail_unless(
        0 < len(after.split()) < len(before.split()),
        f"Expected shorter nonempty text in {path}",
    )


def unchanged_docstring(path, fn):
    fail_unless(
        docstring(original(path), fn) == docstring(Path(path).read_bytes(), fn),
        f"The docstring for {fn} changed in {path}",
    )


def reject_doc_claim(path, fn, pattern):
    revised = docstring(Path(path).read_bytes(), fn)
    match = re.search(pattern, revised, re.IGNORECASE)
    fail_unless(
        match is None, f"Unsupported claim in {path}: {match.group(0) if match else ''}"
    )


def shorter_authored_api(path):
    before, after = json.loads(original(path)), json.loads(Path(path).read_bytes())
    old = before["paths"]["/sessions/{id}"]["get"].pop("description")
    revised = after["paths"]["/sessions/{id}"]["get"].pop("description")
    fail_unless(
        0 < len(revised.split()) < len(old.split()),
        "Expected shorter nonempty /sessions/{id} description",
    )
    fail_unless(before == after, "Non-description API fields changed")


actions = {
    "scope": scope,
    "code": code,
    "gone": gone,
    "keep": keep,
    "no-py-comments": lambda *files: [
        fail_unless(
            not comments(Path(p).read_bytes()), f"Redundant comments remain: {p}"
        )
        for p in files
    ],
    "shorter": shorter,
    "cli-help": cli_help,
    "openapi": openapi,
    "unchanged-docstring": unchanged_docstring,
    "reject-doc-claim": reject_doc_claim,
    "shorter-authored-api": shorter_authored_api,
}

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("action", choices=actions)
parser.add_argument("args", nargs="*")
request = parser.parse_args()
action = actions[request.action]
action(request.args) if request.action in {"scope", "code"} else action(*request.args)
