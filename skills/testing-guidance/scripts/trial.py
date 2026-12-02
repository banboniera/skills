#!/usr/bin/env python3
"""Run omp trials of one skill, rule or command, each arm isolated from the others.

  run       run each eval of an eval set under each arm in a throwaway copy of its fixture
  triggers  measure whether trigger queries make the agent load the target
  rules     check a triggered rule's offline cases with `omp ttsr test` (no model calls)
  recheck   replay saved patches and run the current checks without model calls
  hint      print the line the model sees for a skill

Arms: `with` (the working copy of the target, frozen when the invocation starts),
`without` (the target removed), `old=<git-rev>` (the target at that revision) and
`old=<git-rev>:<path>` (another file or skill at that revision, installed under the
target's name: the predecessor of a renamed or merged target; `<path>` is relative to the
repository root).

--budget is the total in USD for every paid run whose --out shares a parent directory:
spend is kept in <parent>/spend.jsonl across invocations.
"""

from __future__ import annotations

import argparse
import ast
import fcntl
import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from typing import IO

AGENT_DIR = (
    Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".omp/agent")
    .expanduser()
    .resolve()
)
FOREIGN_SKILL_DIRS = (
    ".omp/skills",
    ".agents/skills",
    ".agent/skills",
    ".claude/skills",
    ".codex/skills",
    ".github/skills",
)
FRONTMATTER_NAME = re.compile(
    r"\A---\n(?:.*\n)*?name:\s*['\"]?([\w.-]+)['\"]?\s*\n(?:.*\n)*?---", re.MULTILINE
)
PLAIN_SCALAR_LINE = re.compile(r"^(\s*[A-Za-z_][\w-]*:\s+)(\S.*?)(\s*)$", re.ASCII)
FLOW_OR_EXPLICIT_START = frozenset("\"'[{|>!&*#")
FALLBACK_LINE = re.compile(r"^([\w-]+):\s*(.*)$", re.ASCII)
LEADING_HTML_COMMENTS = re.compile(r"(?:\s*<!--[\s\S]*?-->)+")
LOAD = re.compile(r"(skill|rule)://([^/:?#\s\"']+)")
CACHE_DIRS = {"__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".git"}
MIN_RUN_BUDGET = Decimal(
    "0.05"
)  # USD; below this a run cannot get past its first request
HINT_LIMIT = 100
MIN_HINT_SENTENCE = 40
CATEGORIES = {
    "control": 2,
    "routine": 3,
    "challenge": 3,
    "boundary": 4,
}  # minimum cases
MIN_CASES = 12
MIN_TRAIN_CASES = 7
MIN_TEST_CASES = 5
SPLITS = ("train", "test")
SIDES = ("stop", "proceed")
SCRIPTS = Path(__file__).resolve().parent
MIN_TRIGGER_QUERIES = 8  # per side: should load, near miss
TRIGGER_TEST_SHARE = (0.3, 0.6)  # per side; evals.md aims for about 40%
UNDECIDED = 125  # a check's "cannot decide" exit, as in `git bisect run`
DURATION = re.compile(r"([0-9]+)([smh]?)")
DURATION_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600}
MAX_SECONDS = 86400  # longest session or check: a day
SOURCE_KEYS = ("fixture", "repo", "rev", "setup", "history")
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def say(line: str) -> None:
    """One write per line: worker threads print concurrently, and print() writes the newline separately."""
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def target_path(text: str) -> Path:
    """--target as every subcommand sees it: a skill's SKILL.md names its directory."""
    path = Path(text).absolute()
    return path.parent if path.name == "SKILL.md" else path


def target_kind(path: Path) -> tuple[str, str]:
    """(kind, name) of a skill directory, a rules/*.md file or a commands/*.md file."""
    if (path / "SKILL.md").is_file():
        match = FRONTMATTER_NAME.match((path / "SKILL.md").read_text())
        return "skill", match.group(1) if match else path.name
    if path.suffix in (".md", ".mdc") and path.parent.name in ("rules", "commands"):
        return ("rule" if path.parent.name == "rules" else "command"), path.stem
    sys.exit(f"{path}: not a skill directory, rules/*.md or commands/*.md")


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


def arm_source(arm: str, target: Path, arms_dir: Path) -> Path | None:
    """A frozen copy of the guidance an arm installs, or None for `without`."""
    if arm == "without":
        return None
    real = target.resolve()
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
        top = Path(
            git(
                real.parent if real.is_file() else real, "rev-parse", "--show-toplevel"
            ).strip()
        )
        rel = Path(other) if other else real.relative_to(top)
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
        if other and source.is_dir() != real.is_dir():
            sys.exit(
                f"{arm}: {rel} and the target must both be files or both directories"
            )
        return source
    sys.exit(
        f"unknown arm {arm!r}: use with, without, old=<git-rev> or old=<git-rev>:<path>"
    )


def arm_key(arm: str, sep: str, keep: str = r"\w.-") -> str:
    """A filesystem- or metric-safe name for an arm label; a label with `/` or `:` (a path
    or revision) also gets a digest of the full label, so `a_b`, `a/b` and `a:b` stay apart."""
    key = re.sub(rf"[^{keep}]", sep, arm)
    if re.search(r"[/:]", arm):
        key += sep + hashlib.sha256(arm.encode()).hexdigest()[:8]
    return key


def old_arm_dir(arms_dir: Path, rev: str) -> Path:
    return arms_dir / f"old-{arm_key(rev, '_')}"


@dataclass(frozen=True)
class Arm:
    kind: str
    name: str
    source: Path | None
    hide_skills: Sequence[str] = ()
    hide_rules: tuple[str, ...] = ()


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
    if arm.source is not None:
        shutil.copytree(
            arm.source if arm.source.is_dir() else arm.source.parent,
            mirror / arm.name,
            symlinks=True,
        )
    for rel in FOREIGN_SKILL_DIRS:
        shutil.rmtree(work / rel / arm.name, ignore_errors=True)
    return mirror


def install_guidance_file(dest: Path, source: Path | None) -> None:
    if source is None:
        dest.unlink(missing_ok=True)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(source.read_text())


