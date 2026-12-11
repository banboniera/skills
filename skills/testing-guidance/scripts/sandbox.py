"""Build an isolated bubblewrap command with only named writable host paths."""

from __future__ import annotations

import json
import os
import shutil
import socket as net
import subprocess
import sys
import tempfile
import threading
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

KEPT_ENV = {
    "LANG",
    "LANGUAGE",
    "TERM",
    "COLORTERM",
    "TZ",
    "USER",
    "LOGNAME",
    "SHELL",
    "PATH",
}
HOME_TOOLCHAINS = (".rustup", ".nvm/versions", ".omp/plugins", ".omp/natives")
PRIVATE_DIRS = (
    Path("/dev") / "shm",
    Path("/") / "tmp",
    Path("/var") / "tmp",
    Path("/run"),
)
FORWARD = Path(__file__).with_name("forward.py").resolve()


@dataclass(frozen=True)
class Relay:
    socket: Path
    port: int


@dataclass(frozen=True)
class View:
    cwd: Path
    rw: Sequence[Path]
    ro: Sequence[Path] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    relay: Relay | None = None


def require() -> None:
    if shutil.which("bwrap") is None:
        msg = "testing-guidance needs bubblewrap (bwrap on PATH)"
        raise SystemExit(msg)


def _environment(extra: Mapping[str, str], home: Path) -> dict[str, str]:
    kept = {
        key: value
        for key, value in os.environ.items()
        if key in KEPT_ENV or key.startswith("LC_")
    }
    return {
        **kept,
        "PI_STREAM_FIRST_EVENT_TIMEOUT_MS": "3600000",
        "PI_STREAM_IDLE_TIMEOUT_MS": "3600000",
        **extra,
        "HOME": str(home),
        "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}",
    }


def _toolchains(home: Path, path: str) -> set[Path]:
    path_dirs = (Path(part) for part in path.split(os.pathsep) if part)
    dirs = {home / entry for entry in HOME_TOOLCHAINS} | {
        directory
        for directory in path_dirs
        if directory != home and directory.is_relative_to(home)
    }
    dirs = {
        directory
        for directory in dirs
        if directory.is_dir() and directory.resolve() != home
    }
    # PATH may contain symlinks into toolchains hidden by the empty HOME.
    links = {
        child.resolve()
        for directory in dirs
        for child in directory.iterdir()
        if child.is_symlink() and child.exists()
    }
    omp = shutil.which("omp", path=path)
    if omp:
        dirs.add(Path(omp).resolve())
    # A home-installed Python can have its bin directory on PATH while
    # importing the standard library from the sibling lib directory.
    prefix = Path(sys.base_prefix).resolve()
    if prefix != home and prefix.is_relative_to(home):
        dirs.add(prefix)
    return dirs | {
        target for target in links if target.is_relative_to(home) and target != home
    }


def _binds(rw: Sequence[Path], ro: Sequence[Path]) -> list[str]:
    mounts = {p.absolute(): ("--ro-bind", p.resolve()) for p in ro}
    for p in rw:
        dest = p.resolve()
        mounts[dest] = ("--bind", dest)
    args = []
    for dest in sorted(mounts, key=lambda p: (len(p.parts), p)):
        flag, source = mounts[dest]
        args.extend((flag, str(source), str(dest)))
    return args


def argv(cmd: Sequence[str], view: View) -> list[str]:
    home = Path.home().resolve()
    process_env = _environment(view.env, home)
    readable = _toolchains(home, process_env.get("PATH", os.defpath))
    readable.update(view.ro)
    if relay := view.relay:
        endpoint = relay.socket.resolve()
        readable.update((FORWARD, endpoint))
        cmd = [
            "python3",
            "-I",
            str(FORWARD),
            "--port",
            str(relay.port),
            "--socket",
            str(endpoint),
            "--",
            *cmd,
        ]
    args = [
        "bwrap",
        "--unshare-user",
        "--uid",
        str(os.getuid()),
        "--gid",
        str(os.getgid()),
        "--disable-userns",
        "--unshare-pid",
        "--as-pid-1",
        "--unshare-ipc",
        "--unshare-uts",
        "--unshare-cgroup-try",
        "--unshare-net",
        "--die-with-parent",
        "--new-session",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
    ]
    # When PID 1 (the command, or the forwarder waiting for it) exits,
    # Linux kills every process left behind in the namespace.
    for path in (*PRIVATE_DIRS, home):
        args.extend(("--tmpfs", str(path)))
    args.extend(("--perms", "0700", "--dir", process_env["XDG_RUNTIME_DIR"]))
    args.extend(_binds(view.rw, sorted(readable)))
    args.append("--clearenv")
    for name, value in process_env.items():
        args.extend(("--setenv", name, value))
    return [*args, "--chdir", str(view.cwd.resolve()), "--", *cmd]


_PROBE = """
import json, os, socket, sys
canary, outside, forwarded = sys.argv[1:]
problems = []
if os.access(canary, os.R_OK):
    problems.append('host HOME canary is readable')
try:
    with socket.create_connection(('127.0.0.1', int(outside)), timeout=1):
        problems.append('host TCP listener is reachable')
except (ConnectionRefusedError, TimeoutError):
    # An unshared network has no route to this host listener.
    pass
try:
    with socket.create_connection(('127.0.0.1', int(forwarded)), timeout=2) as conn:
        if conn.recv(1) != b'!':
            problems.append('forwarded port did not reach the Unix socket')
except (ConnectionError, TimeoutError) as error:
    problems.append(f'forwarded port is unreachable: {error}')
print(json.dumps(problems))
"""


def selftest(scratch: Path) -> list[str]:
    require()
    with (
        tempfile.NamedTemporaryFile(dir=Path.home()) as canary,
        tempfile.TemporaryDirectory(prefix="omp-probe-") as relay_dir,
        net.create_server(("127.0.0.1", 0)) as outside,
        net.socket(net.AF_UNIX) as listener,
    ):
        endpoint = Path(relay_dir) / "probe.sock"
        listener.bind(str(endpoint))
        listener.listen()
        listener.settimeout(4)

        def reply() -> None:
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                return  # The client reports a failed relay probe.
            with conn, suppress(ConnectionError):
                conn.sendall(b"!")

        worker = threading.Thread(target=reply, daemon=True)
        worker.start()
        port = 18765  # Each probe has its own network namespace.
        args = argv(
            [
                "python3",
                "-I",
                "-c",
                _PROBE,
                canary.name,
                str(outside.getsockname()[1]),
                str(port),
            ],
            View(scratch, rw=[scratch], relay=Relay(endpoint, port)),
        )
        try:
            result = subprocess.run(
                args, capture_output=True, text=True, timeout=5, check=False
            )
        except subprocess.TimeoutExpired:
            return ["sandbox self-test timed out"]
    if result.returncode:
        return [
            f"sandbox self-test exited {result.returncode}: {result.stderr.strip()}"
        ]
    return json.loads(result.stdout)
