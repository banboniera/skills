"""Identify, inspect and install the guidance an arm sees."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import common
from common import CACHE_DIRS, git, nonempty

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any


# Where the user's projects keep project skills; omp loads each from the session's directory.
PROJECT_SKILL_DIRS = (
    Path(".omp/skills"),
    Path(".agents/skills"),
    Path(".claude/skills"),
)
FRONTMATTER_NAME = re.compile(
    r"\A---\n(?:.*\n)*?name:\s*['\"]?([\w.-]+)['\"]?\s*\n(?:.*\n)*?---", re.MULTILINE
)
PLAIN_SCALAR_LINE = re.compile(r"^(\s*[A-Za-z_][\w-]*:\s+)(\S.*?)(\s*)$", re.ASCII)
FLOW_OR_EXPLICIT_START = frozenset("\"'[{|>!&*#")
FALLBACK_LINE = re.compile(r"^([\w-]+):\s*(.*)$", re.ASCII)
LEADING_HTML_COMMENTS = re.compile(r"(?:\s*<!--[\s\S]*?-->)+")
LOAD = re.compile(r"(skill|rule)://([^/:?#\s\"']+)")
CONTEXT_NAMES = frozenset({"AGENTS.md", "CLAUDE.md", "RULES.md", "WATCHDOG.md"})


HINT_LIMIT = 100
MIN_HINT_SENTENCE = 40


def context_name(path: Path) -> str | None:
    if (
        path.name in CONTEXT_NAMES
        and path.parent.name not in ("rules", "commands")
        and not (path / "SKILL.md").is_file()
    ):
        return path.name
    return None


def target_path(text: str) -> Path:
    """--target as every subcommand sees it: a skill's SKILL.md names its directory."""
    path = Path(text)
    if context_name(path):
        return (
            path  # relative to the eval's fixture or repository, not the invocation cwd
        )
    absolute = path.absolute()
    return absolute.parent if absolute.name == "SKILL.md" else absolute


def target_kind(path: Path) -> tuple[str, str]:
    """The kind and name of a skill directory, listed guidance file or project context file."""
    if (path / "SKILL.md").is_file():
        match = FRONTMATTER_NAME.match((path / "SKILL.md").read_text())
        return "skill", match.group(1) if match else path.name
    if path.suffix == ".md" and path.parent.name in ("rules", "commands"):
        return ("rule" if path.parent.name == "rules" else "command"), path.stem
    if name := context_name(path):
        return "context", name
    sys.exit(
        f"{path}: not a skill directory, rules/*.md, commands/*.md or a project context file "
        "(AGENTS.md, CLAUDE.md, RULES.md, WATCHDOG.md)"
    )


def frontmatter(text: str) -> str:
    """The frontmatter block as omp finds it (pi-utils frontmatter.ts parseFrontmatter): with
    CRLF read as LF and HTML comments before an opening `---` skipped, from that `---` to the
    first later line starting with `---` (`indexOf("\\n---", 3)`); "" when the file does not
    start with it or never closes it."""
    text = re.sub(r"\r\n?", "\n", text)
    if (lead := LEADING_HTML_COMMENTS.match(text)) and re.match(
        r"\s*---", text[lead.end() :]
    ):
        text = text[lead.end() :].lstrip()
    if not text.startswith("---"):
        return ""
    end = text.find("\n---", 3)
    return "" if end == -1 else text[:end]


def frontmatter_fields(front: str) -> dict:
    """Frontmatter values as omp reads them (pi-utils frontmatter.ts parseFrontmatter, Bun.YAML):
    HTML comments removed, YAML 1.2 with tabs as spaces, retried with ambiguous `key: a: b`
    values quoted, else each `key: value` line on its own; kebab-case keys in camelCase."""
    import yaml  # noqa: PLC0415 - only frontmatter needs PyYAML

    metadata = re.sub(r"<!--[\s\S]*?-->", "", front[4:])
    data = None
    for text in (metadata, quote_ambiguous_scalars(metadata)):
        if text is None:
            continue
        try:
            data = yaml12(text.replace("\t", "  "))
        except yaml.YAMLError:  # omp falls through to its next repair, as here
            continue
        data = data if isinstance(data, dict) else {}
        break
    if data is None:
        data = dict(
            map(
                line_field, filter(None, map(FALLBACK_LINE.match, metadata.split("\n")))
            )
        )
    return {
        re.sub(r"-([a-z])", lambda m: m[1].upper(), str(k)) if "-" in str(k) else k: v
        for k, v in data.items()
    }


