#!/usr/bin/env python3
"""Run omp trials of one skill, rule or command, each arm isolated from the others.

  run       run each eval of an eval set under each arm in a throwaway copy of its fixture
  triggers  measure whether trigger queries make the agent load the target
  rules     check a triggered rule's offline cases with `omp ttsr test` (no model calls)
  recheck   replay saved patches and run the current checks without model calls
  hint      print the line the model sees for a skill

Arms: `with` (the working copy of the target, frozen when the invocation starts),
`without` (the target removed), `old=<git-rev>` (the target at that revision).

--budget is the total in USD for every paid run whose --out shares a parent directory:
spend is kept in <parent>/spend.jsonl across invocations.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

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
TRIGGER_KEYS = re.compile(
    r"^(condition|astCondition|question|ttsr_trigger):", re.MULTILINE
)
LOAD = re.compile(r"(skill|rule)://([^/:?#\s\"']+)")
CACHE_DIRS = {"__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".git"}
MIN_RUN_BUDGET = 0.05  # USD; below this a run cannot get past its first request
HINT_LIMIT = 100
MIN_HINT_SENTENCE = 40
TRIGGER_MAJORITY = 0.5


def target_kind(path: Path) -> tuple[str, str]:
    """(kind, name) of a skill directory or SKILL.md, a rules/*.md file or a commands/*.md file."""
    if path.name == "SKILL.md":
        path = path.parent
    if (path / "SKILL.md").is_file():
        match = FRONTMATTER_NAME.match((path / "SKILL.md").read_text())
        return "skill", match.group(1) if match else path.name
    if path.suffix in (".md", ".mdc") and path.parent.name in ("rules", "commands"):
        return ("rule" if path.parent.name == "rules" else "command"), path.stem
    sys.exit(f"{path}: not a skill directory, rules/*.md or commands/*.md")


def frontmatter(text: str) -> str:
    return text.split("\n---", 1)[0] if text.startswith("---") else ""


def is_triggered_rule(rule: Path) -> bool:
    """A rule with condition, astCondition or question: injected on a match, not listed or read."""
    return bool(TRIGGER_KEYS.search(frontmatter(rule.read_text())))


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
        rev = arm[4:]
        top = Path(
            git(
                real.parent if real.is_file() else real, "rev-parse", "--show-toplevel"
            ).strip()
        )
        rel = real.relative_to(top)
        dest = old_arm_dir(arms_dir, rev)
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
        return dest / rel
    sys.exit(f"unknown arm {arm!r}: use with, without or old=<git-rev>")


def old_arm_dir(arms_dir: Path, rev: str) -> Path:
    return arms_dir / f"old-{re.sub(r'[^\w.-]', '_', rev)}"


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
        self.cost = 0.0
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
                self.cost += float(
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
        self.cost += float((usage.get("cost") or {}).get("total") or 0)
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
        "cost": round(metrics.cost, 6),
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
    if re.search(r"^(disable-model-invocation|hide):\s*true\s*$", front, re.MULTILINE):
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
    """The `description` of YAML frontmatter, plain or block scalar (enough for SKILL.md files)."""
    lines = front.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("description:"):
            value = line[len("description:") :].strip()
            if value in (">-", ">", "|", "|-"):
                block = []
                for nxt in lines[i + 1 :]:
                    if nxt and not nxt.startswith((" ", "\t")):
                        break
                    block.append(nxt.strip())
                return (" " if value.startswith(">") else "\n").join(
                    b for b in block if b
                )
            return value.strip("'\"")
    return ""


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
                setup, shell=True, cwd=work, check=True
            )
        git(work, "init", "-q")
        commit_all(work, "fixture")
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    else:
        return work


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


def duration_seconds(text: str) -> int:
    match = re.fullmatch(r"(\d+)([smh]?)", text.strip())
    if not match:
        sys.exit(f"bad duration {text!r}: use e.g. 600, 15m or 1h")
    return int(match.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600}[match.group(2)]


@dataclass(frozen=True)
class OmpLimits:
    max_time: str
    cap: float


class Runner:
    """Starts paid omp sessions within the budget and stops every later one once something goes wrong."""

    def __init__(self, args: argparse.Namespace, out: Path) -> None:
        self.args = args
        self.out = out
        self.spent = 0.0
        self.reserved = 0.0
        self.lock = threading.Lock()
        self.stopped = ""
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

    def ledger_total(self) -> float:
        """Spend of every run under the ledger's directory, other invocations included."""
        if not self.ledger.exists():
            return 0.0
        return sum(
            json.loads(line)["cost"]
            for line in self.ledger.read_text().splitlines()
            if line.strip()
        )

    def admit(self) -> float | None:
        """Reserve budget for one run and return its cost cap, or None when no run may start."""
        with self.lock:
            if self.stopped:
                return None
            remaining = self.args.budget - self.ledger_total() - self.reserved
            if remaining < MIN_RUN_BUDGET:
                self.stopped = (
                    f"the approved budget of ${self.args.budget:.2f} is spent or reserved "
                    f"(${self.ledger_total():.2f} spent); ask the user before spending more"
                )
                return None
            cap = round(min(self.args.max_cost, remaining), 2)
            self.reserved += cap
            return cap

    def stop(self, reason: str) -> None:
        with self.lock:
            self.stopped = self.stopped or reason

    def charge(self, cost: float, cap: float) -> None:
        """Record a finished run's cost and release its reservation; stop if files outside the trial changed."""
        with self.lock:
            self.spent += cost
            self.reserved -= cap
            self.ledger.parent.mkdir(parents=True, exist_ok=True)
            with self.ledger.open("a") as ledger:
                ledger.write(
                    json.dumps(
                        {
                            "out": self.out.name,
                            "cost": cost,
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
            str(limits.cap),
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
        """Print the spend; exit 1 when the invocation stopped early, so callers and loops stop too."""
        print(
            f"spent ${self.spent:.2f} now, ${self.ledger_total():.2f} of ${self.args.budget:.2f} in total"
            + (f"; stopped: {self.stopped}" if self.stopped else "")
        )
        if self.stopped:
            sys.exit(1)


def trial_env(overlay: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for omp and checks, with the isolation overlay and trial marker enforced."""
    env = {**os.environ, **(extra or {})}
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
            print(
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


def run_checks(work: Path, env: dict[str, str], case: dict) -> list[dict]:
    checks = []
    for check in case.get("checks", []):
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
            checks.append(
                {
                    "name": check["name"],
                    "passed": res.returncode == 0,
                    "exit_code": res.returncode,
                    "output": (res.stdout + res.stderr)[-3000:],
                }
            )
        except subprocess.TimeoutExpired:
            checks.append(
                {
                    "name": check["name"],
                    "passed": False,
                    "exit_code": None,
                    "output": "timed out",
                }
            )
    return checks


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
    run_dir = runner.out / "runs" / ev["id"] / f"{arm.replace('=', '-')}-{rep}"
    meta = {"eval": ev["id"], "arm": arm, "rep": rep}
    cap = 0.0
    if not args.dry_run:
        admitted = runner.admit()
        if admitted is None:
            return {**meta, "status": f"skipped: {runner.stopped}"}
        cap = admitted
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    work = None
    cost = 0.0
    try:
        work = prepare_work(ev, ev_root)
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
            print(f"{ev['id']} {arm}: isolation ok")
            return {**meta, "status": "dry run"}
        base_commit = commit_all(work, "arm")
        prompt = (
            ev["baseline_prompt"]
            if arm == "without" and plan.kind == "command"
            else ev["prompt"]
        )
        max_time = ev.get("max_time", args.max_time)
        start = time.time()
        exit_code = runner.capture(prompt, work, env, run_dir, OmpLimits(max_time, cap))
        metrics = session_metrics(run_dir / "session", prompt, plan.markers)
        cost = metrics["cost"]
        (run_dir / "final.md").write_text(metrics.pop("final"))
        # diff.patch is the judge's excerpt; replay saves the complete index and worktree changes.
        save_replay(work, run_dir, base_commit, ev)
        (run_dir / "diff.patch").write_text(changes(work, base_commit)[:400_000])
        checks = run_checks(work, env, ev)
        (run_dir / "checks.json").write_text(json.dumps(checks, indent=2))
        metrics = {
            **meta,
            "prompt": prompt,
            "exit_code": exit_code,
            "seconds": round(time.time() - start, 1),
            **metrics,
        }
        (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
        passed = sum(c["passed"] for c in checks)
        print(
            f"{ev['id']} {arm} #{rep}: exit {exit_code}, ${cost:.2f}, {metrics['seconds']}s, checks {passed}/{len(checks)}"
            + (", touched the target's files" if metrics["touched_target"] else ""),
            flush=True,
        )
        return {
            **meta,
            "status": "done",
            "dir": str(run_dir.relative_to(runner.out)),
            "models": metrics["models"],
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
    ids = [e["id"] for e in data.get("evals", [])]
    if len(ids) != len(set(ids)):
        sys.exit("eval ids must be unique")
    env = eval_env(data)
    for item in [*data.get("evals", []), *data.get("triggers", [])]:
        for key in ("fixture", "setup", "repo", "rev", "history"):
            item.setdefault(key, data.get(key))
        item["env"] = {**env, **eval_env(item)}
    return data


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


def cmd_run(args: argparse.Namespace) -> None:
    prepare_args(args)
    data = load_evals(args.evals)
    evals = [
        e
        for e in data["evals"]
        if (args.split == "all" or e.get("split", "train") == args.split)
        and (not args.eval or e["id"] in args.eval)
    ][: args.limit or None]
    if not evals:
        sys.exit(f"no evals selected for split {args.split}")
    arms = args.arm or ["without", "with"]
    runner = Runner(args, args.out)
    args.out.mkdir(parents=True, exist_ok=True)
    plan = Plan(args, arms)
    if (
        plan.kind == "command"
        and "without" in arms
        and any(not e.get("baseline_prompt") for e in evals)
    ):
        sys.exit("a command's without arm needs a baseline_prompt in every eval")
    jobs = [
        (e, arm, rep) for e in evals for rep in range(1, args.reps + 1) for arm in arms
    ]
    print(
        f"{plan.kind} {plan.name}: {len(evals)} evals x {len(arms)} arms x {args.reps} reps = {len(jobs)} runs; {runner.budget_line()}"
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
        "hidden_in_without": [*plan.hide_skills, *plan.hide_rules],
        "evals": {
            e["id"]: {
                k: e.get(k) for k in ("prompt", "baseline_prompt", "expectations")
            }
            for e in evals
        },
        "runs": results,
        "spent": round(runner.spent, 4),
        "stopped": runner.stopped,
    }
    (args.out / "index.json").write_text(json.dumps(index, indent=2))
    if not args.dry_run:
        if reason := metric_blocker(results):
            print(f"Check metrics withheld: {reason}")
        else:
            for arm in arms:
                checks = [
                    c["passed"]
                    for r in results
                    if r["arm"] == arm
                    for c in json.loads(
                        (args.out / r["dir"] / "checks.json").read_text()
                    )
                ]
                if checks:
                    print(
                        f"METRIC checks_{re.sub(r'[^\w]', '_', arm)}={sum(checks) / len(checks):.4f}"
                    )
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
        root = old_arm_dir(arms_dir, arm[4:])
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


def apply_replay(work: Path, run_dir: Path, replay: dict) -> None:
    tree = git(work, "rev-parse", f"{commit_all(work, 'arm')}^{{tree}}").strip()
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
            hidden = self.index.get("hidden_in_without", []) if source is None else ()
            arm = Arm(self.kind, self.name, source, hide_skills=hidden)
            env = self.prepare_overlay(work, case, arm, settings)
            apply_replay(work, run_dir, replay)
            checks = run_checks(work, env, case)
        finally:
            shutil.rmtree(work.parent)
        return run_dir, old, checks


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
        print(
            f"{label}: checks {sum(c['passed'] for c in old)}/{len(old)} -> "
            f"{sum(c['passed'] for c in checks)}/{len(checks)}"
        )
    if updates:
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
            self.triggered = read == self.target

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
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    work = None
    cost = 0.0
    try:
        work = prepare_work(query, args.evals.parent)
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
            "cost": cost,
        }
    finally:
        try:
            cleanup_run_work(work, keep=False)
        finally:
            runner.charge(cost, cap)


def report_triggers(
    runner: Runner, name: str, queries: list[dict], results: list[dict]
) -> None:
    args = runner.args
    rows, correct = [], 0
    for i, q in enumerate(queries):
        probes = [r for r in results if r["query"] == i]
        done = [r for r in probes if r["status"] == "done"]
        rate = sum(r["triggered"] for r in done) / len(done) if done else None
        ok = rate is not None and (rate >= TRIGGER_MAJORITY) == bool(
            q["should_trigger"]
        )
        correct += ok
        orders = [" > ".join(r["loaded"]) or "none" for r in done]
        rows.append(
            {
                "query": q["query"],
                "should_trigger": q["should_trigger"],
                "rate": rate,
                "runs": len(done),
                "correct": ok,
                "loaded": orders,
                "probes": probes,
            }
        )
        print(
            f"{'ok  ' if ok else 'MISS'} {'-' if rate is None else f'{rate:.2f}'} should={q['should_trigger']}: {q['query'][:90]}"
            + ("" if ok else f"\n     skills loaded, in order: {' | '.join(orders)}")
        )
    accuracy = correct / len(queries)
    models = observed_models([r for r in results if r["status"] == "done"])
    print(f"Models: {', '.join(models) or 'unknown'}")
    (args.out / f"triggers-{args.split}.json").write_text(
        json.dumps(
            {
                "target": name,
                "split": args.split,
                "accuracy": accuracy,
                "models": models,
                "queries": rows,
                "spent": runner.spent,
            },
            indent=2,
        )
    )
    if reason := metric_blocker(results):
        print(f"Trigger accuracy metric withheld: {reason}")
    else:
        print(f"METRIC trigger_accuracy_{args.split}={accuracy:.4f}")


def cmd_triggers(args: argparse.Namespace) -> None:
    prepare_args(args)
    kind, name = target_kind(args.target)
    if kind == "command":
        sys.exit("commands are started by the user; they have no trigger to test")
    if kind == "rule" and is_triggered_rule(args.target):
        sys.exit(
            "a triggered rule is injected on a match, not chosen by the agent: test it with `rules`"
        )
    data = load_evals(args.evals)
    queries = [
        q
        for q in data.get("triggers", [])
        if args.split == "all" or q.get("split", "train") == args.split
    ]
    if not queries:
        sys.exit(f"no trigger queries for split {args.split}")
    runner = Runner(args, args.out)
    if kind == "skill":
        hint, origin, _ = skill_hint(
            args.target if args.target.name == "SKILL.md" else args.target / "SKILL.md"
        )
        print(f"hint: {hint}  [{origin}]")
    args.out.mkdir(parents=True, exist_ok=True)
    plan = Plan(args, [args.arm])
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
    if "fires" in case and not isinstance(case["fires"], bool):
        msg = "fires must be a boolean"
        raise ValueError(msg)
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
    hint, origin, source_len = skill_hint(
        args.target if args.target.name == "SKILL.md" else args.target / "SKILL.md"
    )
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
        type=Path,
        required=True,
        help="skill dir, rules/<name>.md or commands/<name>.md",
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
            help="iteration directory outside the guarded trees",
        )
        p.add_argument(
            "--budget",
            type=float,
            required=True,
            help="total USD for all runs sharing --out's parent",
        )
        p.add_argument("--model")
        p.add_argument("--thinking")
        p.add_argument("--jobs", type=int, default=4)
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
        help="with, without, old=<git-rev>; repeatable (default: without, with)",
    )
    run.add_argument("--reps", type=int, default=3)
    run.add_argument(
        "--eval", action="append", help="run only this eval id; repeatable"
    )
    run.add_argument(
        "--split",
        choices=["train", "test", "all"],
        default="all",
        help="behavior eval split (default: all)",
    )
    run.add_argument("--limit", type=int, help="run only the first N evals")
    run.add_argument("--max-cost", type=float, default=3.0, help="USD cap per session")
    run.add_argument("--max-time", default="20m")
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
    trig.add_argument("--reps", type=int, default=3)
    trig.add_argument("--split", choices=["train", "test", "all"], default="train")
    trig.add_argument(
        "--max-tool-calls",
        type=int,
        default=4,
        help="not triggered after this many other tool calls",
    )
    trig.add_argument("--max-cost", type=float, default=1.0, help="USD cap per session")
    trig.add_argument("--max-time", default="5m")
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
