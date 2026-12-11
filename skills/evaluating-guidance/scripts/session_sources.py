"""Project scope, transcript references, and review state."""

import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from functools import cache
from itertools import islice
from pathlib import Path
from typing import Self

CONTEXT_NAMES = (
    "AGENTS.md",
    "CLAUDE.md",
    "RULES.md",
    "WATCHDOG.md",
    "WATCHDOG.yml",
    "WATCHDOG.yaml",
)
GUIDANCE_GLOBS = (
    "rules/*.md",
    "rules/*.mdc",
    "commands/*.md",
    "agents/*.md",
)
GUIDANCE_PATH = re.compile(
    r"(?:^|/)(?:rules/[^/]+\.mdc?|(?:commands|agents)/[^/]+\.md)$"
)
URI = re.compile(r"^[a-z][a-z0-9+.-]*://")
SELECTOR = re.compile(r":(?=-?\d|raw\b|img\b)")
WORDS = re.compile(r"\w+")


def timestamp(value):
    if not isinstance(value, str):
        msg = f"invalid UTC time: {value}"
        raise argparse.ArgumentTypeError(msg)
    try:
        date = datetime.fromisoformat(value)
    except ValueError as exc:
        msg = f"invalid UTC time: {value}"
        raise argparse.ArgumentTypeError(msg) from exc
    return (
        date.astimezone(UTC).replace(tzinfo=None) if date.tzinfo else date
    ).isoformat(timespec="microseconds")


def agent_directory():
    return (
        Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".omp/agent")
        .expanduser()
        .absolute()
    )


def session_root(explicit=None):
    return (
        Path(
            explicit
            or os.environ.get("GUIDANCE_SESSIONS")
            or agent_directory() / "sessions"
        )
        .expanduser()
        .resolve()
    )


def project_roots(project):
    listing = subprocess.run(
        ["git", "-C", project, "worktree", "list", "--porcelain", "-z"],
        check=False,
        capture_output=True,
        text=True,
        env={**os.environ, "LC_ALL": "C"},
    )
    if listing.returncode:
        if listing.stderr.startswith("fatal: not a git repository (or "):
            return {project}
        msg = (
            f"git worktree list failed for {project} (exit {listing.returncode}): "
            f"{listing.stderr.strip()}"
        )
        raise ValueError(msg)
    return {
        project,
        *(
            Path(item[9:]).resolve()
            for item in listing.stdout.split("\0")
            if item.startswith("worktree ")
        ),
    }


def bucket_prefixes(path):
    def encode(parts):
        return re.sub(r"[/\\:]", "-", "/".join(parts))

    yield f"--{encode(path.parts[1:])}", "--"
    for base, prefix in (
        (Path.home().resolve(), "-"),
        (Path(tempfile.gettempdir()).resolve(), "-tmp"),
        (Path("/tmp"), "-tmp"),  # noqa: S108 - Historical omp bucket prefix, not a file to open.
    ):
        if path.is_relative_to(base):
            relative = encode(path.relative_to(base).parts)
            yield prefix.rstrip("-") + "-" + relative if relative else prefix, ""


def decode(raw):
    try:
        obj = json.loads(raw)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def open_journal(path):
    return (gzip.open if path.suffix == ".gz" else open)(path, "rb")


def header(path):
    with open_journal(path) as lines:
        for raw in islice(lines, 6):
            if (obj := decode(raw)) and obj.get("type") == "session":
                return obj
    return {}


def running_session():
    value = os.environ.get("PI_SESSION_FILE")
    return Path(value).expanduser().resolve().with_suffix("") if value else None


def is_running(path, running):
    return running is not None and path.resolve().with_suffix("") == running