def yaml12(text: str) -> object:
    """One YAML document read as omp's parser (Bun.YAML, YAML 1.2) reads it: only
    true/false are booleans (not yes/no/on/off), dates stay strings, and `?` inside a plain
    scalar of a flow collection is text (`{question: Is it bad?}`)."""
    loader = yaml12_loader()(text)
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()


@functools.cache
def yaml12_loader() -> type:
    import yaml  # noqa: PLC0415 - only frontmatter needs PyYAML

    class Loader(yaml.SafeLoader):
        in_plain_scalar = False

        def scan_plain(self) -> object:
            self.in_plain_scalar = True
            try:
                return super().scan_plain()
            finally:
                self.in_plain_scalar = False

        def peek(self, index: int = 0) -> str:
            # PyYAML (YAML 1.1) ends a flow plain scalar at `?`; YAML 1.2 does not. Inside
            # scan_plain, peek only decides where the scalar ends: the text comes from prefix().
            ch = super().peek(index)
            return "x" if ch == "?" and self.in_plain_scalar else ch

    # YAML 1.1 scalars that omp's parser (Bun.YAML, 1.2 core schema) does not have.
    dropped = {
        f"tag:yaml.org,2002:{kind}"
        for kind in ("bool", "int", "float", "timestamp", "merge", "value")
    }
    Loader.yaml_implicit_resolvers = {
        first: [(tag, rx) for tag, rx in resolvers if tag not in dropped]
        for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }
    for tag, pattern, first in (
        ("bool", r"true|True|TRUE|false|False|FALSE", "tTfF"),
        ("int", r"[-+]?(?:[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)", "-+0123456789"),
        (
            "float",
            (
                r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
                r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)"
            ),
            "-+.0123456789",
        ),
    ):
        Loader.add_implicit_resolver(
            f"tag:yaml.org,2002:{tag}", re.compile(f"^(?:{pattern})$"), list(first)
        )
    Loader.add_constructor("tag:yaml.org,2002:int", construct_core_int)
    return Loader


def construct_core_int(loader: object, node: object) -> int:
    """A YAML 1.2 core int as Bun.YAML reads it: signed decimal (a leading 0 is not octal),
    signed 0o octal or 0x hex."""
    value = loader.construct_scalar(node)
    sign, digits = (-1 if value[0] == "-" else 1), value.lstrip("+-")
    if (base := {"0o": 8, "0x": 16}.get(digits[:2])) is not None:
        return sign * int(digits[2:], base)
    return sign * int(digits)


def quote_ambiguous_scalars(metadata: str) -> str | None:
    """omp's repair for plain values holding `: `; None when no line needs it."""
    lines = metadata.split("\n")
    for i, line in enumerate(lines):
        match = PLAIN_SCALAR_LINE.match(line)
        value = match[2].rstrip() if match else ""
        if ": " in value and value[0] not in FLOW_OR_EXPLICIT_START:
            lines[i] = match[1] + json.dumps(value, ensure_ascii=False) + match[3]
    return "\n".join(lines) if lines != metadata.split("\n") else None


def line_field(match: re.Match[str]) -> tuple[str, object]:
    """omp's last resort: a scalar or list value parsed on its own, anything else the raw text."""
    import yaml  # noqa: PLC0415 - only frontmatter needs PyYAML

    raw = match[2].strip()
    try:
        parsed = yaml12(raw) if raw else None
    except yaml.YAMLError:  # omp keeps the raw text of a value it cannot parse
        parsed = None
    return match[1], raw if parsed is None or isinstance(parsed, dict) else parsed


def rule_tokens(value: object) -> list[str]:
    """omp's normalizeRuleField: a nonempty string, or the nonempty strings of a list."""
    items = (
        [value] if isinstance(value, str) else value if isinstance(value, list) else []
    )
    return [s.strip() for s in items if isinstance(s, str) and s.strip()]


