"""Compile an explicit OMP profile into a private, content-addressed snapshot."""

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import suite

_IGNORED = {
    ".git",
    "__pycache__",
    ".venv",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
}
_PRIVATE = {
    "auth",
    "credentials",
    "secrets",
    "models",
    "mcp",
}


def fingerprint(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


@dataclass(frozen=True)
class Snapshot:
    agent_dir: Path
    project: Path
    tools: tuple[str, ...] | None
    files: dict[str, str]
    skill: str | None

    @property
    def installed(self):
        return (
            self.skill is not None
            and f"agent/skills/{self.skill}/SKILL.md" in self.files
        )

    def skill_file(self, agent: Path) -> Path | None:
        return agent / "skills" / self.skill / "SKILL.md" if self.skill else None

    def manifest(self):
        return {"files": self.files, "tools": self.tools}


def _private(path):
    name = path.name.lower()
    return (
        name.startswith(".env")
        or (
            name.split(".")[0] in {"sessions", "memory", "memories"}
            and path.suffix not in {".py", ".ts", ".js"}
        )
        or name.split(".")[0] in _PRIVATE
        or name.endswith(
            (".db", ".pem", ".key", ".sqlite", ".sqlite3", ".jsonl", ".jsonl.gz")
        )
    )


def _copy(src, dst):
    if src.is_symlink() or _private(src):
        msg = f"private file or symlink in profile: {src}"
        raise ValueError(msg)
    if src.is_dir():
        dst.mkdir(parents=True, exist_ok=True)
        for entry in src.iterdir():
            if entry.name not in _IGNORED:
                _copy(entry, dst / entry.name)
    elif src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    else:
        msg = f"not a regular profile input: {src}"
        raise ValueError(msg)


def _tools(data):
    if "tools" not in data:
        return None
    tools = data["tools"]
    if (
        not isinstance(tools, list)
        or not all(isinstance(t, str) and re.fullmatch(r"[\w.-]+", t) for t in tools)
        or len(set(tools)) != len(tools)
    ):
        msg = "tools must be a list of unique built-in names"
        raise ValueError(msg)
    return tuple(sorted(tools))


def build(path: Path, root: Path, skill: str | None) -> Snapshot:
    data = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or data.keys() - {"files", "tools"}
        or not isinstance(data.get("files", {}), dict)
    ):
        msg = f"{path}: expected a profile with files and/or tools"
        raise ValueError(msg)
    tools = _tools(data)
    agent = root / "agent"
    project = root / "project"
    agent.mkdir(parents=True)
    project.mkdir()
    targets = set()
    for name, value in sorted(data.get("files", {}).items()):
        dest = Path(name)
        if (
            dest.parent == Path()
            or dest.parts[0] not in ("agent", "project")
            or ".." in dest.parts
            or any(
                _private(part) or part.name in _IGNORED
                for part in (dest, *dest.parents)
            )
            or not isinstance(value, str)
            or not value.strip()
        ):
            msg = f"unsafe profile mapping: {name!r}"
            raise ValueError(msg)
        if any(dest.is_relative_to(t) or t.is_relative_to(dest) for t in targets):
            msg = f"overlapping profile mapping: {name}"
            raise ValueError(msg)
        targets.add(dest)
        src = path.parent / value
        if root.resolve().is_relative_to(src.resolve()):
            msg = f"profile source includes its own snapshot: {src}"
            raise ValueError(msg)
        _copy(src, root / dest)
    files = {
        str(f.relative_to(root)): suite.tree_digest(f)
        for f in sorted(root.rglob("*"))
        if f.is_file()
    }
    return Snapshot(agent, project, tools, files, skill)


def directories(snapshot: Snapshot) -> list[str]:
    root = snapshot.agent_dir.parent
    return sorted(
        str(path.relative_to(root))
        for base in (snapshot.agent_dir, snapshot.project)
        for path in base.rglob("*")
        if path.is_dir()
    )


def difference(a, b):
    lines = []
    for key in sorted(a.files.keys() | b.files.keys()):
        if a.files.get(key) != b.files.get(key):
            sign = "+" if key not in a.files else "-" if key not in b.files else "~"
            lines.append(f"{sign} {key}")
    if a.tools != b.tools:
        lines.append(f"tools: {a.tools} -> {b.tools}")
    return lines


def pair(baseline, candidate, root, skill, *, calibration=False):
    a = build(baseline, root / "baseline", skill)
    b = build(candidate, root / "candidate", skill)
    if (a.tools is None) != (b.tools is None):
        msg = "set tools on both profiles or omit it on both to preserve integrations"
        raise ValueError(msg)
    identical = a.tools == b.tools and a.files == b.files
    if calibration and (not identical or directories(a) != directories(b)):
        msg = "A/A calibration requires identical profiles"
        raise ValueError(msg)
    if identical and not calibration:
        msg = "the two profiles are identical"
        raise ValueError(msg)
    if skill and not (a.installed or b.installed):
        msg = f"neither profile contains skills/{skill}/SKILL.md"
        raise ValueError(msg)
    return {"baseline": a, "candidate": b}