def project_buckets(root, roots):
    prefixes = {pair for project in roots for pair in bucket_prefixes(project)}
    return [
        bucket
        for bucket in root.iterdir()
        if bucket.is_dir()
        and any(
            bucket.name == prefix + suffix
            or (
                bucket.name.startswith(
                    prefix if prefix in {"-", "--"} else prefix + "-"
                )
                and bucket.name.endswith(suffix)
            )
            for prefix, suffix in prefixes
        )
    ]


def journal_times(path):
    """The earliest and latest record times of a plain or gzipped journal."""
    earliest = latest = None
    with open_journal(path) as lines:
        for raw in lines:
            if (obj := decode(raw)) and isinstance(obj.get("timestamp"), str):
                stamp = timestamp(obj["timestamp"])
                earliest = stamp if earliest is None else min(earliest, stamp)
                latest = stamp if latest is None else max(latest, stamp)
    return earliest, latest


def archived(root, roots, since, until, excludes):
    """Sessions `omp gc --archive` moved beside the history root as .jsonl.gz, with
    their task transcripts, whose records reach into [since, until): the scan cannot
    read them, so they block."""
    archive = root.parent / "archive" / "sessions"
    if not archive.is_dir():
        return
    for bucket in project_buckets(archive, roots):
        for path in sorted(bucket.glob("*.jsonl.gz")):
            cwd = header(path).get("cwd")
            if excluded(path, archive, excludes) or (
                cwd and not any(Path(cwd).resolve().is_relative_to(p) for p in roots)
            ):
                continue
            children = (
                child
                for child in Path(str(path).removesuffix(".jsonl.gz")).rglob("*.jsonl*")
                if child.name.endswith((".jsonl", ".jsonl.gz"))
                and not child.name.startswith("__")
                and child.name != "changes.jsonl"
            )
            for journal in (path, *children):
                earliest, latest = journal_times(journal)
                # Without readable times a journal cannot show it lies outside the window.
                if earliest is None or (earliest < until and latest >= since):
                    yield path
                    break


def candidates(root, roots, since=None, until=None, *, use_mtime=True):
    """Narrow by bucket, arrival time and header before scanning payloads."""
    if not root.is_dir():
        return
    cutoff = (
        datetime.fromisoformat(since).replace(tzinfo=UTC).timestamp()
        if since and use_mtime
        else None
    )
    buckets = project_buckets(root, roots)
    for path in sorted(
        p
        for bucket in buckets
        for p in bucket.glob("*.jsonl")
        if not p.name.startswith("__")
    ):
        recent = cutoff is None or path.stat().st_mtime >= cutoff
        children = (
            []
            if since is None
            else sorted(
                child
                for child in path.with_suffix("").rglob("*.jsonl")
                if not child.name.startswith("__")
                and child.name != "changes.jsonl"
                and (cutoff is None or child.stat().st_mtime >= cutoff)
            )
        )
        if not (recent or children):
            continue
        head = header(path)
        cwd = head.get("cwd")
        if cwd and not any(
            Path(cwd).resolve().is_relative_to(project) for project in roots
        ):
            continue
        if until and (stamp := head.get("timestamp")) and timestamp(stamp) >= until:
            continue
        yield path, head, recent, children


def excluded(path, root, globs):
    return any(
        fnmatchcase(str(value), glob)
        for value in (path, path.relative_to(root), path.name)
        for glob in globs
    )


def fingerprint(raw):
    return hashlib.sha256(raw.rstrip(b"\r\n")).hexdigest()[:16]


@dataclass(slots=True, eq=False)
class Record:
    ref: dict
    data: dict
    ts: str
    parent: Self | None = None
    children: list = field(default_factory=list)
    enter: int = 0
    leave: int = 0
    turn: int = 0
    branch: str = "shared"

    @property
    def kind(self):
        return self.data["type"]

    @property
    def entry(self):
        return self.ref["entry"]

    @property
    def message(self):
        return self.data.get("message") or (
            self.data if self.kind == "custom_message" else {}
        )

    def ancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def includes(self, other):
        return self.enter <= other.enter < self.leave