def triggered(fields: dict) -> bool:
    """A rule with a condition, astCondition or question (pi-coding-agent capability/rule.ts
    parseRuleConditionAndScope): injected on a match, never listed or read."""
    condition = next(
        (
            fields[key]
            for key in ("condition", "ttsr_trigger", "ttsrTrigger")
            if fields.get(key) is not None
        ),
        None,
    )
    question = fields.get("question")
    return bool(
        rule_tokens(condition)
        or rule_tokens(fields.get("astCondition"))
        or (isinstance(question, str) and question.strip())
    )


def is_triggered_rule(rule: Path) -> bool:
    return triggered(frontmatter_fields(frontmatter(rule.read_text())))


def hidden_skill(fields: dict) -> bool:
    return fields.get("hide") is True or fields.get("disableModelInvocation") is True


def unlisted(kind: str, target: Path) -> str | None:
    """Why the agent can never choose the target, as installed from `target`, from a listing; None when it is listed."""
    front = frontmatter(
        (target / "SKILL.md" if kind == "skill" else target).read_text()
    )
    fields = frontmatter_fields(front)
    if kind == "skill":
        return (
            "a skill with disable-model-invocation or hide is not listed to the model; "
            "it is reached by /skill: or skill://"
            if hidden_skill(fields)
            else None
        )
    if triggered(fields):
        return "a triggered rule is injected on a match, not chosen by the agent: test it with `rules`"
    if fields.get("alwaysApply") is True:
        return "a rule with alwaysApply: true is always in the prompt, never chosen from a listing"
    if not nonempty(fields.get("description")):
        return "a rule without a description is not listed to the model"
    return None


def arm_source(
    arm: str,
    target: Path,
    arms_dir: Path,
    *,
    context: bool = False,
    commit: str | None = None,
) -> Path | None:
    """A frozen copy of the guidance an arm installs, or None for `without`."""
    if arm == "without":
        return None
    # A context source's lexical path selects both its git blob and its install location.
    real = target if context else target.resolve()
    if arm == "with":
        dest = arms_dir / "with" / real.name
        shutil.rmtree(dest.parent, ignore_errors=True)
        dest.parent.mkdir(parents=True)
        if real.is_dir():
            shutil.copytree(
                real, dest, symlinks=True, ignore=shutil.ignore_patterns(*CACHE_DIRS)
            )
        else:
            shutil.copy(real, dest)
        return dest
    if arm.startswith("old="):
        rev, _, other = arm[4:].partition(":")
        rev = commit or rev  # the commit the approved plan pinned
        top = Path(
            git(
                real.parent if real.is_file() else real, "rev-parse", "--show-toplevel"
            ).strip()
        )
        rel = Path(other) if other else real.relative_to(top)
        if context and (rel.is_absolute() or ".." in rel.parts or ".git" in rel.parts):
            sys.exit(f"{arm}: the old context path must stay inside its repository")
        dest = old_arm_dir(arms_dir, arm[4:])
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        archive = subprocess.run(
            ["git", "-C", str(top), "archive", rev, str(rel)],
            capture_output=True,
            check=False,
        )
        if archive.returncode != 0:
            sys.exit(f"{rel} is not in {rev}: {archive.stderr.decode().strip()}")
        subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, check=True)
        source = dest / rel
        if context and (source.is_symlink() or not source.is_file()):
            sys.exit(f"{arm}: {rel} must be a regular context file at {rev}")
        if other and source.is_dir() != real.is_dir():
            sys.exit(
                f"{arm}: {rel} and the target must both be files or both directories"
            )
        return source
    sys.exit(
        f"unknown arm {arm!r}: use with, without, old=<git-rev> or old=<git-rev>:<path>"
    )


def valid_arm(arm: str) -> bool:
    return arm in ("with", "without") or (
        arm.startswith("old=") and bool(arm[4:].partition(":")[0])
    )