def install(arm: Arm, work: Path, arm_dir: Path, user_skills: Path, base: dict) -> dict:
    """Install one arm's guidance for a trial in `work`; return the settings overlay it needs.

    `base` holds the user's effective `customDirectories`, `disabledExtensions` and
    `disabledRules`: overlay arrays replace the lower layer, so the overlay repeats them.
    The arm names any extra user guidance to hide besides the target.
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
        (rules / f"{arm.name}.mdc").unlink(missing_ok=True)
        install_guidance_file(rules / f"{arm.name}.md", arm.source)
        if arm.source is None:
            disabled_rules.append(arm.name)
    elif arm.kind == "command":
        install_guidance_file(work / ".omp/commands" / f"{arm.name}.md", arm.source)
        if arm.source is None:
            disabled.append(f"slash-command:{arm.name}")
    if disabled != base.get("disabledExtensions", []):
        overlay["disabledExtensions"] = disabled
    if disabled_rules != base.get("disabledRules", []):
        overlay["ttsr"] = {"disabledRules": disabled_rules}
    disable_mcp(work, base.get("mcpServers", []))
    return overlay


def trial_overlay(
    arm_overlay: dict, *, advisor: bool, lsp: bool = False, archive: bool = False
) -> dict:
    """Settings that isolate the trial from live session history and external tools."""
    overlay = {
        "memory": {"backend": "off"},
        "retry": {"modelFallback": False, "usageAwareFallback": False},
        "computer": {"enabled": False},
        "archive": {"enabled": archive},
        "lsp": {"enabled": lsp},
        **arm_overlay,
    }
    if not advisor:
        overlay["advisor"] = {"enabled": False}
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
    mcp = AGENT_DIR / "mcp.json"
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


def references(name: str, target: Path, agent_dir: Path) -> list[Path]:
    """User-level guidance outside the target that links to it (skill:// or rule://)."""
    pattern = re.compile(rf"(skill|rule)://{re.escape(name)}(?![\w-])")
    real = target.resolve()
    files = [agent_dir / "RULES.md", agent_dir / "AGENTS.md"]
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


def target_markers(kind: str, name: str, target: Path) -> re.Pattern[str]:
    """Paths in tool arguments that reach the target's files directly, around skill:// and rule://."""
    rel = {
        "skill": rf"skills/{re.escape(name)}(?![\w-])",
        "rule": rf"rules/{re.escape(name)}\.md",
        "command": rf"commands/{re.escape(name)}\.md",
    }[kind]
    return re.compile(rf"{rel}|{re.escape(str(target.resolve()))}")


def guidance_read(call: dict) -> tuple[str, str] | None:
    path = (call.get("arguments") or {}).get("path")
    if call.get("name") != "read" or not isinstance(path, str):
        return None
    match = LOAD.match(path)
    return (match[1], match[2]) if match else None


def successful_read(
    message: dict, pending: dict[str, tuple[str, str]]
) -> tuple[str, str] | None:
    read = pending.pop(message.get("toolCallId"), None)
    return None if message.get("isError") else read


def assistant_model(message: dict) -> str | None:
    if message.get("provider") and message.get("model"):
        return f"{message['provider']}/{message['model']}"
    return None


def observed_models(runs: list[dict]) -> list[str]:
    return sorted(
        {model for run in runs for model in (run.get("models") or ["unknown"])}
    )


def metric_blocker(runs: list[dict]) -> str | None:
    if not runs or any(run["status"] != "done" for run in runs):
        return "not all planned runs finished"
    if any(run.get("exit_code", 0) for run in runs):
        return "a session exited nonzero"
    if any(run.get("undecided") for run in runs):
        return "a check could not decide (exit 125 or a timeout)"
    models = observed_models(runs)
    if len(models) != 1 or models[0] == "unknown":
        return f"mixed/unknown models ({', '.join(models)})"
    return None


def json_events(lines: Iterable[str]) -> Iterator[dict]:
    for line in lines:
        try:
            yield json.loads(line)
        except json.JSONDecodeError:  # Partial writes and text diagnostics.
            continue


class SessionMetrics:
    def __init__(self, markers: re.Pattern[str] | None) -> None:
        self.markers = markers
        self.tokens = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
        self.cost = Decimal(0)
        self.tools: dict[str, int] = {}
        self.loads: dict[str, set[str]] = {"skill": set(), "rule": set()}
        self.child_loads: dict[str, set[str]] = {"skill": set(), "rule": set()}
        self.models: set[str] = set()
        self.turns = 0
        self.final = ""
        self.first_user: str | None = None
        self.touched = False

    def record_session(self, file: Path, *, main: bool) -> None:
        reads = self.loads if main else self.child_loads
        pending: dict[str, tuple[str, str]] = {}
        for entry in json_events(file.read_text().splitlines()):
            if entry.get("type") == "model_usage":
                self.cost += dollars(
                    ((entry.get("usage") or {}).get("cost") or {}).get("total") or 0
                )
            message = entry.get("message") if entry.get("type") == "message" else None
            if not isinstance(message, dict):
                continue
            raw = message.get("content")
            content = raw if isinstance(raw, list) else []
            role = message.get("role")
            if role == "user" and main and self.first_user is None:
                self.first_user = "".join(
                    c.get("text", "") for c in content if c.get("type") == "text"
                )
            if role == "toolResult" and (read := successful_read(message, pending)):
                scheme, loaded = read
                reads[scheme].add(loaded)
            if role == "assistant":
                self.record_assistant(message, content, pending, main=main)

    def record_assistant(
        self, message: dict, content: list[dict], pending: dict, *, main: bool
    ) -> None:
        usage = message.get("usage") or {}
        for key in self.tokens:
            self.tokens[key] += int(usage.get(key) or 0)
        self.cost += dollars((usage.get("cost") or {}).get("total") or 0)
        has_calls = False
        for call in content:
            if call.get("type") != "toolCall":
                continue
            has_calls = True
            tool = call.get("name", "?")
            self.tools[tool] = self.tools.get(tool, 0) + 1
            if read := guidance_read(call):
                pending[call["id"]] = read
            if self.markers is not None and self.markers.search(
                json.dumps(call.get("arguments") or {})
            ):
                self.touched = True
        if main:
            self.turns += 1
            if model := assistant_model(message):
                self.models.add(model)
            text = "\n".join(
                c.get("text", "") for c in content if c.get("type") == "text"
            ).strip()
            if text and not has_calls:
                self.final = text


def session_metrics(
    session_dir: Path, prompt: str, markers: re.Pattern[str] | None = None
) -> dict:
    """Cost, tokens, tool calls, successful guidance reads, models and the final answer.

    Cost covers every session file under the directory, subagents and side requests
    (model_usage) included. Turns, models, the final answer and command expansion are
    from main sessions. `touched_target` includes direct paths in any tool call.
    """
    metrics = SessionMetrics(markers)
    for file in sorted(session_dir.rglob("*.jsonl")):
        metrics.record_session(file, main=file.parent == session_dir)
    expanded = (
        prompt.startswith("/")
        and metrics.first_user is not None
        and metrics.first_user.strip() != prompt.strip()
    )
    return {
        "cost": metrics.cost,  # exact Decimal: charged as summed; JSON writers convert
        "models": sorted(metrics.models),
        "tokens": metrics.tokens,
        "tool_calls": metrics.tools,
        "turns": metrics.turns,
        "loads": {
            "skills": sorted(metrics.loads["skill"]),
            "rules": sorted(metrics.loads["rule"]),
            "command_expanded": expanded,
        },
        "child_loads": {
            "skills": sorted(metrics.child_loads["skill"]),
            "rules": sorted(metrics.child_loads["rule"]),
        },
        "touched_target": metrics.touched,
        "final": metrics.final,
    }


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
    roots = [Path.home() / ".bun/install/global/node_modules"]
    if shutil.which("npm"):
        npm = subprocess.run(
            ["npm", "root", "-g"], capture_output=True, text=True, check=False
        ).stdout.strip()
        if npm:
            roots.append(Path(npm))
    for root in roots:
        candidate = (
            root
            / "@oh-my-pi/pi-coding-agent/src/prompts/skills/compress-description.md"
        )
        if candidate.is_file():
            return candidate.read_text()
    return None


def hint_cache() -> Path:
    """omp's skill-descriptions.db: in the agent dir, or under $XDG_DATA_HOME/omp when that exists."""
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg and (Path(xdg) / "omp/skill-descriptions.db").exists():
        return Path(xdg) / "omp/skill-descriptions.db"
    return AGENT_DIR / "skill-descriptions.db"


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


def git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def prepare_work(case: dict, root: Path) -> Path:
    """A throwaway git repository outside $HOME holding the case's fixture (relative to `root`).

    A `repo` fixture is a real repository on this machine: only its tracked files at `rev`
    (default HEAD) are copied, so untracked secrets and build output stay out of the trial.
    """
    scratch = Path(tempfile.mkdtemp(prefix="omp-trial-", dir="/tmp"))
    work = scratch / "project"
    try:
        if (repo := case.get("repo")) is not None:
            work.mkdir()
            rev = case.get("rev") or "HEAD"
            archive = subprocess.run(
                ["git", "-C", str(Path(repo).expanduser()), "archive", rev],
                capture_output=True,
                check=True,
            )
            subprocess.run(
                ["tar", "-x", "-C", str(work)], input=archive.stdout, check=True
            )
        elif fixture := case.get("fixture"):
            shutil.copytree(
                root / fixture,
                work,
                symlinks=True,
                ignore=shutil.ignore_patterns(".git"),
            )
        else:
            work.mkdir()
        if setup := case.get("setup"):
            subprocess.run(  # noqa: S602 - evals.json setup is an author-provided shell command.
                setup,
                shell=True,
                cwd=work,
                env=script_env(dict(os.environ), root),
                check=True,
            )
        git(work, "init", "-q")
        commit_all(work, "fixture")
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    else:
        return work


def script_env(env: dict[str, str], eval_set: Path) -> dict[str, str]:
    """EVAL_SET_DIR and TRIAL_SCRIPTS for setup commands and checks; the agent sees neither."""
    return {
        **env,
        "EVAL_SET_DIR": str(eval_set.resolve()),
        "TRIAL_SCRIPTS": str(SCRIPTS),
    }


def commit_all(work: Path, message: str) -> str:
    """Commit everything in the trial copy; returns the commit later changes are diffed against."""
    git(work, "add", "-A")
    git(
        work,
        "-c",
        "user.email=trial@omp",
        "-c",
        "user.name=trial",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        message,
    )
    return git(work, "rev-parse", "HEAD").strip()


def changes(work: Path, base: str, *extra: str) -> str:
    """What the agent changed since `base`, including new files, without staging them."""
    with tempfile.TemporaryDirectory(prefix="omp-trial-index-") as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
        git(work, "read-tree", base, env=env)
        git(work, "add", "-A", env=env)
        return git(work, "diff", "--cached", *extra, base, env=env)


def eval_env_hash(case: dict) -> str:
    return hashlib.sha256(json.dumps(case["env"], sort_keys=True).encode()).hexdigest()


def save_replay(work: Path, run_dir: Path, base: str, case: dict) -> None:
    tree = git(work, "rev-parse", f"{base}^{{tree}}").strip()
    index_tree = git(work, "write-tree").strip()
    staged = index_tree != tree
    (run_dir / "staged.patch").write_text(
        git(work, "diff", "--cached", "--binary", base) if staged else ""
    )
    (run_dir / "replay.patch").write_text(changes(work, index_tree, "--binary"))
    replay = {
        "tree": tree,
        "base": base,
        "env": eval_env_hash(case),
        "head_moved": git(work, "rev-parse", "HEAD").strip() != base,
        "staged": staged,
    }
    (run_dir / "replay.json").write_text(json.dumps(replay, indent=2))


def fixture_sessions(work: Path, history: str) -> Path:
    if not isinstance(history, str) or not history or Path(history).is_absolute():
        msg = "history must be a relative directory in the trial copy"
        raise ValueError(msg)
    sessions = (work / history).resolve()
    if sessions == work or not sessions.is_relative_to(work):
        msg = "history must stay inside the trial copy"
        raise ValueError(msg)
    sessions.mkdir(parents=True, exist_ok=True)
    if any(p.is_symlink() for p in sessions.rglob("*")):
        msg = "fixture history must not contain symlinks"
        raise ValueError(msg)
    return sessions


def fixture_profile(work: Path, history: str) -> Path:
    """Private agent configuration and auth with only the fixture's JSONL history."""
    sessions = fixture_sessions(work, history)

    profile = work.parent / "profile"
    profile.mkdir(mode=0o700)
    for name in (
        ".env",
        "config.yml",
        "models.yml",
        "auth.json",
        "mcp.json",
        "RULES.md",
        "WATCHDOG.md",
        "WATCHDOG.yml",
    ):
        if (src := AGENT_DIR / name).is_file():
            shutil.copyfile(src, profile / name)
    for name in ("skills", "rules", "commands", "agents", "extensions"):
        if (src := AGENT_DIR / name).is_dir():
            shutil.copytree(
                src, profile / name, ignore=shutil.ignore_patterns(*CACHE_DIRS)
            )
    if (database := AGENT_DIR / "agent.db").is_file():
        # Include uncheckpointed credentials from the live SQLite WAL without writing to it.
        with (
            closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(profile / database.name)) as dest,
        ):
            src.backup(dest)
    (profile / "sessions").symlink_to(sessions, target_is_directory=True)

    live = AGENT_DIR / "sessions"
    if live.is_dir():
        canary = next(live.iterdir(), None)
        if canary is not None:
            candidate = profile / "sessions" / canary.name
            if canary.exists() and candidate.exists() and canary.samefile(candidate):
                msg = "fixture history exposes a path from the live sessions directory"
                raise ValueError(msg)
    return profile


def guard_snapshot(
    paths: list[Path], *, artifacts: tuple[Path, ...] = ()
) -> dict[str, str]:
    """Fingerprint guarded trees; reject trial artifacts anywhere we snapshot."""

    def refuse(path: Path) -> None:
        if any(artifact.is_relative_to(path) for artifact in artifacts):
            sys.exit(
                f"--out and its spend.jsonl ledger must be outside guarded paths ({path})"
            )

    snap: dict[str, str] = {}
    for requested_root in paths:
        root = requested_root.resolve()
        refuse(root)
        if (root / ".git").exists():
            diff = subprocess.run(
                ["git", "-C", str(root), "diff", "HEAD", "--binary"],
                capture_output=True,
                check=True,
            ).stdout
            snap[f"git-diff:{root}"] = hashlib.sha256(diff).hexdigest()
            untracked = git(
                root, "ls-files", "--others", "--exclude-standard"
            ).splitlines()
            for rel in untracked:
                st = (root / rel).stat()
                snap[f"{root}/{rel}"] = f"{st.st_mtime_ns}:{st.st_size}"
            continue
        for dirpath, dirnames, filenames in (
            os.walk(root, followlinks=True) if root.is_dir() else []
        ):
            if artifacts and Path(dirpath).is_symlink():
                refuse(Path(dirpath).resolve())
            dirnames[:] = [d for d in dirnames if d not in CACHE_DIRS]
            for filename in filenames:
                path = Path(dirpath) / filename
                if artifacts and path.is_symlink():
                    refuse(path.resolve())
                st = path.stat()
                snap[str(path)] = f"{st.st_mtime_ns}:{st.st_size}"
    return snap


def duration_seconds(value: object) -> int:
    """Seconds in a positive duration of at most a day: a number of seconds, or a string
    such as 600, 15m or 1h (the forms omp's --max-time also takes)."""
    if isinstance(value, int) and not isinstance(value, bool):
        seconds = value
    else:
        match = DURATION.fullmatch(value.strip()) if isinstance(value, str) else None
        seconds = int(match[1]) * DURATION_UNITS[match[2]] if match else 0
    if not 0 < seconds <= MAX_SECONDS:
        msg = f"bad duration {value!r}: use seconds or a string such as 600, 15m or 1h, at most 24h"
        raise ValueError(msg)
    return seconds


def is_duration(value: object) -> bool:
    try:
        duration_seconds(value)
    except ValueError:
        return False
    return True


def duration(text: str) -> str:
    """argparse type for --max-time: refused before any run starts, not when the first run ends."""
    try:
        duration_seconds(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error
    return text


def positive_int(text: str) -> int:
    value = int(text)
    if value <= 0:
        msg = f"{value} is not a positive whole number"
        raise argparse.ArgumentTypeError(msg)
    return value


def check_timeout(value: object) -> bool:
    """A check timeout: positive seconds, at most a day (also keeps huge integers out of float conversion)."""
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and 0 < value <= MAX_SECONDS
    )


@dataclass(frozen=True)
class OmpLimits:
    max_time: str
    cap: Decimal


