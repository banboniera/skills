"""Materialize the guidance visible to each arm without copying the live profile."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

import observe
import suite

_FILES = {
    "RULES.md",
    "AGENTS.md",
    "CLAUDE.md",
    "WATCHDOG.md",
    "WATCHDOG.yml",
    "config.yml",
}
_GROUPS = {"agents", "commands", "rules", "skills", "extensions"}
_PRIVATE = {
    ".git",
    "sessions",
    "memory",
    "memories",
    "credentials",
    "auth",
    "mcp.json",
    "models.yml",
    "models.yaml",
    "models.json",
}
_CONTEXT = {"RULES.md", "AGENTS.md", "CLAUDE.md", "WATCHDOG.md"}


@dataclass(frozen=True)
class Entry:
    slot: Path
    source: Path
    repo: Path


@dataclass(frozen=True)
class Built:
    agent_dir: Path
    unit: observe.Unit | None
    digest: str
    target_digest: str | None
    context: Path | None = None
    install_at: Path | None = None

    @property
    def installed(self):
        return self.target_digest is not None

    def trial_unit(self, agent: Path, work: Path) -> observe.Unit | None:
        if self.unit is None:
            return None
        files = tuple(
            agent / path.relative_to(self.agent_dir)
            for path in self.unit.files
            if path.is_relative_to(self.agent_dir)
        )
        if self.install_at is not None:
            files = (*files, work / self.install_at)
        return observe.Unit(self.unit.kind, self.unit.name, files)


def host_dir() -> Path:
    return Path(
        os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".omp/agent"
    ).resolve()


def _private(name: str) -> bool:
    name = name.lower()
    return (
        name in _PRIVATE
        or name.startswith((".env", "auth.", "credentials.", "secrets."))
        or bool(re.search(r"\.(?:db|sqlite3?|pem|key)(?:$|[-.])", name))
    )


def _blocked(path: Path) -> bool:
    return any(map(_private, path.parts))


def mirror(repo: Path, agent_dir: Path) -> list[Entry]:
    repo = repo.resolve()
    entries = []
    for child in sorted(agent_dir.iterdir()) if agent_dir.is_dir() else ():
        real = child.resolve()
        if child.name in _FILES and real.is_file():
            entries.append(Entry(Path(child.name), real, repo))
        elif child.name in _GROUPS and real.is_dir():
            if real.is_relative_to(repo):
                entries.append(Entry(Path(child.name), real, repo))
            else:
                entries.extend(
                    Entry(Path(child.name, item.name), item.resolve(), repo)
                    for item in sorted(real.iterdir())
                    if not _private(item.name)
                )
    return entries


def _relative(path: str) -> Path:
    result = Path(path)
    if (
        result.is_absolute()
        or not result.parts
        or ".." in result.parts
        or _blocked(result)
    ):
        msg = f"not a safe relative guidance path: {path}"
        raise ValueError(msg)
    return result


def _target(repo: Path, target: str) -> Path:
    path = repo / _relative(target)
    if path.name == "SKILL.md":
        path = path.parent
    path = path.resolve()
    if not path.is_relative_to(repo) or _blocked(path.relative_to(repo)):
        msg = f"guidance target is outside the repo or private: {target}"
        raise ValueError(msg)
    return path


def target_digest(repo: Path, target: str) -> str:
    path = _target(repo, target)
    with tempfile.TemporaryDirectory(prefix="omp-target-") as temp:
        copy = Path(temp) / path.name
        _copy(path, copy, _CopyTree(repo, repo))
        if not copy.exists():
            msg = f"guidance target does not exist: {target}"
            raise ValueError(msg)
        return suite.tree_digest(copy)


def _slots(path: Path, entries: list[Entry]) -> tuple[Path, ...]:
    slots = set()
    for entry in entries:
        if path.is_relative_to(entry.source):
            slots.add(entry.slot / path.relative_to(entry.source))
        if len(entry.slot.parts) == 1 and entry.slot.name in _GROUPS:
            slots.update(
                entry.slot / child.name
                for child in entry.source.iterdir()
                if child.is_symlink() and child.resolve() == path
            )
    return tuple(sorted(slots))


def _unit(slot: Path, file: Path) -> observe.Unit | None:
    match slot.parts:
        case ("skills", name):
            skill_file = file / "SKILL.md"
            return observe.Unit(
                "skill",
                suite.frontmatter(skill_file).get("name") or name,
                (skill_file,),
            )
        case ("rules" | "agents" | "commands" as group, name) if name.endswith(".md"):
            kind = group[:-1]
            if kind == "rule":
                fields = suite.frontmatter(file)
                if not any(
                    k in fields and fields[k] not in {"[]", "null", "~"}
                    for k in ("condition", "astCondition", "ttsr_trigger")
                ):
                    kind = "rulebook"
            return observe.Unit(kind, slot.stem, (file,))
        case (name,) if name in _CONTEXT:
            return observe.Unit("context", name, (file,))
        case _:
            return None


def _layout(
    path: Path, slots: tuple[Path, ...], install_at: str | None
) -> observe.Unit:
    if install_at is not None:
        location = _relative(install_at)
        return observe.Unit("context", location.name, (path,))
    if units := [unit for slot in slots if (unit := _unit(slot, path)) is not None]:
        first = units[0]
        if any((unit.kind, unit.name) != (first.kind, first.name) for unit in units):
            msg = f"target maps to multiple guidance names: {path}"
            raise ValueError(msg)
        return first
    msg = f"{path} is not a guidance unit in the agent mirror; a project context file needs install_at"
    raise ValueError(msg)


def unit_for(target: str, entries: list[Entry], install_at: str | None) -> observe.Unit:
    repo = entries[0].repo if entries else Path.cwd().resolve()
    path = _target(repo, target)
    return _layout(path, _slots(path, entries), install_at)


def revision(repo: Path, value: str) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{value}^{{commit}}"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if result.returncode:
        msg = f"not a git commit: {value!r}"
        raise ValueError(msg)
    return result.stdout.strip()


def _archive(repo: Path, rev: str, dest: Path):
    with tempfile.TemporaryFile() as output:
        subprocess.run(
            ["git", "archive", "--format=tar", revision(repo, rev)],
            cwd=repo,
            stdout=output,
            check=True,
            timeout=60,
        )
        output.seek(0)
        with tarfile.open(fileobj=output) as archive:
            archive.extractall(dest, filter="data")


@dataclass(frozen=True)
class _CopyTree:
    repo: Path
    tree: Path
    omit: Path | None = None

    def resolve(self, src: Path) -> Path:
        real = src.resolve()
        if real.is_relative_to(self.repo):
            return (self.tree / real.relative_to(self.repo)).resolve()
        if (
            src.is_relative_to(self.tree)
            and self.tree != self.repo
            and not real.is_relative_to(self.tree)
        ):
            msg = f"archived guidance link escapes the archived tree: {src}"
            raise ValueError(msg)
        return real


def _copy(src: Path, dest: Path, view: _CopyTree, parents: tuple[Path, ...] = ()):
    real = view.resolve(src)
    if (
        _blocked(real)
        or (view.omit is not None and real.is_relative_to(view.omit))
        or not real.exists()
    ):
        return
    if real.is_dir():
        if real in parents:
            msg = f"cyclic guidance link: {src}"
            raise ValueError(msg)
        dest.mkdir(parents=True, exist_ok=True)
        for child in sorted(real.iterdir()):
            if not _private(child.name):
                _copy(child, dest / child.name, view, (*parents, real))
        shutil.copystat(real, dest)
    elif real.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(real, dest)
    else:
        msg = f"unsupported guidance file: {real}"
        raise ValueError(msg)


@dataclass(frozen=True)
class Target:
    path: str
    install_at: str | None = None


@dataclass(frozen=True)
class _Location:
    path: Path
    slots: tuple[Path, ...]
    unit: observe.Unit
    install_at: Path | None


def _materialize(
    agent: Path, entries: list[Entry], target: _Location, view: _CopyTree
) -> Built:
    agent.mkdir(parents=True)
    for entry in entries:
        _copy(entry.source, agent / entry.slot, view)
    context = None
    files = []
    if (
        target.unit.kind == "context"
        and target.install_at is not None
        and view.omit is None
    ):
        dest = agent.parent / "context" / target.path.name
        _copy(target.path, dest, view)
        if dest.is_file():
            context = dest
    for slot in target.slots:
        if unit := _unit(slot, agent / slot):
            files.extend(unit.files)
    first = next((path for path in files if path.is_file()), None)
    source = context or first
    if source and target.unit.kind == "skill":
        source = source.parent
    if first is not None:
        current = _unit(target.slots[0], agent / target.slots[0]) or target.unit
    else:
        current = target.unit
    return Built(
        agent,
        observe.Unit(current.kind, current.name, tuple(files)),
        suite.tree_digest(agent if context is None else agent.parent),
        suite.tree_digest(source) if source else None,
        context,
        target.install_at,
    )


def build(
    arm: str, repo: Path, entries: list[Entry], target: str | Target, dest: Path
) -> Built:
    repo = repo.resolve()
    target = Target(target) if isinstance(target, str) else target
    path = _target(repo, target.path)
    slots = _slots(path, entries)
    location = _relative(target.install_at) if target.install_at is not None else None
    mapping = _Location(path, slots, _layout(path, slots, target.install_at), location)
    # Each destination has room for a pinned project context beside the agent dir.
    agent = dest / "agent"
    if arm in {"with", "without"}:
        result = _materialize(
            agent,
            entries,
            mapping,
            _CopyTree(repo, repo, path if arm == "without" else None),
        )
        if arm == "with" and not result.installed:
            msg = f"the with arm did not install {target.path}"
            raise ValueError(msg)
        return result
    if arm.startswith("old="):
        with tempfile.TemporaryDirectory(prefix="omp-archive-") as temp:
            tree = Path(temp)
            _archive(repo, arm.removeprefix("old="), tree)
            return _materialize(agent, entries, mapping, _CopyTree(repo, tree))
    msg = f"unknown arm {arm!r}; use with, without, or old=<rev>"
    raise ValueError(msg)


def overlay(*, read_only: bool) -> dict:
    settings = {
        "memory": {"backend": "off"},
        "retry": {"modelFallback": False, "usageAwareFallback": False},
        "computer": {"enabled": False},
        "lsp": {"enabled": False},
        "advisor": {"enabled": False},
        "archive": {"enabled": False},
        "tier": dict.fromkeys(
            ("openai", "anthropic", "devin", "google", "subagent", "advisor"), "none"
        ),
        "task": {"agentServiceTierOverrides": {}, "agentCacheRetentionOverrides": {}},
        "providers": {"cacheRetention": "short"},
    }
    if read_only:
        settings["dev"] = {"autoqa": False}
        settings["compaction"] = {"experimentalContextManagement": False}
        # omp's auto mode can omit find without a native judge. The probe
        # roster is fixed across all arms, independent of judge availability.
        settings["find"] = {"enabled": "on"}
    return settings