def read_records(path):
    records, bad = [], []
    before = path.stat()
    with path.open("rb") as lines:
        for number, raw in enumerate(lines, 1):
            obj = decode(raw)
            if obj is None or not isinstance(obj.get("type"), str):
                bad.append(number)
                continue
            if stamp := obj.get("timestamp"):
                try:
                    stamp = timestamp(stamp)
                except argparse.ArgumentTypeError:
                    bad.append(number)
                    continue
            records.append(
                Record(
                    {
                        "file": str(path),
                        "line": number,
                        "entry": obj.get("id"),
                        "fp": fingerprint(raw),
                    },
                    obj,
                    stamp or "",
                )
            )
    after = path.stat()
    return (
        records,
        bad,
        (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size),
    )


def active_path(records, by_id):
    active = by_id.get(records[-1].data.get("activeLeafId", records[-1].entry))
    if active is None and records[-1].data.get("activeLeafId", True) is not None:
        active = next(
            (
                row
                for row in reversed(records)
                if row.entry in by_id
                and row.data.get("activeLeafId", row.entry) == row.entry
            ),
            None,
        )
    path = set()
    while active and active not in path:
        path.add(active)
        active = active.parent
    return path


def tree(records):
    """Compute ancestry intervals and stable branch/turn labels without copying paths."""
    by_id = {
        row.entry: row
        for row in records
        if row.kind not in {"session", "title"} and row.entry
    }
    roots, missing = [], []
    for row in records:
        parent_id = row.data.get("parentId")
        parent = by_id.get(parent_id)
        if parent is not None and parent is not row:
            parent.children.append(row)
            row.parent = parent
        else:
            if parent_id:
                missing.append(parent_id)
            roots.append(row)
    label_branches(roots, active_path(records, by_id))
    missing.extend(f"unreachable entry {row.entry}" for row in records if not row.enter)
    return missing


def label_branches(roots, path):
    index = 0
    turns = 0
    stack = [
        (node, False, "active" if node in path else "shared")
        for node in reversed(roots)
    ]
    while stack:
        row, finish, branch = stack.pop()
        if finish:
            row.leave = index + 1
            continue
        index += 1
        row.enter = index
        if (
            row.kind not in {"session", "title"}
            and row not in path
            and (branch == "active" or row.parent is None)
        ):
            branch = row.entry or str(row.ref["line"])
        row.branch = branch
        new_turn = (
            row.message.get("role") in {"user", "bashExecution"}
            or row.kind == "session_init"
            or row.message.get("customType") in {"skill-prompt", "irc:incoming"}
        )
        if (
            new_turn
            or row.parent is None
            or row.branch != row.parent.branch
            or row.kind in {"reset_boundary", "branch_summary"}
        ):
            turns += 1
            row.turn = turns
        else:
            row.turn = row.parent.turn
        primary = next((child for child in row.children if child in path), None)
        if primary is None:
            primary = next(
                (child for child in row.children if "activeLeafId" not in child.data),
                None,
            )
        stack.append((row, True, branch))
        stack.extend(
            (child, False, child.entry or str(child.ref["line"]))
            for child in reversed(row.children)
            if child is not primary
        )
        if primary is not None:
            stack.append((primary, False, branch))


def normalized_instruction(text):
    normalized = " ".join(WORDS.findall(text.casefold()))
    return hashlib.sha256(normalized.encode()).hexdigest()[:16] if normalized else ""


def blocks(message):
    content = message.get("content") or []
    return [{"type": "text", "text": content}] if isinstance(content, str) else content


def message_details(message):
    details = message.get("details")
    return details if isinstance(details, dict) else {}


def is_shaken(body):
    return body.startswith("[shaken ~") and " — recover: " in body


def eval_cell_output(message):
    return "\n".join(
        value
        for cell in message_details(message).get("cells") or ()
        if isinstance(value := cell.get("output"), str) and value
    )