class Runner:
    """Starts paid omp sessions within the budget and stops every later one once something goes wrong."""

    def __init__(self, args: argparse.Namespace, out: Path) -> None:
        self.args = args
        self.out = out
        self.spent = Decimal(0)
        self.reserved = Decimal(0)
        self.lock = threading.Condition()  # notified whenever a reservation is released
        self.stopped = ""
        self.ledger_lock: IO[str] | None = None
        self.ledger = out.parent / "spend.jsonl"
        self.guarded = [
            AGENT_DIR / "skills",
            AGENT_DIR / "rules",
            AGENT_DIR / "commands",
        ]
        target = args.target.resolve()
        directory = target if target.is_dir() else target.parent
        top = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        if top:
            self.guarded.append(Path(top))
        self.before = guard_snapshot(
            self.guarded, artifacts=(out.resolve(), self.ledger.resolve())
        )
        self.spent_before = self.ledger_total()

    def claim(self) -> None:
        """Take --out for this invocation alone, and the ledger for a paid one: earlier output and spend stay intact."""
        try:
            self.out.mkdir(parents=True)
        except FileExistsError:
            if any(self.out.iterdir()):
                sys.exit(f"{self.out} holds earlier output; use a fresh --out")
        if getattr(self.args, "dry_run", False):
            return
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        lock = self.ledger.with_suffix(".lock").open("a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            sys.exit(
                f"another paid invocation is spending from {self.ledger}; wait for it to finish"
            )
        self.ledger_lock = lock

    def release(self) -> None:
        """Let the next paid invocation spend from the ledger."""
        if self.ledger_lock is not None:
            self.ledger_lock.close()
            self.ledger_lock = None

    def ledger_total(self) -> Decimal:
        """Spend of every run under the ledger's directory, other invocations included."""
        if not self.ledger.exists():
            return Decimal(0)
        return sum(
            (
                dollars(json.loads(line)["cost"])
                for line in self.ledger.read_text().splitlines()
                if line.strip()
            ),
            Decimal(0),
        )

    def admit(self) -> Decimal | None:
        """Reserve budget for one run and return its cost cap, or None when no run may start.

        While runs in flight hold the budget a new run needs, wait for one to finish: its
        unspent reservation comes back. Stop only when the money spent leaves too little.
        """
        budget = dollars(self.args.budget)
        with self.lock:
            while not self.stopped:
                spent = self.ledger_total()
                remaining = budget - spent - self.reserved
                if remaining >= MIN_RUN_BUDGET:
                    # exact: never above the remainder, never rounded to zero
                    cap = min(dollars(self.args.max_cost), remaining)
                    self.reserved += cap
                    return cap
                if budget - spent < MIN_RUN_BUDGET:  # also covers nothing in flight
                    self.stopped = (
                        f"the approved budget of ${budget:.2f} is spent (${spent:.2f}); "
                        "ask the user before spending more"
                    )
                    self.lock.notify_all()
                    return None
                self.lock.wait()  # a run in flight holds the rest; charge() releases it
            return None

    def stop(self, reason: str) -> None:
        with self.lock:
            self.stopped = self.stopped or reason
            self.lock.notify_all()

    def charge(self, cost: Decimal, cap: Decimal) -> None:
        """Record a finished run's exact cost; stop if files outside the trial changed; only
        then release its reservation, so no waiting run starts past a stop."""
        amount = dollars(cost)
        try:
            with self.lock:
                self.spent += amount
                self.ledger.parent.mkdir(parents=True, exist_ok=True)
                with self.ledger.open("a") as ledger:
                    ledger.write(
                        json.dumps(
                            {
                                "out": self.out.name,
                                "cost": str(amount),  # a string reads back exactly
                                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                            }
                        )
                        + "\n"
                    )
            after = guard_snapshot(self.guarded)
            changed = sorted(
                k
                for k in set(self.before) | set(after)
                if self.before.get(k) != after.get(k)
            )
            if changed:
                self.stop("files outside the trial changed: " + ", ".join(changed[:5]))
        finally:
            with self.lock:
                self.reserved -= cap
                self.lock.notify_all()

    def session_args(self, session: Path) -> list[str]:
        cmd = ["omp", "--no-title", "--session-dir", str(session)]
        if self.args.model:
            cmd += ["--model", self.args.model]
        if self.args.thinking:
            cmd += ["--thinking", self.args.thinking]
        return cmd

    def check_session_capture(
        self, work: Path, env: dict[str, str], session: Path
    ) -> None:
        # Ask the CLI where it would capture a session; no prompt goes to a provider.
        cmd = [*self.session_args(session), "--mode", "rpc", "--no-ui"]
        probe = subprocess.run(
            cmd,
            cwd=work,
            env=env,
            input='{"id":"capture","type":"get_state"}\n',
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if probe.returncode != 0:
            msg = f"omp RPC session capture probe exited {probe.returncode}: {probe.stderr.strip()}"
            raise ValueError(msg)
        for line in probe.stdout.splitlines():
            try:
                response = json.loads(line)
            except json.JSONDecodeError:
                continue  # Startup diagnostics can be plain text.
            if response.get("id") != "capture":
                continue
            if not response.get("success"):
                msg = f"omp RPC get_state failed: {response.get('error', 'no details')}"
                raise ValueError(msg)
            state = response.get("data") or {}
            if not state.get("model"):
                msg = "omp RPC did not select a model with the copied profile; check config and auth"
                raise ValueError(msg)
            path = state.get("sessionFile")
            if not path or Path(path).resolve().parent != session.resolve():
                msg = f"omp selected session capture {path!r}, expected a file under {session}"
                raise ValueError(msg)
            return
        msg = "omp RPC did not report the session capture path"
        raise ValueError(msg)

    def omp(
        self,
        prompt: str,
        work: Path,
        env: dict[str, str],
        session: Path,
        limits: OmpLimits,
    ) -> subprocess.Popen:
        cmd = [
            *self.session_args(session),
            "-p",
            "--mode",
            "json",
            "--approval-mode",
            "yolo",
            "--max-time",
            limits.max_time,
            "--max-cost",
            format(limits.cap, "f"),
        ]
        return subprocess.Popen(
            [*cmd, "--", prompt],
            cwd=work,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def capture(
        self,
        prompt: str,
        work: Path,
        env: dict[str, str],
        run_dir: Path,
        limits: OmpLimits,
    ) -> int:
        proc = self.omp(prompt, work, env, run_dir / "session", limits)
        try:
            stdout, stderr = proc.communicate(
                timeout=duration_seconds(limits.max_time) + 300
            )
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
            stderr += "\n[trial.py: killed after --max-time plus 5 minutes]"
        (run_dir / "events.jsonl").write_text(stdout)
        (run_dir / "stderr.txt").write_text(stderr[-20000:])
        return proc.returncode

    def budget_line(self) -> str:
        return f"budget ${self.args.budget:.2f} in total, ${self.spent_before:.2f} spent before"

    def finish(self) -> None:
        """Print the spend and release the ledger; exit 1 when the invocation stopped early, so callers and loops stop too."""
        print(
            f"spent ${self.spent:.2f} now, ${self.ledger_total():.2f} of ${self.args.budget:.2f} in total"
            + (f"; stopped: {self.stopped}" if self.stopped else "")
        )
        self.release()
        if self.stopped:
            sys.exit(1)


def trial_env(overlay: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for omp and checks, with the isolation overlay and trial marker enforced.
    Python writes no bytecode unless the eval sets it: a stray `__pycache__` reads as an edit."""
    env = {"PYTHONDONTWRITEBYTECODE": "1", **os.environ, **(extra or {})}
    env.update(
        PI_CONFIG_FILES=os.pathsep.join(
            filter(None, [env.get("PI_CONFIG_FILES"), str(overlay)])
        ),
        OMP_TRIAL="1",
    )
    return env


def require_default_profile(env: dict[str, str], *selectors: str) -> None:
    for selector in selectors:
        if selector in ("PI_CODING_AGENT_DIR", "PI_CONFIG_DIR") and selector in env:
            msg = f"trial isolation controls {selector}; unset {selector}"
            raise ValueError(msg)
        if env.get(selector, "").strip() not in ("", "default"):
            msg = f"trial isolation needs the default omp profile; unset {selector}"
            raise ValueError(msg)


def case_env(work: Path, overlay: Path, case: dict) -> dict[str, str]:
    env = trial_env(overlay, case["env"])
    history = case.get("history")
    if history is not None:
        # omp ignores PI_CODING_AGENT_DIR when a named profile is selected.
        selector = "OMP_PROFILE" if "OMP_PROFILE" in env else "PI_PROFILE"
        require_default_profile(env, selector)
        env.update(
            OMP_PROFILE="", PI_CODING_AGENT_DIR=str(fixture_profile(work, history))
        )
    return env


class Plan:
    """What one invocation installs: the target, its frozen arm sources, and what the without arm also hides."""

    def __init__(self, args: argparse.Namespace, arms: list[str]) -> None:
        self.kind, self.name = target_kind(args.target)
        self.sources = {
            arm: arm_source(arm, args.target, args.out / "arms") for arm in arms
        }
        self.base = effective_base()
        self.markers = target_markers(self.kind, self.name, args.target)
        self.references = references(self.name, args.target, AGENT_DIR)
        owned = (
            [owner(p, AGENT_DIR) for p in self.references]
            if getattr(args, "hide_references", False)
            else []
        )
        self.hide_skills = tuple(sorted({n for k, n in owned if k == "skill"}))
        self.hide_rules = tuple(sorted({n for k, n in owned if k == "rule"}))
        for ref in self.references:
            kind, owned_name = owner(ref, AGENT_DIR)
            hidden = owned_name in (
                self.hide_skills
                if kind == "skill"
                else self.hide_rules
                if kind == "rule"
                else ()
            )
            print(
                f"note: {ref} links to {self.name}; "
                + ("hidden in the without arm" if hidden else "installed in every arm")
            )

    def preflight(
        self, runner: Runner, arm: str, work: Path, run_dir: Path, case: dict
    ) -> dict[str, str]:
        """Install the arm and verify its isolation before returning its environment."""
        history = case.get("history")
        overlay = run_dir / "overlay.json"
        env = case_env(work, overlay, case)
        agent = AGENT_DIR if history is None else Path(env["PI_CODING_AGENT_DIR"])
        hide = arm == "without"
        target = Arm(
            self.kind,
            self.name,
            self.sources[arm],
            hide_skills=self.hide_skills if hide else (),
            hide_rules=self.hide_rules if hide else (),
        )
        settings = install(target, work, run_dir / "arm", agent / "skills", self.base)
        settings = trial_overlay(
            settings,
            advisor=runner.args.advisor,
            lsp=case.get("lsp") is True,
            archive=history is not None,
        )
        overlay.write_text(json.dumps(settings, indent=2))
        self.check_guidance(arm, work, env, run_dir)
        if history is not None:
            runner.check_session_capture(work, env, run_dir / "session")
            say(
                f"{case.get('id', 'trigger query')} {arm}: fixture-history isolation ok"
            )
        return env

    def check_guidance(
        self, arm: str, work: Path, env: dict[str, str], run_dir: Path
    ) -> None:
        """Raise if the arm does not load exactly the guidance it should."""
        if self.kind not in ("skill", "rule"):
            return
        cmd = ["omp", "skill" if self.kind == "skill" else "ttsr", "list", "--json"]
        res = subprocess.run(
            cmd,
            cwd=work,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode != 0:
            msg = f"omp {cmd[1]} list exited {res.returncode}: {res.stderr.strip()}"
            raise ValueError(msg)
        source = self.sources[arm]
        if self.kind == "skill":
            found = [
                s["filePath"]
                for s in json.loads(res.stdout).get("skills", [])
                if s["name"] == self.name or s["name"].endswith(f"/{self.name}")
            ]
            want = (
                []
                if source is None
                else [str(run_dir / "arm/skills" / self.name / "SKILL.md")]
            )
            if found != want:
                msg = f"skill {self.name}: loads {found or 'nothing'}, expected {want or 'nothing'}"
                raise ValueError(msg)
            return
        found = [
            r["path"] for r in json.loads(res.stdout or "[]") if r["name"] == self.name
        ]
        mine = str(work / ".omp/rules" / f"{self.name}.md")
        want = [mine] if source is not None and is_triggered_rule(source) else []
        if found != want:
            msg = f"rule {self.name}: registered {found or 'nothing'}, expected {want or 'nothing'}"
            raise ValueError(msg)


def run_checks(
    work: Path, env: dict[str, str], case: dict, eval_set: Path, base: str
) -> list[dict]:
    """Each check runs in the trial copy. EVAL_SET_DIR and TRIAL_SCRIPTS reach checker scripts,
    and TRIAL_BASE names the commit with the arm installed, before the agent ran (HEAD moves
    when the agent commits); the agent sees none of them.

    `passed` is null when the check could not decide: it exited 125 or timed out.
    """
    env = {**script_env(env, eval_set), "TRIAL_BASE": base}
    checks = []
    for check in case.get("checks", []):
        result = {"name": check["name"], "id": check_id(check, eval_set)}
        try:
            res = subprocess.run(  # noqa: S602 - evals.json check.run is an author-provided shell command.
                check["run"],
                shell=True,
                cwd=work,
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=check.get("timeout", 600),
            )
        except subprocess.TimeoutExpired:
            result |= {"passed": None, "exit_code": None, "output": "timed out"}
        else:
            result |= {
                "passed": None if res.returncode == UNDECIDED else res.returncode == 0,
                "exit_code": res.returncode,
                "output": (res.stdout + res.stderr)[-3000:],
            }
        checks.append(result)
    return checks


def tally(checks: list[dict]) -> str:
    """Passed of all checks, and how many could not decide."""
    passed = sum(c["passed"] is True for c in checks)
    undecided = sum(c["passed"] is None for c in checks)
    return f"{passed}/{len(checks)}" + (
        f" ({undecided} undecided)" if undecided else ""
    )


def cleanup_run_work(work: Path | None, *, keep: bool) -> None:
    if work is None:
        return
    if not keep:
        shutil.rmtree(work.parent)
        return
    profile = work.parent / "profile"
    if profile.exists():
        shutil.rmtree(profile)


def run_one(
    runner: Runner, plan: Plan, ev_root: Path, job: tuple[dict, str, int]
) -> dict:
    ev, arm, rep = job
    args = runner.args
    run_dir = runner.out / "runs" / ev["id"] / f"{arm_key(arm, '-')}-{rep}"
    meta = {"eval": ev["id"], "arm": arm, "rep": rep}
    cap = Decimal(0)
    if not args.dry_run:
        admitted = runner.admit()
        if admitted is None:
            return {**meta, "status": f"skipped: {runner.stopped}"}
        cap = admitted
    work = None
    cost = Decimal(0)
    try:
        shutil.rmtree(run_dir, ignore_errors=True)
        run_dir.mkdir(parents=True)
        try:
            work = prepare_work(ev, ev_root)
        except (OSError, subprocess.SubprocessError) as error:
            runner.stop(f"fixture or setup failed ({ev['id']}): {error}")
            return {**meta, "status": f"error: {error}"}
        try:
            env = plan.preflight(runner, arm, work, run_dir, ev)
        except (
            ValueError,
            OSError,
            sqlite3.Error,
            subprocess.SubprocessError,
        ) as error:
            runner.stop(f"isolation failed ({arm}): {error}")
            return {**meta, "status": f"error: {error}"}
        if args.dry_run:
            say(f"{ev['id']} {arm}: isolation ok")
            return {**meta, "status": "dry run"}
        base_commit = commit_all(work, "arm")
        prompt = (
            ev["baseline_prompt"]
            if arm == "without" and plan.kind == "command"
            else ev["prompt"]
        )
        max_time = str(ev.get("max_time", args.max_time))
        start = time.time()
        exit_code = runner.capture(prompt, work, env, run_dir, OmpLimits(max_time, cap))
        metrics = session_metrics(run_dir / "session", prompt, plan.markers)
        cost = metrics["cost"]
        (run_dir / "final.md").write_text(metrics.pop("final"))
        # diff.patch is the judge's excerpt; replay saves the complete index and worktree changes.
        save_replay(work, run_dir, base_commit, ev)
        (run_dir / "diff.patch").write_text(changes(work, base_commit)[:400_000])
        checks = run_checks(work, env, ev, ev_root, base_commit)
        (run_dir / "checks.json").write_text(json.dumps(checks, indent=2))
        metrics = {
            **meta,
            "prompt": prompt,
            "exit_code": exit_code,
            "seconds": round(time.time() - start, 1),
            **metrics,
        }
        # report.py reads a number; the exact cost is in the ledger
        (run_dir / "metrics.json").write_text(
            json.dumps({**metrics, "cost": float(cost)}, indent=2)
        )
        say(
            f"{ev['id']} {arm} #{rep}: exit {exit_code}, ${cost:.2f}, {metrics['seconds']}s, checks {tally(checks)}"
            + (", touched the target's files" if metrics["touched_target"] else "")
        )
        return {
            **meta,
            "status": "done",
            "dir": str(run_dir.relative_to(runner.out)),
            "models": metrics["models"],
            "exit_code": exit_code,
            "undecided": sum(c["passed"] is None for c in checks),
        }
    finally:
        try:
            cleanup_run_work(work, keep=args.keep)
        finally:
            if not args.dry_run:
                runner.charge(cost, cap)


def eval_env(item: dict) -> dict[str, str]:
    env = item.get("env", {})
    if not isinstance(env, dict) or not all(
        isinstance(value, str) for value in env.values()
    ):
        sys.exit("eval env must be an object with string values")
    try:
        require_default_profile(
            env, "OMP_PROFILE", "PI_PROFILE", "PI_CODING_AGENT_DIR", "PI_CONFIG_DIR"
        )
    except ValueError as error:
        sys.exit(error)
    return env


def load_evals(path: Path) -> dict:
    data = json.loads(path.read_text())
    validate_evals(data)
    env = eval_env(data)
    items = [*data.get("evals", []), *data.get("triggers", [])]
    for item in items:
        for key in ("fixture", "setup", "repo", "rev", "history"):
            item.setdefault(key, data.get(key))
        item["env"] = {**env, **eval_env(item)}
    if problems := sorted({p for item in items if (p := repo_problem(item))}):
        sys.exit("\n".join(problems))
    return data


def repo_problem(item: dict) -> str | None:
    """A `repo` fixture must be a commit in a repository on this machine, before any run starts."""
    if item.get("repo") is None:
        return None
    rev = item.get("rev") or "HEAD"
    try:
        repo_commit(str(Path(item["repo"]).expanduser()), rev)
    except OSError, subprocess.CalledProcessError:
        return f"repo {item['repo']}: {rev} is not a commit in a git repository on this machine"
    return None


def nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def eval_errors(e: dict) -> list[str]:
    name = e.get("id")
    if not isinstance(name, str) or not SAFE_ID.fullmatch(name):
        return [f"{name!r}: id must be letters, digits, '.', '_' or '-'"]
    errors = [
        f"{name}: {key} must be a nonempty string"
        for key in ("prompt", "baseline_prompt", "category", "family", "origin")
        if (key == "prompt" or key in e) and not nonempty(e.get(key))
    ]
    if e.get("category") not in (None, *CATEGORIES):
        errors.append(f"{name}: category must be one of {', '.join(CATEGORIES)}")
    if e.get("category") == "boundary":
        if e.get("side") not in SIDES:
            errors.append(f"{name}: a boundary case needs side stop or proceed")
    elif "side" in e:
        errors.append(f"{name}: side is stop or proceed, on boundary cases only")
    if "max_time" in e and not is_duration(e["max_time"]):
        errors.append(
            f"{name}: max_time must be seconds or a duration such as 15m or 1h, at most 24h"
        )
    errors += source_errors(name, e)
    expectations, checks = e.get("expectations", []), e.get("checks", [])
    if not expectations and not checks:
        errors.append(
            f"{name}: an eval without a check or expectation cannot pass or fail"
        )
    if not isinstance(expectations, list) or not all(map(nonempty, expectations)):
        errors.append(f"{name}: expectations must be a list of nonempty strings")
    return errors + check_errors(name, checks)


def check_errors(name: str, checks: object) -> list[str]:
    if not isinstance(checks, list) or not all(
        isinstance(c, dict) and nonempty(c.get("name")) and nonempty(c.get("run"))
        for c in checks
    ):
        return [f"{name}: each check needs a nonempty name and run"]
    errors = []
    if len({c["name"] for c in checks}) != len(checks):
        errors.append(f"{name}: check names must be unique")
    if any("timeout" in c and not check_timeout(c["timeout"]) for c in checks):
        errors.append(
            f"{name}: a check timeout is a positive number of seconds, at most {MAX_SECONDS}"
        )
    return errors


def source_errors(label: str, item: dict) -> list[str]:
    """What prepare_work and the overlay read from an eval, a trigger query or the eval set's defaults."""
    errors = [
        f"{label}: {key} must be a nonempty string"
        for key in SOURCE_KEYS
        if item.get(key) is not None and not nonempty(item[key])
    ]
    if item.get("lsp") is not None and not isinstance(item["lsp"], bool):
        errors.append(f"{label}: lsp must be true or false")
    return errors


def query_key(query: str) -> str:
    """Queries that differ only in whitespace or case are one query."""
    return " ".join(query.split()).casefold()


def trigger_errors(triggers: list[dict]) -> list[str]:
    errors = [
        f"{q.get('query')!r}: should_trigger must be true or false"
        for q in triggers
        if not nonempty(q.get("query")) or not isinstance(q.get("should_trigger"), bool)
    ]
    seen: dict[str, int] = {}
    for q in triggers:
        if nonempty(q.get("query")):
            seen[query_key(q["query"])] = seen.get(query_key(q["query"]), 0) + 1
    if duplicates := sorted(k for k, n in seen.items() if n > 1):
        errors.append(
            "duplicate trigger queries (ignoring whitespace and case): "
            + "; ".join(map(repr, duplicates))
        )
    return errors


RULE_CASE_SOURCES = ("tool", "text", "thinking")


def rule_case_errors(cases: list[dict]) -> list[str]:
    """The fields `rules` reads from each rule case, in the types it reads them."""
    errors = []
    for i, case in enumerate(cases, 1):
        label = f"rule case {i}"
        if not isinstance(case.get("snippet"), str) or not case["snippet"]:
            errors.append(f"{label}: snippet must be a nonempty string")
        if "fires" in case and not isinstance(case["fires"], bool):
            errors.append(f"{label}: fires must be true or false")
        if case.get("source", "tool") not in RULE_CASE_SOURCES:
            errors.append(
                f"{label}: source must be one of {', '.join(RULE_CASE_SOURCES)}"
            )
        errors += [
            f"{label}: {key} must be a nonempty string"
            for key in ("tool", "path", "agent", "delivery")
            if key in case and not nonempty(case[key])
        ]
        delivered = case.get("delivered", [])
        if not isinstance(delivered, list) or not all(map(nonempty, delivered)):
            errors.append(f"{label}: delivered must be a list of rule names")
        if "transcript" in case and not nonempty(case["transcript"]):
            errors.append(f"{label}: transcript must be a nonempty string")
        line = case.get("line", 1)
        if isinstance(line, bool) or not isinstance(line, int) or line < 1:
            errors.append(f"{label}: line must be a positive whole number")
    return errors


def object_list(data: dict, key: str) -> list[dict]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        sys.exit(f"{key} must be a list of objects")
    return value


def validate_evals(data: object) -> None:
    """Refuse what the runner and report would misread, in the whole file before any split is chosen."""
    if not isinstance(data, dict):
        sys.exit("an eval set is a JSON object")
    evals, triggers = object_list(data, "evals"), object_list(data, "triggers")
    errors = [error for e in evals for error in eval_errors(e)]
    errors += rule_case_errors(object_list(data, "rule_cases"))
    ids = [e["id"] for e in evals if isinstance(e.get("id"), str)]
    if len(ids) != len(set(ids)):
        errors.append("eval ids must be unique")
    errors += trigger_errors(triggers)
    errors += [
        f"{item.get('id') or item.get('query')}: split must be train or test"
        for item in [*evals, *triggers]
        if item.get("split", "train") not in SPLITS
    ]
    splits: dict[str, set[str]] = {}
    for e in evals:
        if nonempty(e.get("family")) and e.get("split", "train") in SPLITS:
            splits.setdefault(e["family"], set()).add(e.get("split", "train"))
    if leaks := sorted(f for f, s in splits.items() if len(s) > 1):
        errors.append(
            f"family split across train and test: {', '.join(leaks)}; keep a family in one split"
        )
    if not isinstance(data.get("test_spent", False), bool):
        errors.append("test_spent must be true or false")
    errors += source_errors("eval set", data)
    for q in triggers:
        errors += source_errors(repr(q.get("query")), q)
    if errors:
        sys.exit("\n".join(errors))


def composition(data: dict, selected: list[dict]) -> list[str]:
    """Counts by category, split and trigger side, then each gap from the composition evals.md asks for,
    and a warning when the selected cases include a test split that already decided a change."""
    lines = case_composition(data["evals"]) if data.get("evals") else []
    if triggers := data.get("triggers"):
        lines += trigger_composition(triggers)
    if data.get("test_spent") and any(
        item.get("split", "train") == "test" for item in selected
    ):
        lines.append(
            "warning: the test split already decided a change; move its cases and queries to train and add fresh ones"
        )
    return lines


def trigger_composition(triggers: list[dict]) -> list[str]:
    sides = {
        side: [q.get("split", "train") for q in triggers if q["should_trigger"] is side]
        for side in (True, False)
    }
    lines = [
        "triggers (train/test): "
        + ", ".join(
            f"{label} {s.count('train')}/{s.count('test')}"
            for label, s in (("should load", sides[True]), ("near miss", sides[False]))
        )
    ]
    low, high = TRIGGER_TEST_SHARE
    for label, s in (("should-load", sides[True]), ("near-miss", sides[False])):
        if len(s) < MIN_TRIGGER_QUERIES:
            lines.append(
                f"warning: {len(s)} {label} queries of at least {MIN_TRIGGER_QUERIES}"
            )
        missing = [split for split in SPLITS if s and split not in s]
        lines += [f"warning: no {label} query in {split}" for split in missing]
        share = s.count("test") / len(s) if s else 0.0
        if s and not missing and not low <= share <= high:
            lines.append(
                f"warning: {share:.0%} of {label} queries are in test, outside {low:.0%}-{high:.0%}"
            )
    return lines


def case_composition(evals: list[dict]) -> list[str]:
    counts: dict[tuple[str, str], int] = {}
    for e in evals:
        key = (e.get("category") or "unclassified", e.get("split", "train"))
        counts[key] = counts.get(key, 0) + 1
    names = [
        *CATEGORIES,
        *(["unclassified"] if any(k[0] == "unclassified" for k in counts) else []),
    ]
    lines = [
        "composition (train/test): "
        + ", ".join(
            f"{c} {counts.get((c, 'train'), 0)}/{counts.get((c, 'test'), 0)}"
            for c in names
        )
    ]
    if len(evals) < MIN_CASES:
        lines.append(f"warning: {len(evals)} cases of at least {MIN_CASES}")
    if (trained := counts_in(counts, "train")) < MIN_TRAIN_CASES:
        lines.append(f"warning: {trained} train cases of at least {MIN_TRAIN_CASES}")
    if (held := counts_in(counts, "test")) < MIN_TEST_CASES:
        lines.append(f"warning: {held} test cases of at least {MIN_TEST_CASES}")
    for category, minimum in CATEGORIES.items():
        n = counts.get((category, "train"), 0) + counts.get((category, "test"), 0)
        if n < minimum:
            lines.append(
                f"warning: {category} has {n} of at least {minimum} cases"
                + (
                    " (none only when the guidance has no stop, ask or no-op rule)"
                    if category == "boundary"
                    else ""
                )
            )
        lines += [
            f"warning: {category} has no {split} case"
            for split in SPLITS
            if n and not counts.get((category, split))
        ]
    if unclassified := sum(n for (c, _), n in counts.items() if c == "unclassified"):
        lines.append(f"warning: {unclassified} evals have no category")
    if unpaired := unpaired_boundary(evals):
        lines.append(
            "warning: boundary cases without a stop and a proceed side in their family: "
            + ", ".join(unpaired)
        )
    return lines


def unpaired_boundary(evals: list[dict]) -> list[str]:
    """Boundary cases whose family lacks a stop or a proceed side."""
    families: dict[str, set[str]] = {}
    for e in evals:
        if e.get("category") == "boundary" and e.get("family"):
            families.setdefault(e["family"], set()).add(e["side"])
    return sorted(
        {
            e["id"]
            for e in evals
            if e.get("category") == "boundary"
            and not set(SIDES) <= families.get(e.get("family"), set())
        }
    )


def counts_in(counts: dict[tuple[str, str], int], split: str) -> int:
    return sum(n for (_, s), n in counts.items() if s == split)


SCRIPT_REFERENCE = re.compile(
    r"\$(?:\{(TRIAL_SCRIPTS|EVAL_SET_DIR)\}|(TRIAL_SCRIPTS|EVAL_SET_DIR)(?!\w))/([^$`]+)",
    re.ASCII,
)
REACHES_TRIAL_SCRIPTS = b"TRIAL_SCRIPTS"


@functools.cache
def trial_imports(scripts: Path) -> re.Pattern[bytes]:
    """An import of one of the trial scripts' modules (trial, report, ...)."""
    stems = sorted(
        p.stem for p in scripts.glob("*.py") if not p.stem.startswith("test_")
    )
    names = b"|".join(re.escape(s.encode()) for s in stems) or b"(?!)"
    return re.compile(rb"^\s*(?:from|import)\s+(?:" + names + rb")\b", re.MULTILINE)


def reaches_trial_scripts(data: bytes) -> bool:
    """Whether a script can run the trial scripts: it names $TRIAL_SCRIPTS or imports one."""
    return REACHES_TRIAL_SCRIPTS in data or bool(trial_imports(SCRIPTS).search(data))


def check_id(check: dict, eval_set: Path) -> str:
    """Identity of a check: its command, timeout, and every script it calls through $TRIAL_SCRIPTS or $EVAL_SET_DIR.

    A changed command, or a changed checker under the same command, is another criterion.
    """
    definition = json.dumps(
        [check["run"], check.get("timeout", 600), script_hashes(check["run"], eval_set)]
    )
    return hashlib.sha256(definition.encode()).hexdigest()[:12]


def script_hashes(command: str, eval_set: Path) -> list[str]:
    """The contents of every script a command calls through $TRIAL_SCRIPTS or $EVAL_SET_DIR,
    with the files beside it that it names or imports, and theirs in turn; and the trial
    scripts when one of them reaches them."""
    roots = {"TRIAL_SCRIPTS": SCRIPTS, "EVAL_SET_DIR": eval_set}
    hashes, reaches = [], False
    for word in shell_words(command):
        for braced, bare, rel in SCRIPT_REFERENCE.findall(word):
            path = roots[braced or bare] / rel
            if not path.is_file():
                hashes.append("missing")
                continue
            for i, (script, data) in enumerate(reached_scripts(path)):
                digest = hashlib.sha256(data).hexdigest()
                hashes.append(digest if i == 0 else f"{script.name}={digest}")
                reaches = reaches or reaches_trial_scripts(data)
    return [*hashes, trial_scripts_id()] if reaches else hashes


def reached_scripts(script: Path) -> list[tuple[Path, bytes]]:
    """The script, then each file beside it that a reached file loads (by file name, or as an
    imported module), with their contents."""
    reached: dict[Path, bytes] = {}
    todo = [script]
    while todo:
        path = todo.pop()
        if path in reached:
            continue
        reached[path] = data = path.read_bytes()
        files, modules = script_references(path, data)
        todo += [
            sibling
            for sibling in sorted(path.parent.iterdir(), reverse=True)
            if sibling.is_file()
            and sibling not in reached
            and (
                sibling.name in files
                or (sibling.suffix == ".py" and sibling.stem in modules)
            )
        ]
    return list(reached.items())


def script_references(path: Path, data: bytes) -> tuple[set[str], set[str]]:
    """(file names, module names) a script can load. Python: strings it passes to a call or
    joins into a path (`with_name("description.py")`, `root / "x.py"`) and its imports, so prose
    or a lookup table naming a file is no load; any other script: every word."""
    if path.suffix == ".py":
        try:
            tree = ast.parse(data)
        except SyntaxError, ValueError:  # not Python after all: read it as words
            tree = None
        if tree is not None:
            nodes = list(ast.walk(tree))
            return set().union(*map(loaded_strings, nodes)), {
                name.split(".")[0] for node in nodes for name in imported(node)
            }
    return set(re.findall(r"[\w.-]+", data.decode(errors="replace"))), set()


def loaded_strings(node: ast.AST) -> set[str]:
    """String literals a node passes as call arguments or joins with `/`, lists included."""
    if isinstance(node, ast.Call):
        operands = [*node.args, *(keyword.value for keyword in node.keywords)]
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        operands = [node.left, node.right]
    else:
        return set()
    items = [
        item
        for operand in operands
        for item in (
            operand.elts if isinstance(operand, ast.List | ast.Tuple) else [operand]
        )
    ]
    return {
        item.value
        for item in items
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    }


def imported(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom) and node.module:
        return [node.module]
    return []


def shell_words(command: str) -> list[str]:
    """The command's words after quote removal, as the shell splits them (`"$EVAL_SET_DIR/a b.sh"`
    and `"${EVAL_SET_DIR}"/a.sh` each name one path); its blank-separated text when the quoting
    is unbalanced and the shell would refuse it anyway."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()")
    lexer.whitespace_split = True
    lexer.commenters = ""  # `${VAR##*:}` is no comment
    try:
        return list(lexer)
    except ValueError:  # unbalanced quotes
        return command.split()


@functools.cache
def trial_scripts_id() -> str:
    """What a script reaching $TRIAL_SCRIPTS can import: every module there but the tests."""
    return hashlib.sha256(
        json.dumps(
            [
                [path.name, hashlib.sha256(path.read_bytes()).hexdigest()]
                for path in sorted(SCRIPTS.glob("*.py"))
                if not path.name.startswith("test_")
            ]
        ).encode()
    ).hexdigest()[:12]


def case_spec(e: dict, eval_set: Path, max_time: str | None = None) -> dict:
    """What the report needs of one eval: its plan, every criterion it must score, its category,
    and every other key that shapes the session or its checks (the environment as its hash,
    the starting files as `source`).

    `max_time` is the invocation's --max-time, which applies when the eval sets none.
    """
    return {
        **{
            k: e.get(k)
            for k in (
                "prompt",
                "baseline_prompt",
                "expectations",
                "category",
                "family",
                "side",
                "fixture",
                "repo",
                "rev",
                "setup",
                "history",
                "lsp",
            )
        },
        "source": source_id(e, eval_set),
        "setup_scripts": setup_identity(e, eval_set),
        "split": e.get("split", "train"),
        "max_time": e.get("max_time", max_time),
        "env": eval_env_hash(e),
        "checks": check_specs(e, eval_set),
    }


def check_specs(e: dict, eval_set: Path) -> list[dict]:
    return [
        {"name": c["name"], "id": check_id(c, eval_set)} for c in e.get("checks", [])
    ]


def source_id(e: dict, eval_set: Path) -> str | None:
    """What a trial copy starts from, as prepare_work builds it: a repo's commit, or a fixture's contents."""
    if (repo := e.get("repo")) is not None:
        return repo_commit(str(Path(repo).expanduser()), e.get("rev") or "HEAD")
    if fixture := e.get("fixture"):
        return fixture_id(eval_set / fixture)
    return None


@functools.cache
def repo_commit(repo: str, rev: str) -> str:
    return git(Path(repo), "rev-parse", "--verify", f"{rev}^{{commit}}").strip()


@functools.cache
def fixture_id(fixture: Path) -> str:
    """Everything prepare_work copies from a fixture (all but .git), with the trial scripts when
    a fixture file reaches $TRIAL_SCRIPTS (setup runs it with that variable set).

    Cached: evals sharing a fixture hash it once per invocation.
    """
    return tree_id(fixture, frozenset({".git"}), frozenset())


def setup_identity(e: dict, eval_set: Path) -> list[str]:
    """What a setup command can read beyond the trial copy: the whole eval set when it uses
    $EVAL_SET_DIR (a `cd`, a copied directory or a script called by a script reads any of it),
    the trial scripts when it uses $TRIAL_SCRIPTS."""
    setup = e.get("setup") or ""
    return [
        *([eval_set_id(eval_set, e.get("fixture"))] if "EVAL_SET_DIR" in setup else []),
        *([trial_scripts_id()] if "TRIAL_SCRIPTS" in setup else []),
    ]


@functools.cache
def eval_set_id(eval_set: Path, fixture: str | None) -> str:
    """The eval set's directory as a setup reads it, evals.json and holdout sets included (a
    setup may copy them); without the case's fixture (its `source`) and caches that running
    checks rewrites."""
    return tree_id(
        eval_set,
        frozenset(CACHE_DIRS),
        frozenset({str(Path(fixture))} if fixture else ()),
    )


def tree_id(root: Path, skip_names: frozenset[str], skip_paths: frozenset[str]) -> str:
    """Each path under `root` with its mode, a file's bytes, a symlink's target, empty
    directories included; names in `skip_names` (at any depth) and paths in `skip_paths`
    (relative to `root`) left out. A file that reaches $TRIAL_SCRIPTS adds the trial scripts."""
    entries, reaches = [], False
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        entries.append(tree_entry(root, base)[0])
        names = sorted(
            n
            for n in (*dirnames, *filenames)
            if n not in skip_names
            and str((base / n).relative_to(root)) not in skip_paths
        )
        # copytree(symlinks=True) copies a linked directory as a link: record it, do not walk it.
        dirnames[:] = [
            n for n in names if n in dirnames and not (base / n).is_symlink()
        ]
        for name in names:
            if name not in dirnames:
                entry, script = tree_entry(root, base / name)
                entries.append(entry)
                reaches = reaches or script
    if reaches:
        entries.append(["$TRIAL_SCRIPTS", trial_scripts_id()])
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest()[:12]


def tree_entry(root: Path, path: Path) -> tuple[list, bool]:
    """One path's identity, and whether it is a file that reaches $TRIAL_SCRIPTS."""
    rel = str(path.relative_to(root))
    if path.is_symlink():
        return [rel, "link", str(path.readlink())], False
    mode = stat.S_IMODE(path.stat().st_mode)
    if path.is_dir():
        return [rel, "dir", mode], False
    data = path.read_bytes()
    return [
        rel,
        "file",
        mode,
        hashlib.sha256(data).hexdigest(),
    ], reaches_trial_scripts(data)


def money(text: str, *, minimum: Decimal, what: str) -> Decimal:
    """An amount of USD parsed exactly (never through a float), at least `minimum`."""
    try:
        value = Decimal(text.strip())
    except InvalidOperation:
        value = Decimal("NaN")
    if not value.is_finite() or value < minimum:
        msg = f"{what} is a finite amount of at least ${minimum:.2f}"
        raise argparse.ArgumentTypeError(msg)
    return value


def usd(text: str) -> Decimal:
    return money(text, minimum=Decimal(0), what="a budget")


def dollars(amount: object) -> Decimal:
    """An exact amount of USD; a float by its shortest repr, so 0.15 - 0.10 is 0.05."""
    return Decimal(str(amount))


def cost_cap(text: str) -> Decimal:
    """--max-cost: at least what a run needs to get past its first request."""
    return money(text, minimum=MIN_RUN_BUDGET, what="a cost cap")


def prepare_args(args: argparse.Namespace) -> None:
    """Absolute paths (trials run elsewhere and overlays name them); refuse paid trials inside a trial."""
    for key in ("target", "evals", "out"):
        setattr(args, key, getattr(args, key).resolve())
    if not getattr(args, "dry_run", False):
        if os.environ.get("OMP_TRIAL"):
            sys.exit(
                "this session is itself a trial: paid trials inside it are refused; use --dry-run or report the plan"
            )
        if not args.model or not args.model.strip():
            sys.exit("paid trials require --model")


def select_evals(args: argparse.Namespace, data: dict) -> tuple[list[dict], int]:
    """The evals this invocation runs, and how many the chosen split holds before --eval and --limit."""
    every = data.get("evals", [])
    eligible = [
        e for e in every if args.split == "all" or e.get("split", "train") == args.split
    ]
    if args.eval:
        if unknown := sorted(set(args.eval) - {e["id"] for e in every}):
            sys.exit(f"unknown --eval id: {', '.join(unknown)}")
        if outside := sorted(set(args.eval) - {e["id"] for e in eligible}):
            sys.exit(f"--eval {', '.join(outside)}: not in split {args.split}")
    selected = [e for e in eligible if not args.eval or e["id"] in args.eval]
    if not selected[: args.limit]:
        sys.exit(f"no evals selected for split {args.split}")
    return selected[: args.limit], len(eligible)


def dry_run_line(args: argparse.Namespace, arms: Sequence[str], count: str) -> str:
    """The line `transcript.py dry-run` accepts as proof of a passing dry run."""
    return (
        f"dry run ok: target={args.target} evals={args.evals} split={args.split} "
        f"arms={','.join(arms)} {count}"
    )


def print_check_metrics(out: Path, arms: list[str], results: list[dict]) -> None:
    """METRIC checks_<arm>, scored as report.py scores it."""
    import report  # noqa: PLC0415 - report imports trial, so a top-level import is circular

    for arm in arms:
        runs = [
            json.loads((out / r["dir"] / "checks.json").read_text())
            for r in results
            if r["arm"] == arm
        ]
        if (rate := report.checks_rate(runs)) is not None:
            name = arm_key(arm, "_", r"\w")
            print(f"METRIC checks_{name}={rate:.4f}")


def cmd_run(args: argparse.Namespace) -> None:
    prepare_args(args)
    data = load_evals(args.evals)
    evals, eligible = select_evals(args, data)
    print("\n".join(composition(data, evals)))
    runner = Runner(args, args.out)
    runner.claim()
    try:
        run_iteration(args, runner, data, (evals, eligible))
    finally:
        runner.release()


def run_iteration(
    args: argparse.Namespace,
    runner: Runner,
    data: dict,
    selection: tuple[list[dict], int],
) -> None:
    evals, eligible = selection
    arms = args.arm or ["without", "with"]
    plan = Plan(args, arms)
    if (
        plan.kind == "command"
        and "without" in arms
        and any(not e.get("baseline_prompt") for e in evals)
    ):
        sys.exit("a command's without arm needs a baseline_prompt in every eval")
    reps = 1 if args.dry_run else args.reps  # isolation is the same in every rep
    jobs = [(e, arm, rep) for e in evals for rep in range(1, reps + 1) for arm in arms]
    print(
        f"{plan.kind} {plan.name}: {len(evals)} evals x {len(arms)} arms x {reps} reps = {len(jobs)} runs; {runner.budget_line()}"
    )
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(
            pool.map(
                lambda job: run_one(runner, plan, args.evals.parent, job),
                jobs,
            )
        )
    index = {
        "target": str(args.target),
        "kind": plan.kind,
        "name": plan.name,
        "arms": arms,
        "model": args.model,
        "references": [str(p) for p in plan.references],
        "hidden_skills": list(plan.hide_skills),
        "hidden_rules": list(plan.hide_rules),
        "arms_setup": {
            "hidden_skills": list(plan.hide_skills),
            "hidden_rules": list(plan.hide_rules),
        },
        "test_spent": data.get("test_spent", False),
        "eligible": eligible,
        "evals": {
            e["id"]: case_spec(e, args.evals.parent, args.max_time) for e in evals
        },
        "runs": results,
        "spent": float(round(runner.spent, 4)),
        "stopped": runner.stopped,
    }
    (args.out / "index.json").write_text(json.dumps(index, indent=2))
    if args.dry_run:
        if not runner.stopped:
            say(dry_run_line(args, arms, f"cases={len(evals)}/{eligible}"))
    elif reason := metric_blocker(results) or runner.stopped:
        print(f"Check metrics withheld: {reason}")
    else:
        print_check_metrics(args.out, arms, results)
    if runner.stopped or not args.dry_run:
        runner.finish()


def frozen_arm_source(arms_dir: Path, target: Path, arm: str) -> Path | None:
    if arm == "without":
        return None
    if arm == "with":
        source = arms_dir / "with" / target.name
        if source.exists():
            return source
    elif arm.startswith("old="):
        other = arm[4:].partition(":")[2]
        # Runs saved before predecessor paths got a digest used the bare sanitized name.
        legacy = arms_dir / f"old-{re.sub(r'[^\w.-]', '_', arm[4:])}"
        for root in dict.fromkeys([old_arm_dir(arms_dir, arm[4:]), legacy]):
            if other and (source := root / other).exists():
                return source
            # git archive kept the path relative to its repository, not its absolute path.
            for i in range(1, len(target.parts)):
                source = root.joinpath(*target.parts[i:])
                if source.exists():
                    return source
    msg = f"cannot find the frozen {arm} arm for {target}"
    raise ValueError(msg)


def read_replay(run_dir: Path, case: dict) -> dict:
    replay_file = run_dir / "replay.json"
    if not replay_file.is_file():
        msg = "no replay.json (run predates it); rerun this iteration instead"
        raise ValueError(msg)
    replay = json.loads(replay_file.read_text())
    if replay["head_moved"]:
        msg = "the agent moved HEAD; rerun this iteration instead"
        raise ValueError(msg)
    if replay["env"] != eval_env_hash(case):
        msg = "the eval environment changed; rerun this iteration instead"
        raise ValueError(msg)
    if not (run_dir / "replay.patch").is_file():
        msg = "no complete replay.patch (run predates it); rerun this iteration instead"
        raise ValueError(msg)
    return replay


def apply_replay(work: Path, run_dir: Path, replay: dict) -> str:
    """Rebuild the run's working tree; return the arm commit, the replay's TRIAL_BASE."""
    base = commit_all(work, "arm")
    tree = git(work, "rev-parse", f"{base}^{{tree}}").strip()
    if replay["tree"] != tree:
        msg = "the rebuilt fixture differs from the run's starting tree; rerun this iteration"
        raise ValueError(msg)
    if replay["staged"]:
        git(
            work,
            "apply",
            "--index",
            "--whitespace=nowarn",
            str(run_dir / "staged.patch"),
        )
    patch = run_dir / "replay.patch"
    if patch.stat().st_size:
        git(work, "apply", "--whitespace=nowarn", str(patch))
    return base


class Recheck:
    def __init__(self, iteration: Path, evals_path: Path, index: dict) -> None:
        self.iteration = iteration
        self.eval_root = evals_path.parent
        self.cases = {case["id"]: case for case in load_evals(evals_path)["evals"]}
        self.kind, self.name = index["kind"], index["name"]
        self.target = Path(index["target"])
        self.base = {"mcpServers": user_mcp_servers()}
        self.index = index

    def prepare_overlay(self, work: Path, case: dict, arm: Arm, settings: dict) -> dict:
        overlay = work.parent / "overlay.json"
        env = case_env(work, overlay, case)
        agent = (
            AGENT_DIR
            if case.get("history") is None
            else Path(env["PI_CODING_AGENT_DIR"])
        )
        installed = install(arm, work, work.parent / "arm", agent / "skills", self.base)
        if self.kind == "skill":
            settings["skills"]["customDirectories"][0] = installed["skills"][
                "customDirectories"
            ][0]
        overlay.write_text(json.dumps(settings, indent=2))
        return env

    def checks_for(self, run: dict) -> tuple[Path, list[dict], list[dict]]:
        case = self.cases.get(run["eval"])
        if case is None:
            msg = "eval missing from the current set"
            raise ValueError(msg)
        run_dir = (self.iteration / run["dir"]).resolve()
        if run_dir == self.iteration or not run_dir.is_relative_to(self.iteration):
            msg = "run directory must stay inside the iteration"
            raise ValueError(msg)
        replay = read_replay(run_dir, case)
        old = json.loads((run_dir / "checks.json").read_text())
        settings = json.loads((run_dir / "overlay.json").read_text())
        source = frozen_arm_source(self.iteration / "arms", self.target, run["arm"])
        work = prepare_work(case, self.eval_root)
        try:
            hide_skills, hide_rules = (
                self.hidden_in_without() if source is None else ((), ())
            )
            arm = Arm(self.kind, self.name, source, hide_skills, hide_rules)
            env = self.prepare_overlay(work, case, arm, settings)
            base = apply_replay(work, run_dir, replay)
            for artifact in ("final.md", "events.jsonl"):
                shutil.copyfile(run_dir / artifact, work.parent / artifact)
            if (run_dir / "session").is_dir():  # omp may exit before writing a session
                shutil.copytree(
                    run_dir / "session", work.parent / "session", symlinks=True
                )
            checks = run_checks(work, env, case, self.eval_root, base)
        finally:
            shutil.rmtree(work.parent)
        return run_dir, old, checks

    def hidden_in_without(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """User skills and rules the without arm hid; older indexes list both in one field."""
        merged = self.index.get("hidden_in_without", [])
        return (
            tuple(self.index.get("hidden_skills", merged)),
            tuple(self.index.get("hidden_rules", ())),
        )


def cmd_recheck(args: argparse.Namespace) -> None:
    iteration = args.iteration.resolve()
    index = json.loads((iteration / "index.json").read_text())
    recheck = Recheck(iteration, args.evals.resolve(), index)
    updates = []
    failed = False
    for run in index["runs"]:
        if run["status"] != "done":
            continue
        label = f"{run['eval']} {run['arm']} #{run['rep']}"
        try:
            run_dir, old, checks = recheck.checks_for(run)
            updates.append((run_dir, label, old, checks))
        except (
            ValueError,
            OSError,
            sqlite3.Error,
            subprocess.SubprocessError,
        ) as error:
            failed = True
            detail = (
                error.stderr
                if isinstance(error, subprocess.CalledProcessError)
                else None
            )
            print(f"{label}: {detail.strip() if detail else error}", file=sys.stderr)
    if failed:
        sys.exit(1)
    for run_dir, label, old, checks in updates:
        (run_dir / "checks.json").write_text(json.dumps(checks, indent=2))
        (run_dir / "grading.json").unlink(missing_ok=True)
        print(f"{label}: checks {tally(old)} -> {tally(checks)}")
    if updates:
        for ev, spec in index["evals"].items():
            if ev in recheck.cases:
                spec["checks"] = check_specs(recheck.cases[ev], recheck.eval_root)
        (iteration / "index.json").write_text(json.dumps(index, indent=2))
        for artifact in ("benchmark.json", "benchmark.md", "report.html"):
            (iteration / artifact).unlink(missing_ok=True)
        print("Checks updated; rerun grading and report.")


class TriggerProbe:
    def __init__(self, target: tuple[str, str], max_tool_calls: int) -> None:
        self.target = target
        self.max_tool_calls = max_tool_calls
        self.triggered = False
        self.calls = 0
        self.loaded: list[str] = []
        self.models: set[str] = set()
        self.pending: dict[str, tuple[str, str]] = {}

    def reached_limit(self) -> bool:
        return self.triggered or (
            self.calls >= self.max_tool_calls and not self.pending
        )

    def record_message(self, message: dict) -> None:
        if message.get("role") == "assistant":
            if model := assistant_model(message):
                self.models.add(model)
            for call in message.get("content") or []:
                if call.get("type") != "toolCall" or self.calls >= self.max_tool_calls:
                    continue
                self.calls += 1
                if read := guidance_read(call):
                    self.pending[call["id"]] = read
        elif message.get("role") == "toolResult" and (
            read := successful_read(message, self.pending)
        ):
            scheme, name = read
            if scheme == "skill" and name not in self.loaded:
                self.loaded.append(name)
            self.triggered = self.triggered or read == self.target

    def listen(self, proc: subprocess.Popen) -> int:
        assert proc.stdout is not None  # noqa: S101 - Runner.omp always opens stdout with PIPE.
        for event in json_events(proc.stdout):
            if event.get("type") != "message_end":
                continue
            self.record_message(event.get("message") or {})
            if self.reached_limit():
                proc.kill()
                break
        return proc.wait()


def probe_trigger(runner: Runner, plan: Plan, job: tuple[int, dict, int]) -> dict:
    i, query, rep = job
    meta = {"query": i, "rep": rep}
    cap = runner.admit()
    if cap is None:
        return {**meta, "status": f"skipped: {runner.stopped}"}
    args = runner.args
    run_dir = args.out / "triggers" / args.split / f"q{i}-{rep}"
    work = None
    cost = Decimal(0)
    try:
        shutil.rmtree(run_dir, ignore_errors=True)
        run_dir.mkdir(parents=True)
        try:
            work = prepare_work(query, args.evals.parent)
        except (OSError, subprocess.SubprocessError) as error:
            runner.stop(f"fixture or setup failed (q{i}): {error}")
            return {**meta, "status": f"error: {error}"}
        try:
            env = plan.preflight(runner, args.arm, work, run_dir, query)
        except (
            ValueError,
            OSError,
            sqlite3.Error,
            subprocess.SubprocessError,
        ) as error:
            runner.stop(f"isolation failed: {error}")
            return {**meta, "status": f"error: {error}"}
        proc = runner.omp(
            query["query"],
            work,
            env,
            run_dir / "session",
            OmpLimits(args.max_time, cap),
        )
        probe = TriggerProbe((plan.kind, plan.name), args.max_tool_calls)
        exit_code = probe.listen(proc)
        cost = session_metrics(run_dir / "session", query["query"])["cost"]
        meta["models"] = sorted(probe.models)
        if exit_code and not probe.reached_limit():
            return {**meta, "status": f"error: omp exited {exit_code}"}
        return {
            **meta,
            "status": "done",
            "triggered": probe.triggered,
            "loaded": probe.loaded,
            "cost": float(cost),
        }
    finally:
        try:
            cleanup_run_work(work, keep=False)
        finally:
            runner.charge(cost, cap)


def query_verdict(probes: list[dict], reps: int) -> str:
    """loaded or unloaded by a strict majority of the planned reps, otherwise inconclusive."""
    done = [r for r in probes if r["status"] == "done"]
    loads = sum(r["triggered"] for r in done)
    if loads * 2 > reps:
        return "loaded"
    if (len(done) - loads) * 2 > reps:
        return "unloaded"
    return "inconclusive"


def report_triggers(
    runner: Runner, name: str, queries: list[dict], results: list[dict]
) -> None:
    args = runner.args
    rows = []
    for i, q in enumerate(queries):
        probes = [r for r in results if r["query"] == i]
        done = [r for r in probes if r["status"] == "done"]
        verdict = query_verdict(probes, args.reps)
        ok = verdict == ("loaded" if q["should_trigger"] else "unloaded")
        orders = [" > ".join(r["loaded"]) or "none" for r in done]
        rows.append(
            {
                "query": q["query"],
                "should_trigger": q["should_trigger"],
                "verdict": verdict,
                "runs": len(done),
                "correct": ok,
                "loaded": orders,
                "probes": probes,
            }
        )
        mark = "ok  " if ok else ("??  " if verdict == "inconclusive" else "MISS")
        print(
            f"{mark} {sum(r['triggered'] for r in done)}/{args.reps} loaded, should={q['should_trigger']}: {q['query'][:90]}"
            + ("" if ok else f"\n     skills loaded, in order: {' | '.join(orders)}")
        )
    sides = {
        side: [r for r in rows if r["should_trigger"] is side] for side in (True, False)
    }
    counts = {
        side: {
            "correct": sum(r["correct"] for r in s),
            "inconclusive": sum(r["verdict"] == "inconclusive" for r in s),
            "of": len(s),
        }
        for side, s in sides.items()
    }
    print(
        f"Should load: {counts[True]['correct']}/{counts[True]['of']} loaded, "
        f"{counts[True]['inconclusive']} inconclusive; near misses: "
        f"{counts[False]['correct']}/{counts[False]['of']} stayed unloaded, "
        f"{counts[False]['inconclusive']} inconclusive"
    )
    models = observed_models([r for r in results if r["status"] == "done"])
    print(f"Models: {', '.join(models) or 'unknown'}")
    withheld = trigger_withheld(runner, results, rows)
    accuracy = sum(r["correct"] for r in rows) / len(rows)
    (args.out / f"triggers-{args.split}.json").write_text(
        json.dumps(
            {
                "target": name,
                "arm": args.arm,
                "split": args.split,
                "accuracy": None if withheld else accuracy,
                "withheld": withheld,
                "should_load": counts[True],
                "near_misses": counts[False],
                "models": models,
                "queries": rows,
                "spent": float(runner.spent),
            },
            indent=2,
        )
    )
    if withheld:
        print(f"Trigger accuracy metric withheld: {withheld}")
    else:
        print(f"METRIC trigger_accuracy_{args.split}={accuracy:.4f}")


def trigger_withheld(
    runner: Runner, results: list[dict], rows: list[dict]
) -> str | None:
    """Why the accuracy would mislead: unfinished or mixed runs, a side with no verdict, or an undecided query."""
    undecided = [
        label
        for side, label in ((True, "should-load"), (False, "near-miss"))
        if all(
            r["verdict"] == "inconclusive" for r in rows if r["should_trigger"] is side
        )
    ]
    return (
        metric_blocker(results)
        or runner.stopped
        or (f"no conclusive {' or '.join(undecided)} query" if undecided else None)
        or (
            "inconclusive queries"
            if any(r["verdict"] == "inconclusive" for r in rows)
            else None
        )
    )


def preflight_triggers(runner: Runner, plan: Plan, queries: list[dict]) -> None:
    """Free check of each query's fixture and isolation: no model calls."""
    args = runner.args
    for i, query in enumerate(queries):
        run_dir = args.out / "triggers" / args.split / f"q{i}-dry-run"
        shutil.rmtree(run_dir, ignore_errors=True)
        run_dir.mkdir(parents=True)
        work = None
        try:
            work = prepare_work(query, args.evals.parent)
            plan.preflight(runner, args.arm, work, run_dir, query)
            print(f"q{i} {args.arm}: isolation ok")
        except (
            ValueError,
            OSError,
            sqlite3.Error,
            subprocess.SubprocessError,
        ) as error:
            runner.stop(f"isolation failed: {error}")
            print(f"q{i} {args.arm}: isolation failed: {error}")
            return
        finally:
            cleanup_run_work(work, keep=False)


def cmd_triggers(args: argparse.Namespace) -> None:
    prepare_args(args)
    kind, name = target_kind(args.target)
    if kind == "command":
        sys.exit("commands are started by the user; they have no trigger to test")
    if args.arm == "without":
        sys.exit(
            "triggers measure whether the agent loads the target: use --arm with or old=<git-rev>"
        )
    data = load_evals(args.evals)
    queries = [
        q
        for q in data.get("triggers", [])
        if args.split == "all" or q.get("split", "train") == args.split
    ]
    if not queries:
        sys.exit(f"no trigger queries for split {args.split}")
    print("\n".join(composition(data, queries)))
    runner = Runner(args, args.out)
    runner.claim()
    try:
        trigger_iteration(runner, (kind, name), queries)
    finally:
        runner.release()


def trigger_iteration(
    runner: Runner, target: tuple[str, str], queries: list[dict]
) -> None:
    args = runner.args
    kind, name = target
    plan = Plan(args, [args.arm])
    source = plan.sources[args.arm]
    if source is None or (reason := unlisted(kind, source)):
        shutil.rmtree(args.out / "arms")  # nothing ran: --out stays reusable
        sys.exit(f"{args.arm} arm: {reason if source else 'no target installed'}")
    if kind == "skill":
        hint, origin, _ = skill_hint(source / "SKILL.md")
        print(f"hint ({args.arm}): {hint}  [{origin}]")
    if args.dry_run:
        preflight_triggers(runner, plan, queries)
        if runner.stopped:
            runner.finish()
        else:
            say(
                dry_run_line(args, [args.arm], f"queries={len(queries)}/{len(queries)}")
            )
        return
    jobs = [
        (i, q, rep) for i, q in enumerate(queries) for rep in range(1, args.reps + 1)
    ]
    print(
        f"{len(queries)} queries x {args.reps} reps = {len(jobs)} runs ({args.split}); {runner.budget_line()}"
    )
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(lambda job: probe_trigger(runner, plan, job), jobs))
    report_triggers(runner, name, queries, results)
    runner.finish()


RULE_CASE_ENVELOPE = re.compile(
    r"^(?:\[[^\]\r\n]+#[0-9A-F]{4}\]|\*\*\* (?:Begin Patch|(?:Update|Add) File: [^\r\n]+)|"
    r"PUT (?:[1-9]\d*(?:\.=[1-9]\d*|\*)|[<>][1-9]\d*|>[1-9]\d*\*|>\$)(?::| @[A-Za-z0-9_-]+)|"
    r"CUT [1-9]\d*(?:\.=[1-9]\d*|\*)(?: @[A-Za-z0-9_-]+)?)\r?$",
    re.MULTILINE,
)


def copy_rule_for_test(rule: Path, scratch: Path) -> tuple[Path, bool]:
    """Strip only the top-level question and its value, preserving the rest byte for byte."""
    lines = rule.read_bytes().splitlines(keepends=True)
    closing = next(
        (i for i, line in enumerate(lines[1:], 1) if line.rstrip(b"\r\n") == b"---"),
        None,
    )
    if closing is None or lines[0].rstrip(b"\r\n") != b"---":
        msg = f"{rule.name}: missing or unclosed frontmatter"
        raise ValueError(msg)
    question = next(
        (
            i
            for i in range(1, closing)
            if re.match(rb"""(?:question|'question'|"question")[ \t]*:""", lines[i])
        ),
        None,
    )
    if question is not None:
        end = question + 1
        for i in range(end, closing):
            if not lines[i].strip():
                continue
            if not lines[i].startswith((b" ", b"\t")):
                break
            end = i + 1
        del lines[question:end]
    copy = scratch / rule.name
    copy.write_bytes(b"".join(lines))
    return copy, question is not None


def rule_case_snippet(case: dict) -> str:
    snippet = case["snippet"]
    # Mined cases may hold an agent's mistaken paste.
    if "fires" in case and RULE_CASE_ENVELOPE.search(snippet):
        msg = "a rule case is what the matcher sees: the added lines of one file"
        raise ValueError(msg)
    return snippet


def rule_case_verdict(rule: Path, case: dict) -> str:
    snippet = rule_case_snippet(case)
    source = case.get("source", "tool")
    cmd = [
        "omp",
        "ttsr",
        "test",
        "--rule",
        str(rule),
        "--source",
        source,
        "--json",
        "--file",
        "-",
    ]
    if source == "tool":
        tool = case.get("tool", "edit")
        if tool in ("edit", "write") and not case.get("path"):
            msg = f"a {tool} rule case requires path"
            raise ValueError(msg)
        cmd += ["--tool", tool]
    for key in ("path", "agent"):
        if case.get(key):
            cmd += [f"--{key}", case[key]]
    out = subprocess.run(
        cmd,
        input=snippet,
        capture_output=True,
        text=True,
        cwd=rule.parent,
        timeout=10,
        check=False,
    )
    if out.returncode:
        msg = f"omp exited {out.returncode}: {out.stderr.strip() or out.stdout.strip()}"
        raise ValueError(msg)
    result = json.loads(out.stdout)
    triggered = result["triggered"]
    evaluated = triggered + result["notTriggered"]
    if len(evaluated) != 1 or evaluated[0]["name"] != rule.stem:
        msg = f"omp did not evaluate exactly the isolated rule {rule.stem}"
        raise ValueError(msg)
    if evaluated[0].get("question"):
        msg = "omp still sees a judge question; refusing to count this verdict"
        raise ValueError(msg)
    return "fires" if triggered else "quiet"


def report_live_rule_case(
    name: str, case: dict, verdict: str, sample: str, *, judged: bool
) -> bool | None:
    live = "fires" if name in case.get("delivered", []) else "quiet"
    if "delivered" in case and case.get("delivery") == "exact" and not judged:
        print(
            f"{'same' if verdict == live else 'DIFF'}: {verdict}: {sample} (live: {live}; "
            f"{case.get('transcript', '?')}:L{case.get('line', '?')})"
        )
        return verdict == live
    # Sibling files, untied or judged deliveries: shown, not scored.
    if "delivered" in case:
        print(f"{verdict}: {sample} (live {case.get('delivery', 'unknown')}: {live})")
    else:
        print(f"{verdict}: {sample}")
    return None


def score_rule_cases(
    rule: Path, cases: list[dict], name: str, *, judged: bool
) -> tuple[int, int, int, int, int]:
    passed = expected = errors = agree = compared = 0
    for i, case in enumerate(cases, 1):
        try:
            verdict = rule_case_verdict(rule, case)
        except (
            KeyError,
            OSError,
            TypeError,
            ValueError,
            subprocess.TimeoutExpired,
        ) as error:
            errors += 1
            print(f"ERROR: case {i}: {error}")
            continue
        where = case.get("path", case.get("source", "tool"))
        sample = f"{where} {case['snippet'][:60]!r}"
        if "fires" not in case:
            same = report_live_rule_case(name, case, verdict, sample, judged=judged)
            if same is not None:
                compared += 1
                agree += same
            continue
        expected += 1
        want = "fires" if case["fires"] else "quiet"
        ok = verdict == want
        passed += ok
        print(f"{'ok' if ok else 'FAIL'}: expected {want}, got {verdict}: {sample}")
    return passed, expected, errors, agree, compared


def cmd_rules(args: argparse.Namespace) -> None:
    kind, name = target_kind(args.target)
    if kind != "rule":
        sys.exit("rules needs a rules/*.md target")
    cases = load_evals(args.evals).get("rule_cases", [])
    if not cases:
        sys.exit("the eval set has no rule_cases")
    with tempfile.TemporaryDirectory(prefix="omp-rule-test-") as scratch:
        try:
            rule, judged = copy_rule_for_test(args.target, Path(scratch))
        except (OSError, ValueError) as error:
            sys.exit(error)
        mode = "scope+prefilter; judge not run" if judged else "scope+condition"
        print(f"{name}: {mode}")
        passed, expected, errors, agree, compared = score_rule_cases(
            rule, cases, name, judged=judged
        )
    if expected:
        print(f"{name}: {passed}/{expected} passed ({mode})")
    if compared:
        print(
            f"{name}: offline agrees with live delivery on {agree}/{compared} single-file edits "
            f"with exact delivery records ({mode})"
        )
    if errors:
        print(f"{name}: {errors} case(s) could not be tested")
    sys.exit(0 if passed == expected and not errors else 1)


def cmd_hint(args: argparse.Namespace) -> None:
    kind, _ = target_kind(args.target)
    if kind != "skill":
        sys.exit("hint needs a skill; rule descriptions are listed verbatim")
    hint, origin, source_len = skill_hint(args.target / "SKILL.md")
    print(
        f"Source description: {source_len} characters\n{hint}\n[{origin}; {len(hint)} listing characters]"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--target",
        type=target_path,
        required=True,
        help="skill dir or its SKILL.md, rules/<name>.md or commands/<name>.md",
    )
    for name, helptext in (
        ("run", "run evals under each arm"),
        ("triggers", "measure loading on trigger queries"),
    ):
        p = sub.add_parser(name, parents=[common], help=helptext)
        p.add_argument("--evals", type=Path, required=True)
        p.add_argument(
            "--out",
            type=Path,
            required=True,
            help="a fresh directory for this iteration, outside the guarded trees; its parent holds the spend.jsonl ledger shared by every iteration there",
        )
        p.add_argument(
            "--budget",
            type=usd,
            required=True,
            help="total USD for all runs sharing --out's parent",
        )
        p.add_argument("--model")
        p.add_argument("--thinking")
        p.add_argument("--jobs", type=positive_int, default=4)
        p.add_argument(
            "--advisor",
            action="store_true",
            help="keep the advisor on, as in the user's sessions",
        )
        p.add_argument(
            "--hide-references",
            action="store_true",
            help="in the without arm, also hide user skills and rules that link to the target",
        )
    run = sub.choices["run"]
    run.add_argument(
        "--arm",
        action="append",
        help="with, without, old=<git-rev> or old=<git-rev>:<path> (a predecessor at a repo-relative path); repeatable (default: without, with)",
    )
    run.add_argument("--reps", type=positive_int, default=3)
    run.add_argument(
        "--eval", action="append", help="run only this eval id; repeatable"
    )
    run.add_argument(
        "--split",
        choices=["train", "test", "all"],
        default="train",
        help="behavior eval split (default: train; the test split runs once, for the final comparison)",
    )
    run.add_argument("--limit", type=positive_int, help="run only the first N evals")
    run.add_argument(
        "--max-cost", type=cost_cap, default=3.0, help="USD cap per session"
    )
    run.add_argument("--max-time", type=duration, default="20m")
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="install each arm and check its isolation; no model calls",
    )
    run.add_argument(
        "--keep", action="store_true", help="keep the trial working copies under /tmp"
    )
    trig = sub.choices["triggers"]
    trig.add_argument("--arm", default="with")
    trig.add_argument("--reps", type=positive_int, default=3)
    trig.add_argument("--split", choices=["train", "test", "all"], default="train")
    trig.add_argument(
        "--max-tool-calls",
        type=positive_int,
        default=4,
        help="not triggered after this many other tool calls",
    )
    trig.add_argument(
        "--max-cost", type=cost_cap, default=1.0, help="USD cap per session"
    )
    trig.add_argument("--max-time", type=duration, default="5m")
    trig.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the queries and check each one's isolation; no model calls",
    )
    rules = sub.add_parser(
        "rules", parents=[common], help="offline cases of a triggered rule"
    )
    rules.add_argument("--evals", type=Path, required=True)
    recheck = sub.add_parser(
        "recheck", help="replay saved patches and run the current checks"
    )
    recheck.add_argument("iteration", type=Path)
    recheck.add_argument("--evals", type=Path, required=True)
    sub.add_parser("hint", parents=[common], help="the line the model sees for a skill")
    args = parser.parse_args()
    {
        "run": cmd_run,
        "recheck": cmd_recheck,
        "triggers": cmd_triggers,
        "rules": cmd_rules,
        "hint": cmd_hint,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