def resolve_arm(arm: str, target: Path) -> dict:
    """An arm with the commit its old=<rev> names now (None for with and without), as an
    approved plan pins it."""
    if not arm.startswith("old="):
        return {"label": arm, "commit": None}
    rev = arm[4:].partition(":")[0]
    real = target.resolve()
    where = real.parent if real.is_file() else real
    res = subprocess.run(
        [
            "git",
            "-C",
            str(where),
            "rev-parse",
            "--verify",
            "--quiet",
            f"{rev}^{{commit}}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        sys.exit(f"{arm}: {rev} is not a commit in {where}")
    return {"label": arm, "commit": res.stdout.strip()}


def arm_key(arm: str, sep: str, keep: str = r"\w.-") -> str:
    """A filesystem- or metric-safe name for an arm label; a label with `/` or `:` (a path
    or revision) also gets a digest of the full label, so `a_b`, `a/b` and `a:b` stay apart."""
    key = re.sub(rf"[^{keep}]", sep, arm)
    if re.search(r"[/:]", arm):
        key += sep + hashlib.sha256(arm.encode()).hexdigest()[:8]
    return key


def old_arm_dir(arms_dir: Path, rev: str) -> Path:
    return arms_dir / f"old-{arm_key(rev, '_')}"


def frozen_arm_source(arms_dir: Path, target: Path, arm: str) -> Path | None:
    if arm == "without":
        return None
    if arm == "with":
        source = arms_dir / "with" / target.name
        if source.exists():
            return source
    elif arm.startswith("old="):
        other = arm[4:].partition(":")[2]
        root = old_arm_dir(arms_dir, arm[4:])
        if other and (source := root / other).exists():
            return source
        # git archive kept the path relative to its repository, not its absolute path.
        for i in range(1, len(target.parts)):
            source = root.joinpath(*target.parts[i:])
            if source.exists():
                return source
    msg = f"cannot find the frozen {arm} arm for {target}"
    raise ValueError(msg)


@dataclass(frozen=True)
class Arm:
    kind: str
    name: str
    source: Path | None
    hide_skills: Sequence[str] = ()
    hide_rules: tuple[str, ...] = ()
    # A project skill directory or context file relative to the trial copy.
    project: Path | None = None


def repository_root(path: Path) -> Path | None:
    """The top of the git working tree holding `path` (resolved), or None outside git."""
    top = subprocess.run(
        ["git", "-C", str(path if path.is_dir() else path.parent), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()  # fmt: skip
    return Path(top).resolve() if top else None


def project_path(kind: str, target: Path) -> Path | None:
    """A skill target's directory relative to its repository, when omp loads it from there
    as a project skill: a trial copy of that repository holds it at the same path."""
    if kind != "skill":
        return None
    real = target.resolve()
    top = repository_root(real)
    if top is None:
        return None
    rel = real.relative_to(top)
    return rel if rel.parent in PROJECT_SKILL_DIRS else None


# What "project_guidance": true installs from the target's repository, relative to its root.
PROJECT_GUIDANCE_FILES = (Path("AGENTS.md"), Path("CLAUDE.md"), Path(".omp/RULES.md"))
PROJECT_RULES = Path(".omp/rules")
PROJECT_SKILLS = Path(".omp/skills")


def project_guidance(target: Path, context: Path | None) -> dict[Path, Path]:
    """What `"project_guidance": true` installs in a trial copy: each path relative to the
    copy, with the file or skill directory of the target's repository working tree it is
    copied from. The target stays out, by its path in the copy (`context`, a context
    target's) or wherever it is linked from: its arms install it."""
    real = target.resolve()
    root = repository_root(real)
    if root is None:
        msg = (
            f"{target}: project_guidance installs the guidance of the target's repository, "
            "and the target is in no git repository"
        )
        raise ValueError(msg)
    kind, name = ("context", context.name) if context is not None else target_kind(real)
    own = {
        "skill": PROJECT_SKILLS / name,
        "rule": PROJECT_RULES / f"{name}.md",
        "context": context,
    }.get(kind)
    found = {
        rel: root / rel for rel in PROJECT_GUIDANCE_FILES if (root / rel).is_file()
    }
    for dirpath, dirnames, filenames in os.walk(root / PROJECT_RULES, followlinks=True):
        dirnames[:] = sorted(d for d in dirnames if d not in CACHE_DIRS)
        for file in sorted(filenames):
            if (path := Path(dirpath) / file).is_file():
                found[path.relative_to(root)] = path
    skills = root / PROJECT_SKILLS
    for entry in sorted(skills.iterdir()) if skills.is_dir() else []:
        if entry.is_dir() and entry.name not in CACHE_DIRS:
            found[entry.relative_to(root)] = entry
    return {
        rel: source
        for rel, source in found.items()
        if rel != own and not source.resolve().is_relative_to(real)
    }


def freeze_project_guidance(dest: Path, target: Path, context: Path | None) -> None:
    """Copy project_guidance(target, context) into the new directory `dest`, links
    resolved and caches left out: what every trial of one invocation installs."""
    dest.mkdir(parents=True)
    for rel, source in project_guidance(target, context).items():
        into = dest / rel
        into.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(
                source.resolve(), into, ignore=shutil.ignore_patterns(*CACHE_DIRS)
            )
        else:
            shutil.copy(source.resolve(), into)


def installed_at_project_path(arm: Arm, work: Path) -> bool:
    """Whether this trial copy holds the target at its repository path: the arm is installed
    there, where links in the copy (AGENTS.md, sibling skills) reach it, and not mirrored."""
    return arm.project is not None and (work / arm.project / "SKILL.md").is_file()


def mirror_skills(arm: Arm, work: Path, arm_dir: Path, user_skills: Path) -> Path:
    mirror = arm_dir / "skills"
    shutil.rmtree(mirror, ignore_errors=True)
    mirror.mkdir(parents=True)
    for entry in sorted(user_skills.iterdir()) if user_skills.is_dir() else []:
        if (
            entry.name != arm.name
            and entry.name not in arm.hide_skills
            and (entry / "SKILL.md").exists()
        ):
            (mirror / entry.name).symlink_to(entry.resolve())
    at_path = installed_at_project_path(arm, work)
    for rel in PROJECT_SKILL_DIRS:
        shutil.rmtree(work / rel / arm.name, ignore_errors=True)
    if arm.project is not None:
        shutil.rmtree(work / arm.project, ignore_errors=True)
    if arm.source is not None:
        shutil.copytree(
            arm.source if arm.source.is_dir() else arm.source.parent,
            work / arm.project if at_path and arm.project else mirror / arm.name,
            symlinks=True,
        )
    return mirror


def install_guidance_file(dest: Path, source: Path | None) -> None:
    if source is None:
        dest.unlink(missing_ok=True)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(source.read_text())


def context_destination(work: Path, project: Path | None) -> Path:
    """Only the copy's named file may change, even if its fixture or setup planted links."""
    if (
        project is None
        or project.is_absolute()
        or {"..", ".git"}.intersection(project.parts)
    ):
        msg = f"{project}: context target must stay inside the trial copy"
        raise ValueError(msg)
    dest = work / project
    if dest.parent.resolve() != work.resolve() / project.parent:
        msg = f"{project}: a parent symlink redirects the context target"
        raise ValueError(msg)
    return dest


def install_context(arm: Arm, work: Path) -> None:
    dest = context_destination(work, arm.project)
    dest.unlink(missing_ok=True)
    if arm.source is not None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(arm.source, dest)


def install(arm: Arm, work: Path, arm_dir: Path, user_skills: Path, base: dict) -> dict:
    """Install one arm's guidance for a trial in `work`; return the settings overlay it needs.

    `base` holds the user's effective `customDirectories`, `disabledExtensions` and
    `disabledRules`: overlay arrays replace the lower layer, so the overlay repeats them.
    The arm names any extra guidance to hide besides the target: user guidance, and the
    project guidance installed in the trial copy, by name.
    """
    overlay: dict[str, Any] = {}
    disabled = list(base.get("disabledExtensions", []))
    disabled_rules = list(base.get("disabledRules", [])) + list(arm.hide_rules)
    if arm.kind == "skill":
        mirror = mirror_skills(arm, work, arm_dir, user_skills)
        if arm.source is None:
            disabled.append(f"skill:{arm.name}")
        overlay["skills"] = {
            "enablePiUser": False,
            "customDirectories": [str(mirror), *base.get("customDirectories", [])],
        }
    elif arm.kind == "rule":
        rules = work / ".omp/rules"
        install_guidance_file(rules / f"{arm.name}.md", arm.source)
        if arm.source is None:
            disabled_rules.append(arm.name)
    elif arm.kind == "command":
        install_guidance_file(work / ".omp/commands" / f"{arm.name}.md", arm.source)
        if arm.source is None:
            disabled.append(f"slash-command:{arm.name}")
    elif arm.kind == "context":
        install_context(arm, work)
    disabled += [f"skill:{name}" for name in arm.hide_skills]
    if disabled != base.get("disabledExtensions", []):
        overlay["disabledExtensions"] = disabled
    if disabled_rules != base.get("disabledRules", []):
        overlay["ttsr"] = {"disabledRules": disabled_rules}
    disable_mcp(work, base.get("mcpServers", []))
    return overlay


def trial_overlay(
    arm_overlay: dict, *, archive: bool = False, read_only: bool = False
) -> dict:
    """Settings that isolate the trial from live session history and external tools. A
    read-only trigger probe also drops auto-QA, whose report tool is not read-only."""
    overlay = {
        "memory": {"backend": "off"},
        "retry": {"modelFallback": False, "usageAwareFallback": False},
        "computer": {"enabled": False},
        "archive": {"enabled": archive},
        "lsp": {"enabled": False},
        "advisor": {"enabled": False},
        **arm_overlay,
    }
    if read_only:
        overlay["dev"] = {"autoqa": False}
    return overlay


def effective_base() -> dict:
    """The user's effective array settings that arm overlays must repeat, and the user's MCP server names."""
    base: dict[str, list[str]] = {}
    for key, setting in (
        ("customDirectories", "skills.customDirectories"),
        ("disabledExtensions", "disabledExtensions"),
        ("disabledRules", "ttsr.disabledRules"),
    ):
        out = subprocess.run(
            ["omp", "config", "get", setting, "--json"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        base[key] = json.loads(out).get("value") or []
    base["mcpServers"] = user_mcp_servers()
    return base


def user_mcp_servers() -> list[str]:
    mcp = common.AGENT_DIR / "mcp.json"
    return sorted(
        (json.loads(mcp.read_text()).get("mcpServers") or {}) if mcp.exists() else {}
    )


def disable_mcp(work: Path, servers: list[str]) -> None:
    """Turn the user's MCP servers off in the trial copy: unattended yolo agents must not reach real accounts.

    A project `.omp/mcp.json` entry with `enabled: false` suppresses the same-named user server.
    """
    if not servers:
        return
    path = work / ".omp/mcp.json"
    config = json.loads(path.read_text()) if path.exists() else {}
    entries = config.setdefault("mcpServers", {})
    for server in servers:
        entries[server] = {**entries.get(server, {}), "enabled": False}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2))


def references(
    name: str, target: Path, agent_dir: Path, extra: Sequence[Path] = ()
) -> list[Path]:
    """Guidance outside the target that links to it (skill:// or rule://): an agent
    directory's (or a project's .omp/) RULES.md, AGENTS.md, rules, skills, commands and
    agents, and the `extra` files."""
    pattern = re.compile(rf"(skill|rule)://{re.escape(name)}(?![\w-])")
    real = target.resolve()
    files = [agent_dir / "RULES.md", agent_dir / "AGENTS.md", *extra]
    for sub in ("rules", "skills", "commands", "agents"):
        root = agent_dir / sub
        for entry in sorted(root.iterdir()) if root.is_dir() else []:
            # installed skills are often symlinked directories, which rglob does not enter
            files += (
                sorted(entry.resolve().rglob("*.md")) if entry.is_dir() else [entry]
            )
    found = []
    for file in files:
        resolved = file.resolve()
        if (
            file.is_file()
            and real not in (resolved, *resolved.parents)
            and pattern.search(file.read_text())
        ):
            found.append(file)
    return found


def owner(ref: Path, agent_dir: Path) -> tuple[str, str]:
    """(kind, name) of the user guidance a referencing file belongs to: ("skill", dir), ("rule", stem) or ("other", path)."""
    for sub, kind in (("skills", "skill"), ("rules", "rule")):
        root = agent_dir / sub
        for entry in sorted(root.iterdir()) if root.is_dir() else []:
            if (
                kind == "skill"
                and entry.is_dir()
                and entry.resolve() in (ref.resolve(), *ref.resolve().parents)
            ):
                return "skill", entry.name
            if kind == "rule" and entry.resolve() == ref.resolve():
                return "rule", entry.stem
    return "other", str(ref)


def target_markers(
    kind: str, name: str, target: Path, *, context: Path | None = None
) -> re.Pattern[str]:
    """Paths in tool arguments that reach the target's files directly, around skill:// and rule://."""
    if context is not None:
        rel = rf"(?<![\w.-]){re.escape(context.as_posix())}(?![\w./-])"
        return re.compile(rf"{rel}|{re.escape(str(target))}")
    rel = {
        "skill": rf"skills/{re.escape(name)}(?![\w-])",
        "rule": rf"rules/{re.escape(name)}\.md",
        "command": rf"commands/{re.escape(name)}\.md",
    }[kind]
    return re.compile(rf"{rel}|{re.escape(str(target.resolve()))}")


def guidance_read(
    call: dict, by_path: tuple[re.Pattern[str], str] | None = None
) -> tuple[str, str] | None:
    """The guidance a read call loads: skill:// or rule://, or with `by_path`, (a pattern
    for a project skill's SKILL.md at its repository path, its name)."""
    path = (call.get("arguments") or {}).get("path")
    if call.get("name") != "read" or not isinstance(path, str):
        return None
    if match := LOAD.match(path):
        return match[1], match[2]
    if by_path is not None and by_path[0].search(path):
        return "skill", by_path[1]
    return None


def project_read(project: Path | None, name: str) -> tuple[re.Pattern[str], str] | None:
    """by_path for guidance_read: the arm's SKILL.md at the target's repository path,
    relative or absolute, with or without a read selector (`:10-40`)."""
    if project is None:
        return None
    rel = re.escape(f"{project.as_posix()}/SKILL.md")
    return re.compile(rf"(?:^|/){rel}(?::[^/]*)?$"), name


def preview(description: str) -> str:
    """omp's routing hint for a description while no compressed hint is cached (skill-descriptions.ts)."""
    text = " ".join(description.split())
    if len(text) <= HINT_LIMIT:
        return text
    boundary = text[: HINT_LIMIT - 1]
    sentence = re.match(r"^.*?[.!?](?=\s|$)", boundary)
    if sentence and len(sentence.group(0)) >= MIN_HINT_SENTENCE:
        return sentence.group(0)
    space = boundary.rfind(" ")
    cut = boundary[:space].rstrip() if space >= MIN_HINT_SENTENCE else boundary
    return f"{cut}…"


def compress_prompt() -> str | None:
    """The installed omp's compress-description prompt, which keys the hint cache."""
    prompt = (
        Path.home() / ".bun/install/global/node_modules/@oh-my-pi/pi-coding-agent"
        "/src/prompts/skills/compress-description.md"
    )
    return prompt.read_text() if prompt.is_file() else None


def hint_cache() -> Path:
    """omp's skill-descriptions.db: in the agent dir, or under $XDG_DATA_HOME/omp when that exists."""
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg and (Path(xdg) / "omp/skill-descriptions.db").exists():
        return Path(xdg) / "omp/skill-descriptions.db"
    return common.AGENT_DIR / "skill-descriptions.db"


def skill_hint(skill_md: Path) -> tuple[str, str, int]:
    """Listing text, its origin, and normalized source description length."""
    text = skill_md.read_text()
    front = frontmatter(text)
    name_match = FRONTMATTER_NAME.match(text)
    name = name_match.group(1) if name_match else skill_md.parent.name
    description = parse_description(front)
    source_len = len(" ".join(description.split()))
    if hidden_skill(frontmatter_fields(front)):
        return (
            preview(description),
            "hidden: not listed to the model; reached by /skill: or skill://",
            source_len,
        )
    if source_len <= HINT_LIMIT:
        return (
            preview(description),
            f"verbatim ({HINT_LIMIT} characters or fewer)",
            source_len,
        )
    prompt, db = compress_prompt(), hint_cache()
    if prompt is not None and db.exists():
        key = hashlib.sha256(f"{prompt}\0{name}\0{description}".encode()).hexdigest()
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT description FROM skill_descriptions WHERE key = ?", (key,)
            ).fetchone()
        finally:
            conn.close()
        if row:
            return row[0], "compressed hint from the cache", source_len
    return (
        preview(description),
        "preview: no compressed hint cached yet; the next session compresses it",
        source_len,
    )


def parse_description(front: str) -> str:
    """The `description` of YAML frontmatter, as omp parses it."""
    value = frontmatter_fields(front).get("description")
    return value if isinstance(value, str) else ""