def text_of(message):
    body = "\n".join(
        block["text"] for block in blocks(message) if block.get("type") == "text"
    )
    if not is_shaken(body):
        return body
    if message.get("toolName") == "eval" and (output := eval_cell_output(message)):
        return output
    display = message_details(message).get("displayContent")
    if isinstance(display, dict) and isinstance(retained := display.get("text"), str):
        return retained
    return f"[body unavailable] {body}"


def excerpt(text, limit=300):
    value = " ".join(text.split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def target_path(path):
    return SELECTOR.split(path, maxsplit=1)[0].split("?", 1)[0]


@cache
def skill_root(directory):
    # Explicitly loaded skills can live outside the standard skills directories.
    if (directory / "SKILL.md").is_file():
        return directory
    if directory != directory.parent:
        return skill_root(directory.parent)
    return None


def skill_key(path, root):
    relative = path.relative_to(root).as_posix()
    suffix = "" if relative == "SKILL.md" else f"/{relative}"
    return f"skill://{root.name}{suffix}"


def guidance_uri(path):
    scheme, name = path.split("://", 1)
    if scheme == "rule" and "/" not in name:
        return path
    if scheme == "skill":
        if not name:
            return path
        if "/" not in name or name.endswith(".md"):
            return path.removesuffix("/SKILL.md").removesuffix("/")
    return None


def guidance_key(path, cwd, identities):
    path = target_path(path)
    if URI.match(path):
        return guidance_uri(path)
    logical = Path(path).expanduser()
    conventional = logical.name in CONTEXT_NAMES or GUIDANCE_PATH.search(path)
    if not conventional and logical.suffix != ".md":
        return None
    target = (cwd / logical).resolve()
    if key := identities.get(str(target)):
        return key
    if conventional:
        return (
            f"rule://{logical.stem}" if logical.parent.name == "rules" else str(target)
        )
    if root := skill_root(target.parent):
        return skill_key(target, root)
    return None


def inventory(roots):
    found = {}
    for base in sorted(
        {agent_directory(), *roots, *(project / ".omp" for project in roots)}
    ):
        paths = (base / name for name in CONTEXT_NAMES)
        for path in (
            *paths,
            *(path for spec in GUIDANCE_GLOBS for path in base.glob(spec)),
        ):
            if path.is_file():
                relative = path.relative_to(base)
                if relative.parts[0] == "rules":
                    key = f"rule://{path.stem}"
                else:
                    key = str(path.resolve())
                found.setdefault(key, set()).add(str(path))
        for marker in (base / "skills").glob("*/SKILL.md"):
            if marker.is_file():
                root = marker.parent
                for path in root.rglob("*.md"):
                    if path.is_file():
                        found.setdefault(skill_key(path, root), set()).add(str(path))
    return {key: sorted(paths) for key, paths in sorted(found.items())}


def json_text(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"


def write_private(path, chunks):
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
        "w",
        encoding="utf-8",
    ) as stream:
        stream.writelines(chunks)


def checkpoint_path(project, root):
    default = (
        Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        / "omp-guidance-review"
    )
    directory = Path(os.environ.get("GUIDANCE_REVIEW_STATE") or default).expanduser()
    return directory / (
        hashlib.sha256(f"{project}\n{root}".encode()).hexdigest() + ".json"
    )


def checkpoint(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def save_checkpoint(path, obj):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".record-", delete=False
    ) as handle:
        temp = Path(handle.name)
        try:
            handle.write(json_text(obj))
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def coverage(records, known_types, known_custom):
    return {
        "unknown_types": dict(
            Counter(row.kind for row in records if row.kind not in known_types)
        ),
        "unknown_custom_types": dict(
            Counter(
                custom
                for row in records
                if (
                    custom := row.data.get("customType")
                    or row.message.get("customType")
                )
                and custom not in known_custom
            )
        ),
    }
