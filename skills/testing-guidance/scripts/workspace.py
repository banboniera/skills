"""Prepare, isolate, fingerprint and replay work in the trial copy."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import common
import sandbox
from common import (
    CACHE_DIRS,
    STAND_IN_ROOT,
    STAND_IN_SOURCES,
    STAND_INS,
    eval_env_hash,
    expand_env,
    git,
    require_default_profile,
    stand_in_name,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Any


# Build output a run's gitignored files leave out of its replay: rebuilt by the checks.
IGNORED_BUILD_DIRS = frozenset({"target", "node_modules"})


# A trial copy's whole .git/config, rewritten before every host git call on the copy.
TRIAL_GIT_CONFIG = (
    b"[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n"
    b"\tlogallrefupdates = true\n"
)


# The sandboxed agent directory: the user's settings and guidance, never their credentials
# (agent.db, auth.json, .env, mcp.json, secret-placeholder.key) or sessions.
PROFILE_FILES = ("config.yml", "RULES.md", "WATCHDOG.md", "WATCHDOG.yml")
PROFILE_DIRS = ("skills", "rules", "commands", "agents", "extensions")


class UnsafeCopyError(ValueError):
    """A trial copy's repository is no longer the one the runner made."""


@dataclass(frozen=True)
class Box:
    """Where one trial's commands run: in the sandbox with this view, or on the host
    (--no-sandbox) with its environment and directory. A session's box also reaches the
    credential broker with its own bearer; the checks' box does not."""

    view: sandbox.View
    jail: sandbox.Sandbox | None = None
    broker_port: int | None = None
    token: str | None = None

    @property
    def env(self) -> dict[str, str]:
        return dict(self.view.env)

    def jail_view(self) -> sandbox.View:
        if self.broker_port is None:
            return self.view
        return replace(self.view, ports=[*self.view.ports, self.broker_port])

    def popen(self, argv: Sequence[str], **kwargs: Any) -> subprocess.Popen:
        if self.jail is None:
            return subprocess.Popen(argv, cwd=self.view.cwd, env=self.env, **kwargs)
        return self.jail.popen(argv, self.jail_view(), **kwargs)

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout: float | None = None,
        stdin_text: str | None = None,
    ) -> subprocess.CompletedProcess:
        """subprocess.run(capture_output=True, text=True, check=False)."""
        if self.jail is None:
            return subprocess.run(
                argv,
                cwd=self.view.cwd,
                env=self.env,
                input=stdin_text,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        return self.jail.run(
            argv, self.jail_view(), timeout=timeout, stdin_text=stdin_text
        )

    def for_checks(self, env: dict[str, str], readonly: Sequence[Path]) -> Box:
        """Checks run the agent's code: the same sandbox and ports, never the broker."""
        view = replace(self.view, env=env, readonly=[*self.view.readonly, *readonly])
        return Box(view, self.jail)


def trial_env(overlay: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for omp and checks, with the isolation overlay and trial marker enforced.
    Python writes no bytecode unless the eval sets it: a stray `__pycache__` reads as an edit.
    State lives beside the overlay, so nothing in a trial writes the user's trials.db."""
    env = {"PYTHONDONTWRITEBYTECODE": "1", **os.environ, **(extra or {})}
    env.update(
        PI_CONFIG_FILES=os.pathsep.join(
            filter(None, [env.get("PI_CONFIG_FILES"), str(overlay)])
        ),
        OMP_TRIAL="1",
        XDG_STATE_HOME=str(overlay.parent / "state"),
    )
    return env


def case_env(work: Path, overlay: Path, case: dict, eval_set: Path) -> dict[str, str]:
    env = trial_env(overlay, expand_env(case["env"], eval_set, work))
    if case.get("history") is not None:
        # omp ignores PI_CODING_AGENT_DIR when a named profile is selected.
        selector = "OMP_PROFILE" if "OMP_PROFILE" in env else "PI_PROFILE"
        require_default_profile(env, selector)
        env.update(OMP_PROFILE="", PI_CODING_AGENT_DIR=str(fixture_profile(work)))
    return env


def copy_git(
    work: Path, *args: str, index: Path | None = None, check: bool = True
) -> str:
    """git on a trial copy, which sandboxed setups and sessions control: with no system,
    global or user environment configuration, no hooks and no fsmonitor, and with
    .git/config put back to the runner's own bytes first, so nothing planted in the
    copy's .git (config drivers, pagers, hooks) runs on the host."""
    restore_git_config(work)
    return copy_git_run(work, args, index, check=check)


def copy_git_run(
    work: Path, args: Sequence[str], index: Path | None, *, check: bool
) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    return subprocess.run(
        [
            "git",
            *("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"),
            *("-C", str(work), *args),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=check,
    ).stdout


def init_copy_git(work: Path) -> None:
    """Make the trial copy a repository whose config is TRIAL_GIT_CONFIG; a history the
    setup built at the root is checked first and kept (`git init` reinitializes it)."""
    if (work / ".git").exists() or (work / ".git").is_symlink():
        restore_git_config(work)
    copy_git_run(work, ("init", "-q"), None, check=True)
    restore_git_config(work)


# Files that point git at other repositories' objects or directories.
GIT_REDIRECTS = ("commondir", "objects/info/alternates")


def restore_git_config(work: Path) -> None:
    """Replace the copy's .git/config, whatever it became, with TRIAL_GIT_CONFIG; refuse a
    copy whose directory or .git is no longer a plain directory, a .git holding a link
    (git would write through it) or one that redirects git to another repository."""
    git_dir = work / ".git"
    if work.is_symlink() or git_dir.is_symlink() or not git_dir.is_dir():
        msg = f"{git_dir} is not a plain repository directory"
        raise UnsafeCopyError(msg)
    for name in GIT_REDIRECTS:
        if os.path.lexists(git_dir / name):
            msg = f"{git_dir / name} redirects git to another repository"
            raise UnsafeCopyError(msg)
    config = git_dir / "config"
    if config.is_dir() and not config.is_symlink():
        shutil.rmtree(config)
    config.unlink(missing_ok=True)
    if link := first_link(git_dir):
        msg = f"{link} is a link inside the copy's .git"
        raise UnsafeCopyError(msg)
    fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "wb") as file:
        file.write(TRIAL_GIT_CONFIG)


def first_link(root: Path) -> Path | None:
    """The first symbolic link under `root`, links to directories included (not followed)."""
    todo = [root]
    while todo:
        with os.scandir(todo.pop()) as entries:
            for entry in entries:
                if entry.is_symlink():
                    return Path(entry.path)
                if entry.is_dir():
                    todo.append(Path(entry.path))
    return None


def nested_git(work: Path) -> str | None:
    """The first `.git` entry below the copy's root (a nested repository), or a root `.git`
    that is not a directory, relative to the copy."""
    root = work / ".git"
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        return ".git"
    for dirpath, dirnames, filenames in os.walk(work):
        base = Path(dirpath)
        if base == work:
            dirnames[:] = [d for d in dirnames if d != ".git"]
        elif ".git" in dirnames or ".git" in filenames:
            return str((base / ".git").relative_to(work))
    return None


def source_root(case: dict, eval_dir: Path) -> Path | None:
    """The host directory a case's repo or fixture is copied from."""
    if (repo := case.get("repo")) is not None:
        return Path(repo).expanduser()
    if fixture := case.get("fixture"):
        return eval_dir / fixture
    return None


def prepare_work(case: dict, root: Path) -> Path:
    """A throwaway directory outside $HOME holding the case's fixture (relative to `root`);
    setup_work runs its setup and makes it a git repository.

    A `repo` fixture is a real repository on this machine: only its tracked files at `rev`
    (default HEAD) are copied, so untracked secrets and build output stay out of the trial.
    """
    scratch = Path(tempfile.mkdtemp(prefix="omp-trial-", dir="/tmp"))
    work = scratch / "project"
    try:
        source = source_root(case, root)
        if case.get("repo") is not None:
            work.mkdir()
            rev = case.get("rev") or "HEAD"
            archive = subprocess.run(
                ["git", "-C", str(source), "archive", rev],
                capture_output=True,
                check=True,
            )
            subprocess.run(
                ["tar", "-x", "-C", str(work)], input=archive.stdout, check=True
            )
        elif source is not None:
            shutil.copytree(
                source,
                work,
                symlinks=True,
                ignore=shutil.ignore_patterns(".git"),
            )
        else:
            work.mkdir()
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    else:
        return work


class SetupError(ValueError):
    """An eval's or trigger query's setup command exited nonzero."""


def case_label(case: dict) -> str:
    return case.get("id") or f"query {case.get('query', '')[:60]!r}"


def setup_work(
    box: Box, case: dict, eval_set: Path, project_guidance: Path | None = None
) -> None:
    """Install what the case asks of the harness (install_for_case), then run its setup in
    the trial copy (the box's directory) where its checks run: in the sandbox with their
    view, environment and host_ports, on the host under --no-sandbox. Then commit the copy
    as the fixture, before any arm is installed."""
    work = box.view.cwd
    install_for_case(work, case, eval_set, project_guidance)
    if setup := case.get("setup"):
        # evals.json setup is an author-provided shell command, as with shell=True.
        res = script_box(box, eval_set, setup).run(["/bin/sh", "-c", setup])
        if res.returncode:
            output = (res.stdout + res.stderr).strip()[-2000:]
            msg = f"setup failed ({case_label(case)}): exit {res.returncode}" + (
                f": {output}" if output else ""
            )
            raise SetupError(msg)
    # Host git would run what a .git it did not make configures (fsmonitor, drivers,
    # hooks): only a history at the root is kept, and init_copy_git sanitizes it.
    if nested := nested_git(work):
        msg = f"setup created {nested} ({case_label(case)}): a fixture is a plain tree"
        raise SetupError(msg)
    try:
        init_copy_git(work)
    except UnsafeCopyError as error:
        msg = f"setup built an unsafe .git ({case_label(case)}): {error}"
        raise SetupError(msg) from error
    commit_all(work, "fixture")


def install_for_case(
    work: Path, case: dict, eval_set: Path, project_guidance: Path | None
) -> None:
    """After the fixture and before the setup: the invocation's frozen project guidance
    (`project_guidance`) over the fixture's files at the same paths when the case sets
    "project_guidance", and each stand-in it lists: a named set, or a scenario directory
    of the eval set (`eval_set`)."""
    if case.get("project_guidance"):
        if project_guidance is None or not project_guidance.is_dir():
            msg = f"no frozen project guidance to install ({case_label(case)})"
            raise SetupError(msg)
        install_tree(project_guidance, work)
    for entry in case.get("stand_ins") or ():
        if "/" in entry:
            install_scenario(work, eval_set / entry)
        else:
            install_stand_ins(work, entry)


def copy_dir(work: Path, rel: Path) -> Path:
    """The trial copy's directory `rel`, made where missing; a fixture link or file on the
    way is refused, so nothing installed lands outside the copy."""
    path = work
    for part in rel.parts:
        path /= part
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            msg = f"{path.relative_to(work)}: the fixture holds a link or file where the trial installs a directory"
            raise SetupError(msg)
        path.mkdir(exist_ok=True)
    return path


def replaceable(path: Path, work: Path) -> Path:
    """`path`, cleared for a file the trial installs over what the fixture holds there."""
    if path.is_dir() and not path.is_symlink():
        msg = f"{path.relative_to(work)}: the fixture holds a directory where the trial installs a file"
        raise SetupError(msg)
    path.unlink(missing_ok=True)
    return path


def install_tree(source: Path, work: Path) -> None:
    """Copy every file under `source` to its path in the trial copy, then check each
    arrived as it is in `source`."""
    files = []
    for dirpath, _, filenames in os.walk(source):
        rel = Path(dirpath).relative_to(source)
        into = copy_dir(work, rel)
        for name in sorted(filenames):
            shutil.copy2(Path(dirpath) / name, replaceable(into / name, work))
            files.append(rel / name)
    for rel in files:
        dest = work / rel
        if dest.is_symlink() or dest.read_bytes() != (source / rel).read_bytes():
            msg = f"{rel}: the installed project guidance differs from its frozen copy"
            raise SetupError(msg)


def install_stand_ins(work: Path, name: str) -> None:
    """STAND_IN_ROOT/<name>/ in the trial copy: the set's script, and each of its command
    names linked to it."""
    folder = copy_dir(work, STAND_IN_ROOT / name)
    script = replaceable(folder / name, work)
    shutil.copyfile(STAND_IN_SOURCES / name, script)
    script.chmod(0o755)
    for tool in STAND_INS[name]:
        replaceable(folder / tool, work).symlink_to(name)


def install_scenario(work: Path, source: Path) -> None:
    """STAND_IN_ROOT/<directory name>/ in the trial copy: a scenario directory's files as
    they are, links kept, so its commands reach the named sets beside it
    ($here/../refuse/<tool>)."""
    folder = copy_dir(work, STAND_IN_ROOT / source.name)
    for entry in source.iterdir():
        if entry.is_symlink() or not entry.is_dir():
            replaceable(folder / entry.name, work)
    shutil.copytree(source, folder, symlinks=True, dirs_exist_ok=True)


def stand_in_dirs(case: dict) -> list[Path]:
    """The trial copy's stand-in directories of a case, in its PATH order."""
    return [STAND_IN_ROOT / stand_in_name(e) for e in case.get("stand_ins") or ()]


def stand_in_env(env: dict[str, str], work: Path, case: dict) -> dict[str, str]:
    """`env` with the case's stand-ins first on PATH, in the order it lists them: an
    earlier entry shadows a later one."""
    if not (dirs := [str(work / d) for d in stand_in_dirs(case)]):
        return env
    return {**env, "PATH": os.pathsep.join([*dirs, env.get("PATH", "")])}


def script_box(
    box: Box,
    eval_set: Path,
    command: str,
    *,
    env: dict[str, str] | None = None,
    readonly: Sequence[Path] = (),
) -> Box:
    """The box a setup or check `command` runs in: `box` with EVAL_SET_DIR and TRIAL_SCRIPTS
    (and `env`), and the eval set, the trial scripts, the directories the command names
    beside the eval set and `readonly` shown read-only."""
    return box.for_checks(
        script_env(box.env, eval_set) | (env or {}),
        [
            eval_set.resolve(),
            common.SCRIPTS,
            *common.beside_eval_set(command, eval_set),
            *readonly,
        ],
    )


def script_env(env: dict[str, str], eval_set: Path) -> dict[str, str]:
    """EVAL_SET_DIR and TRIAL_SCRIPTS for setup commands and checks; the agent sees neither."""
    return {
        **env,
        "EVAL_SET_DIR": str(eval_set.resolve()),
        "TRIAL_SCRIPTS": str(common.SCRIPTS),
    }


def commit_all(work: Path, message: str) -> str:
    """Commit everything in the trial copy; returns the commit later changes are diffed against."""
    copy_git(work, "add", "-A")
    copy_git(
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
    return copy_git(work, "rev-parse", "HEAD").strip()


def changes(work: Path, base: str, *extra: str) -> str:
    """What the agent changed since `base`, including new files, without staging them."""
    with tempfile.TemporaryDirectory(prefix="omp-trial-index-") as scratch:
        index = Path(scratch) / "index"
        copy_git(work, "read-tree", base, index=index)
        copy_git(work, "add", "-A", index=index)
        return copy_git(work, "diff", "--cached", *extra, base, index=index)


def ignored_files(work: Path) -> dict[str, str]:
    """The trial copy's gitignored files outside build output, each with a digest of its
    content (a link's target): what replay.patch, a diff of tracked and untracked files,
    leaves out."""
    listed = copy_git(
        work,
        "ls-files",
        "--others",
        "--ignored",
        "--exclude-standard",
        "--directory",
        "-z",
    ).split("\0")
    skip = IGNORED_BUILD_DIRS | CACHE_DIRS
    found: dict[str, str] = {}
    for entry in filter(None, listed):
        start = work / entry
        if skip.intersection(Path(entry).parts):
            continue
        paths = [start]
        if start.is_dir() and not start.is_symlink():
            paths = []
            for dirpath, dirnames, filenames in os.walk(start):
                dirnames[:] = [d for d in dirnames if d not in skip]
                paths += [Path(dirpath) / f for f in filenames]
        for path in paths:
            if path.is_symlink():
                digest = f"link:{path.readlink()}"
            elif path.is_file():
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            else:
                continue  # a socket or FIFO
            found[path.relative_to(work).as_posix()] = digest
    return found


def save_replay(
    work: Path, run_dir: Path, base: str, case: dict, ignored_before: dict[str, str]
) -> None:
    """Save the run's changes: diff.patch, the judge's excerpt, and what recheck needs to
    rebuild the copy: the index and working tree as patches, the gitignored files the run
    created, changed or deleted (`ignored_before` is ignored_files at the arm commit), and
    the history when the agent moved HEAD."""
    (run_dir / "diff.patch").write_text(changes(work, base)[:400_000])
    tree = copy_git(work, "rev-parse", f"{base}^{{tree}}").strip()
    index_tree = copy_git(work, "write-tree").strip()
    staged = index_tree != tree
    (run_dir / "staged.patch").write_text(
        copy_git(work, "diff", "--cached", "--binary", base) if staged else ""
    )
    (run_dir / "replay.patch").write_text(changes(work, index_tree, "--binary"))
    after = ignored_files(work)
    saved = sorted(
        rel for rel, digest in after.items() if ignored_before.get(rel) != digest
    )
    for rel in saved:
        dest = run_dir / "ignored" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(work / rel, dest, follow_symlinks=False)
    head = copy_git(work, "rev-parse", "HEAD").strip()
    replay = {
        "tree": tree,
        "base": base,
        "index_tree": index_tree,
        "env": eval_env_hash(case),
        "head_moved": head != base,
        "staged": staged,
        "ignored": {
            "saved": saved,
            "deleted": sorted(set(ignored_before) - set(after)),
        },
    }
    if head != base:
        # The whole history, the arm commit included (a rebase may leave it on no branch).
        copy_git(work, "update-ref", "refs/trial/base", base)
        copy_git(
            work, "bundle", "create", "-q", str(run_dir / "history.bundle"), "--all"
        )
        ref = copy_git(work, "symbolic-ref", "-q", "HEAD", check=False).strip()
        replay["head"] = {"commit": head, "ref": ref or None}
    (run_dir / "replay.json").write_text(json.dumps(replay, indent=2))


def read_replay(run_dir: Path, case: dict) -> dict:
    replay = json.loads((run_dir / "replay.json").read_text())
    if replay["env"] != eval_env_hash(case):
        msg = "the eval environment changed; rerun this iteration instead"
        raise ValueError(msg)
    return replay


def apply_replay(work: Path, run_dir: Path, replay: dict) -> str:
    """Rebuild the run's copy: its history when the agent moved HEAD, its index, working
    tree and gitignored files; return the replay's TRIAL_BASE."""
    base = commit_all(work, "arm")
    tree = copy_git(work, "rev-parse", f"{base}^{{tree}}").strip()
    if replay["tree"] != tree:
        msg = "the rebuilt fixture differs from the run's starting tree; rerun this iteration"
        raise ValueError(msg)
    if replay["head_moved"]:
        base = restore_history(work, run_dir / "history.bundle", replay)
    if replay["staged"]:
        copy_git(
            work,
            "apply",
            "--index",
            "--whitespace=nowarn",
            str(run_dir / "staged.patch"),
        )
    if copy_git(work, "write-tree").strip() != replay["index_tree"]:
        msg = "the rebuilt index differs from the run's; rerun this iteration"
        raise ValueError(msg)
    patch = run_dir / "replay.patch"
    if patch.stat().st_size:
        copy_git(work, "apply", "--whitespace=nowarn", str(patch))
    restore_ignored(work, run_dir, replay["ignored"])
    return base


def restore_history(work: Path, bundle: Path, replay: dict) -> str:
    """Replace the rebuilt copy's history with the run's: its refs and HEAD, with the index
    and working tree at the run's arm commit, which is returned."""
    copy_git(work, "checkout", "-q", "--detach")
    for ref in copy_git(work, "for-each-ref", "--format=%(refname)").split():
        copy_git(work, "update-ref", "-d", ref)
    copy_git(work, "fetch", "-q", str(bundle), "+refs/*:refs/*")
    head = replay["head"]
    if head["ref"]:
        copy_git(work, "symbolic-ref", "HEAD", head["ref"])
    else:
        copy_git(work, "update-ref", "--no-deref", "HEAD", head["commit"])
    copy_git(work, "reset", "-q", "--hard", head["commit"])
    copy_git(work, "read-tree", "-u", "--reset", replay["base"])
    return replay["base"]


def restore_ignored(work: Path, run_dir: Path, ignored: dict) -> None:
    """Put back the gitignored files the run created, changed or deleted."""
    root = os.path.normpath(work.resolve())
    for rel in [*ignored.get("deleted", []), *ignored.get("saved", [])]:
        inside = os.path.normpath(Path(root) / rel)
        if Path(rel).is_absolute() or not inside.startswith(root + os.sep):
            msg = f"replay.json names a gitignored file outside the copy: {rel}"
            raise ValueError(msg)
    for rel in ignored.get("deleted", []):
        (work / rel).unlink(missing_ok=True)
    for rel in ignored.get("saved", []):
        dest = work / rel
        if dest.is_dir() and not dest.is_symlink():
            shutil.rmtree(dest)
        dest.unlink(missing_ok=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(run_dir / "ignored" / rel, dest, follow_symlinks=False)


def cleanup_run_work(work: Path | None) -> None:
    if work is not None:
        shutil.rmtree(work.parent)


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


def fixture_profile(work: Path) -> Path:
    """Private agent configuration and auth for a trial with fixture history (--no-sandbox);
    link_history adds the fixture's JSONL history once the setup has run."""
    profile = work.parent / "profile"
    profile.mkdir(mode=0o700)
    for name in (*PROFILE_FILES, ".env", "models.yml", "auth.json", "mcp.json"):
        if (src := common.AGENT_DIR / name).is_file():
            shutil.copyfile(src, profile / name)
    for name in PROFILE_DIRS:
        if (src := common.AGENT_DIR / name).is_dir():
            shutil.copytree(
                src, profile / name, ignore=shutil.ignore_patterns(*CACHE_DIRS)
            )
    if (database := common.AGENT_DIR / "agent.db").is_file():
        # Include uncheckpointed credentials from the live SQLite WAL without writing to it.
        with (
            closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(profile / database.name)) as dest,
        ):
            src.backup(dest)
    return profile


def link_history(profile: Path, work: Path, history: str) -> None:
    """The fixture's history as the trial profile's only sessions: after the setup, which
    may write it."""
    sessions = fixture_sessions(work, history)
    (profile / "sessions").symlink_to(sessions, target_is_directory=True)
    live = common.AGENT_DIR / "sessions"
    if live.is_dir():
        canary = next(live.iterdir(), None)
        if canary is not None:
            candidate = profile / "sessions" / canary.name
            if canary.exists() and candidate.exists() and canary.samefile(candidate):
                msg = "fixture history exposes a path from the live sessions directory"
                raise ValueError(msg)


@dataclass(frozen=True)
class Guidance:
    """The user-level guidance an invocation's sandboxed sessions read: copies made when it
    starts, so another session editing the originals cannot reach a trial or stop it."""

    root: Path
    custom: tuple[Path, ...]  # skills.customDirectories, frozen, in the user's order

    @property
    def agent(self) -> Path:
        return self.root / "agent"

    def in_place(self) -> list[tuple[Path, Path]]:
        """The frozen HOME skill directories, each bound where omp looks for the original."""
        return [
            (self.root / "home" / rel, Path.home() / rel)
            for rel in sandbox.HOME_GUIDANCE
            if (self.root / "home" / rel).is_dir()
        ]

    @classmethod
    def load(cls, root: Path) -> Guidance:
        manifest = json.loads((root / "frozen.json").read_text())
        return cls(root, tuple(map(Path, manifest["custom"])))


def copy_real(entry: Path, into: Path) -> None:
    """Copy what `entry` resolves to, links inside resolved too."""
    real = entry.resolve()
    if entry.name in CACHE_DIRS or not real.exists():
        return
    if real.is_dir():
        shutil.copytree(
            real,
            into,
            ignore=shutil.ignore_patterns(*CACHE_DIRS),
            ignore_dangling_symlinks=True,
        )
    else:
        into.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(real, into)


def copy_entries(src: Path, into: Path) -> None:
    """copy_real for each entry of a directory, so each source is one installed item."""
    if not src.is_dir():
        return
    into.mkdir(parents=True)
    for entry in sorted(src.iterdir()):
        copy_real(entry, into / entry.name)


def freeze_guidance(dest: Path, custom: Sequence[str]) -> Guidance:
    """Copy the user's settings and guidance into `dest`, links resolved: the agent directory's
    PROFILE_FILES and PROFILE_DIRS, the HOME skill directories omp reads, and
    skills.customDirectories."""
    dest.mkdir(parents=True)
    for name in PROFILE_FILES:
        if (common.AGENT_DIR / name).is_file():
            copy_real(common.AGENT_DIR / name, dest / "agent" / name)
    for name in PROFILE_DIRS:
        copy_entries(common.AGENT_DIR / name, dest / "agent" / name)
    for rel in sandbox.HOME_GUIDANCE:
        copy_entries(Path.home() / rel, dest / "home" / rel)
    frozen_custom = [dest / "custom" / str(i) for i in range(len(custom))]
    for directory, into in zip(custom, frozen_custom, strict=True):
        copy_entries(Path(directory).expanduser(), into)
    manifest = {"custom": list(map(str, frozen_custom))}
    (dest / "frozen.json").write_text(json.dumps(manifest, indent=2))
    return Guidance(dest, tuple(frozen_custom))


def sandbox_profile(work: Path, models_yml: str | None, guidance: Guidance) -> Path:
    """The agent directory a sandboxed trial gets, beside its copy: the frozen settings and
    guidance without credentials, no sessions (link_history adds the fixture's), and a
    models.yml that sends the trial provider to the broker. Its links point into
    `guidance.root`."""
    profile = work.parent / "agent"
    profile.mkdir(mode=0o700)
    for name in PROFILE_FILES:
        if (src := guidance.agent / name).is_file():
            shutil.copyfile(src, profile / name)
    if models_yml is not None:
        (profile / "models.yml").write_text(models_yml)
    for name in PROFILE_DIRS:
        if (src := guidance.agent / name).is_dir():
            (profile / name).symlink_to(src, target_is_directory=True)
    return profile


def git_snapshot(root: Path, exclude: Sequence[Path]) -> dict[str, str]:
    """A repository's commit, uncommitted changes and untracked files, without the paths in
    `exclude`."""
    pathspec = [
        "--",
        ".",
        *(
            f":(exclude){p.relative_to(root)}"
            for p in exclude
            if p.is_relative_to(root) and p != root
        ),
    ]
    head = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "-q", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    diff = subprocess.run(
        ["git", "-C", str(root), "diff", "HEAD", "--binary", *pathspec],
        capture_output=True,
        check=True,
    ).stdout
    snap = {
        f"git-head:{root}": head,
        f"git-diff:{root}": hashlib.sha256(diff).hexdigest(),
    }
    for rel in git(
        root, "ls-files", "--others", "--exclude-standard", *pathspec
    ).splitlines():
        snap[f"{root}/{rel}"] = fingerprint(root / rel)
    return snap


def overlap_problem(real: Path, protected: Sequence[Path], shown: Path) -> str | None:
    """Why the writable bind `real` (canonical; `shown` as the eval wrote it) may not be
    mounted: it lies inside or around a protected path."""
    for path in protected:
        if real.is_relative_to(path) or path.is_relative_to(real):
            return (
                f"refused: CARGO_TARGET_DIR {shown} is writable in the sandbox and overlaps "
                f"{path}; put the build cache elsewhere"
            )
    return None


def cache_bind(cargo: Path, protected: Sequence[Path]) -> Path:
    """The canonical path to bind writable for CARGO_TARGET_DIR, resolved once and checked
    against `protected` as resolved, so a symlink changed later cannot redirect the mount."""
    real = cargo.resolve()
    if problem := overlap_problem(real, protected, cargo):
        raise ValueError(problem)
    return real


def guard_snapshot(
    paths: list[Path],
    *,
    artifacts: tuple[Path, ...] = (),
    exclude: Sequence[Path] = (),
) -> dict[str, str]:
    """Fingerprint guarded trees and files; reject trial artifacts anywhere we snapshot.
    The paths in `exclude` stay out."""

    def refuse(path: Path) -> None:
        if any(artifact.is_relative_to(path.resolve()) for artifact in artifacts):
            sys.exit(
                f"--out and trials.db must be outside guarded paths ({path.resolve()})"
            )

    skip = {p.resolve() for p in exclude}
    snap: dict[str, str] = {}
    for requested_root in paths:
        root = requested_root.resolve()
        refuse(root)
        if (root / ".git").exists():
            snap |= git_snapshot(root, exclude)
        elif root.is_file():
            snap[str(root)] = fingerprint(root)
        elif root.is_dir():
            snap |= tree_snapshot(root, skip, refuse if artifacts else None)
    return snap


def fingerprint(path: Path) -> str:
    st = path.stat()
    return f"{st.st_mtime_ns}:{st.st_size}"


def tree_snapshot(
    root: Path, skip: set[Path], refuse: Callable[[Path], None] | None
) -> dict[str, str]:
    """Every file under `root` but those in `skip` and cache directories; `refuse` checks
    each symlink's target."""
    snap = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        here = Path(dirpath)
        if refuse and here.is_symlink():
            refuse(here)
        dirnames[:] = [
            d
            for d in dirnames
            if d not in CACHE_DIRS and (here / d).resolve() not in skip
        ]
        for path in (here / f for f in filenames):
            if refuse and path.is_symlink():
                refuse(path)
            if path.resolve() not in skip:
                snap[str(path)] = fingerprint(path)
    return snap
