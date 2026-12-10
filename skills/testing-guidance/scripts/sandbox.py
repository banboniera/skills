"""Isolation for trial sessions: omp and every process it starts run in a bubblewrap sandbox on
a pasta network, and the provider credential stays outside.

Why omp itself runs inside: omp runs its bash tool on an embedded shell inside its own
process and reads, writes and edits files in-process, so no shell-wrapper setting confines
the tools while omp stays on the host. omp offers no tool sandbox of its own.

Credential broker: `omp auth-gateway stdio` runs on the host with the user's credentials. The
broker serves its pi-native routes (`GET /v1/pi/models`, `POST /v1/pi/stream`) on host
loopback to the sandbox. Inside, models.yml sends the trial model's provider to the broker
with `transport: pi-native`, preserving provider/model identity. Each session holds only a
bearer that can call priced models from that provider (including subagent and compaction
models) within its cost cap. The bearer is revoked when the session ends.

The sandbox: own user, PID, IPC, UTS, cgroup and network namespaces, no nested user
namespaces, a read-only host root, empty /tmp, /run and HOME (tmpfs) with only toolchain
directories bound back read-only, writable binds only where the trial names them, and a
pasta network that reaches the internet but no host address: host loopback only on the
forwarded ports, every other host address routed to a blackhole.
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from common import dollars
from trial_sessions import json_events

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

NS_GET_USERNS = (
    0xB701  # ioctl(2) on a namespace fd: _IO(0xb7, 0x1), its owning user namespace
)
DNS_FORWARD = "169.254.1.53"  # pasta answers DNS here with the host's resolver
LOCALHOST_NAMES = {"localhost", "localhost.localdomain"}  # IPv4 only in the sandbox
TOOLS = ("bwrap", "pasta", "nsenter", "ip")
# Host variables the sandbox keeps; everything else (tokens, sockets, agent paths) is dropped.
KEPT_ENV = (
    "LANG",
    "LANGUAGE",
    "TERM",
    "COLORTERM",
    "TZ",
    "USER",
    "LOGNAME",
    "SHELL",
    "PATH",
)
# Under HOME only these come back, read-only: toolchains, never configuration or credentials.
HOME_TOOLCHAINS = (
    ".rustup",
    ".nvm/versions",
    ".omp/plugins",
    ".omp/natives",
)
# User-level guidance omp reads under HOME: trial.py binds a copy frozen at the start of the
# invocation in place of each, so edits from other sessions cannot reach a trial.
HOME_GUIDANCE = (".agents/skills", ".claude/skills", ".codex/skills")
# Package caches seen through a throwaway overlay: present crates need no download, and
# nothing a trial writes reaches the host's cache.
HOME_OVERLAYS = (".cargo/registry", ".cargo/git")
# The broker buffers each response until the model finishes, so omp's first-event watchdog
# must outlast a whole turn.
STREAM_TIMEOUT_MS = str(60 * 60 * 1000)
# Fresh tmpfs over the host's: its sockets (docker, podman, dbus, X11) and temporary files.
PRIVATE_DIRS = ("/dev/shm", "/tmp", "/var/tmp", "/run")  # noqa: S108 - mount points of a fresh tmpfs, not files
READY_SECONDS = 30
# bwrap writes no event when its child maps the user; the child does it right after clone.
USER_MAP_SECONDS = 10
USER_MAP_POLL_SECONDS = 0.002
# A request's input cost before the provider counts it: a JSON context runs at 3 or more
# bytes a token, so 2 errs high. Output is bounded exactly, by the maxTokens the broker sets.
BYTES_PER_INPUT_TOKEN = 2
MIN_OUTPUT_TOKENS = 1024  # below this a turn cannot finish: refuse it instead
# Anthropic's default prompt-cache lifetime: after a longer pause a conversation's prefix is
# written to the cache again, so it is priced as a write.
CACHE_SECONDS = 300
# The provider's "slow down" answers (rate limit, overloaded): the runner backs off on them.
THROTTLE_STATUSES = frozenset({429, 529})
HOME = Path.home()
UID, GID = os.getuid(), os.getgid()


def hidden(path: Path) -> bool:
    """Whether the sandbox mounts an empty tmpfs over `path`: PRIVATE_DIRS and HOME."""
    return any(path.is_relative_to(m) for m in (*PRIVATE_DIRS, HOME))


class Unavailable(RuntimeError):  # noqa: N818 - reads as `sandbox.Unavailable`
    """The sandbox or the broker cannot run here: trials refuse to start (fail closed)."""


def require_tools() -> None:
    if missing := [tool for tool in TOOLS if shutil.which(tool) is None]:
        msg = f"sandbox needs {', '.join(missing)} on PATH (bubblewrap, passt, util-linux, iproute)"
        raise Unavailable(msg)


def host_addresses() -> list[str]:
    """Every non-loopback address of this host; the sandbox routes each to a blackhole."""
    out = subprocess.run(
        ["ip", "-j", "addr", "show"], capture_output=True, text=True, check=True
    ).stdout
    return sorted(
        {
            info["local"]
            for link in json.loads(out)
            for info in link.get("addr_info", [])
            if info.get("scope") != "host" and info.get("local")
        }
    )


def path_dirs_under_home(path: str) -> list[Path]:
    dirs = []
    for entry in path.split(os.pathsep):
        if not entry:
            continue
        p = Path(entry)
        if p.is_absolute() and p.is_relative_to(HOME):
            dirs.append(p)
    return dirs


def exposed(paths: Iterable[Path]) -> list[Path]:
    """Existing host paths to bind read-only: each path's real location, plus the real targets
    of its direct symlinked children (skills directories link out to their repositories)."""
    found: dict[Path, None] = {}
    for path in paths:
        if not path.exists():
            continue
        real = path.resolve()
        found[real] = None
        if real.is_dir():
            for child in real.iterdir():
                if child.is_symlink() and (target := child.resolve()).exists():
                    found[target] = None
    return list(found)


@dataclass(frozen=True)
class View:
    """What one sandboxed process sees beyond the read-only root and the empty HOME: its
    environment and working directory, host paths bound writable or read-only, and the host
    loopback ports forwarded to it."""

    env: Mapping[str, str]
    cwd: Path
    writable: Sequence[Path] = ()
    readonly: Sequence[Path] = ()
    ports: Sequence[int] = ()
    # (copy, path): a copy bound read-only where the original path is
    in_place: Sequence[tuple[Path, Path]] = ()


def sandbox_hosts(hosts: str) -> str:
    """The host's /etc/hosts with `localhost` on IPv4 alone.

    pasta forwards an opted-in port on the sandbox's ::1 to the host's ::1, where a service
    published on IPv4 only (Docker's IPv6 proxy for a container port) resets the connection.
    A client that tries ::1 first for `localhost` and gives up on a reset, as libpq's
    pg_isready does, then fails although 127.0.0.1 answers.
    """
    lines = []
    for line in hosts.splitlines():
        fields = line.partition("#")[0].split()
        if len(fields) > 1 and ":" in fields[0]:  # an IPv6 entry
            if names := [n for n in fields[1:] if n not in LOCALHOST_NAMES]:
                lines.append(" ".join([fields[0], *names]))
            continue
        lines.append(line)
    if not any(
        "localhost" in line.split() for line in lines if line.startswith("127.0.0.1")
    ):
        lines.insert(0, "127.0.0.1 localhost localhost.localdomain")
    return "\n".join(lines) + "\n"


class Sandbox:
    """Starts commands in the sandbox. One per invocation; safe to use from several threads."""

    def __init__(self, scratch: Path, extra_readonly: Sequence[Path] = ()) -> None:
        require_tools()
        self.scratch = scratch
        self.resolv = scratch / "resolv.conf"
        self.resolv.write_text(f"nameserver {DNS_FORWARD}\noptions edns0\n")
        self.hosts = scratch / "hosts"
        self.hosts.write_text(sandbox_hosts(Path("/etc/hosts").read_text()))
        self.toolchains = exposed(
            [
                *path_dirs_under_home(os.environ.get("PATH", "")),
                *(HOME / rel for rel in HOME_TOOLCHAINS),
                *extra_readonly,
            ]
        )
        self.overlays = [HOME / rel for rel in HOME_OVERLAYS if (HOME / rel).is_dir()]

    def env(self, extra: Mapping[str, str]) -> dict[str, str]:
        """The sandbox environment: kept host variables, the trial's, and the sandbox's own."""
        env = {
            k: v for k, v in os.environ.items() if k in KEPT_ENV or k.startswith("LC_")
        }
        env |= {
            "HOME": str(HOME),
            "XDG_RUNTIME_DIR": f"/run/user/{UID}",
            "PI_STREAM_FIRST_EVENT_TIMEOUT_MS": STREAM_TIMEOUT_MS,
            "PI_STREAM_IDLE_TIMEOUT_MS": STREAM_TIMEOUT_MS,
        }
        env.update(extra)
        return env

    def bwrap_args(self, view: View) -> list[str]:
        args = [
            "bwrap",
            "--unshare-user",
            "--uid",
            str(UID),
            "--gid",
            str(GID),
            "--disable-userns",
            "--unshare-net",
            "--unshare-pid",
            "--unshare-ipc",
            "--unshare-uts",
            "--unshare-cgroup-try",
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
        for private in PRIVATE_DIRS:
            args += ["--tmpfs", private]
        args += [
            "--perms",
            "0700",
            "--dir",
            f"/run/user/{UID}",
            "--tmpfs",
            str(HOME),
            "--ro-bind",
            str(self.resolv),
            os.path.realpath("/etc/resolv.conf"),
            "--ro-bind",
            str(self.hosts),
            os.path.realpath("/etc/hosts"),
        ]
        binds = [
            ("--ro-bind", p, p) for p in [*self.toolchains, *exposed(view.readonly)]
        ]
        binds += [("--ro-bind", copy.resolve(), path) for copy, path in view.in_place]
        binds += [("--bind", p.resolve(), p.resolve()) for p in view.writable]
        # Parents before children, so a writable directory inside a read-only one stays writable.
        for flag, source, dest in sorted(binds, key=lambda b: len(b[2].parts)):
            args += [flag, str(source), str(dest)]
        for path in self.overlays:
            args += ["--overlay-src", str(path), "--tmp-overlay", str(path)]
        args += ["--clearenv"]
        for key, value in view.env.items():
            args += ["--setenv", key, value]
        args += ["--chdir", str(view.cwd)]
        return args

    def popen(self, argv: Sequence[str], view: View, **kwargs: Any) -> subprocess.Popen:
        """Start `argv` in the sandbox once its network is in place; the Popen is bwrap's,
        whose exit status is the command's and whose death ends every process inside."""
        info_r, info_w = os.pipe()
        block_r, block_w = os.pipe()
        cmd = [
            *self.bwrap_args(view),
            "--info-fd",
            str(info_w),
            "--block-fd",
            str(block_r),
            "--",
            *argv,
        ]
        try:
            proc = subprocess.Popen(cmd, pass_fds=(info_w, block_r), **kwargs)
        except BaseException:
            os.close(info_r)
            os.close(block_w)
            raise
        finally:
            os.close(info_w)
            os.close(block_r)
        pid = None
        try:
            with os.fdopen(info_r, "rb") as info:
                pid = child_pid(info)
            self.connect(pid, view.ports)
        except BaseException as error:
            # Kill the sandbox's first process before closing the block pipe: its end-of-file
            # would release the command, and killing bwrap alone does not stop it before exec.
            # Without a PID it never got the network: at most its own loopback.
            if pid is not None:
                os.kill(pid, signal.SIGKILL)
            proc.kill()
            proc.communicate()  # reaps bwrap and closes its pipes
            os.close(block_w)
            if isinstance(error, subprocess.CalledProcessError):
                msg = f"sandbox network setup failed ({error.cmd[0]}): {error.stderr.strip()}"
                raise Unavailable(msg) from error
            raise
        os.write(block_w, b"1")
        os.close(block_w)
        return proc

    def run(
        self,
        argv: Sequence[str],
        view: View,
        *,
        timeout: float | None = None,
        stdin_text: str | None = None,
    ) -> subprocess.CompletedProcess:
        """subprocess.run(capture_output=True, text=True) in the sandbox."""
        proc = self.popen(
            argv,
            view,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        with proc:
            try:
                stdout, stderr = proc.communicate(stdin_text, timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
        return subprocess.CompletedProcess(list(argv), proc.returncode, stdout, stderr)

    def connect(self, pid: int, ports: Sequence[int]) -> None:
        """Blackhole every host address, then attach pasta. Routes come first: if this process
        dies between the two, the command gets no network rather than an open one."""
        # The user namespace owning the sandbox's network namespace maps this user to root, so
        # `ip` may change routes there; the sandboxed command runs in a namespace nested below
        # it and cannot. Asking the network namespace, set at clone, avoids racing bwrap's setup.
        wait_for_user_map(pid)
        with open(f"/proc/{pid}/ns/net", "rb") as net:  # noqa: PTH123 - an fd for ioctl
            owner = fcntl.ioctl(net.fileno(), NS_GET_USERNS)
        try:
            routes = "".join(
                f"route add blackhole {a}/{128 if ':' in a else 32}\n"
                for a in host_addresses()
            )
            subprocess.run(
                [
                    "nsenter",
                    "--preserve-credentials",
                    f"--user=/proc/self/fd/{owner}",
                    f"--net=/proc/{pid}/ns/net",
                    "ip",
                    "-batch",
                    "-",
                ],
                input=routes,
                pass_fds=(owner,),
                capture_output=True,
                text=True,
                check=True,
            )
            spec = ",".join(str(p) for p in sorted(set(ports))) or "none"
            # Given a PID, pasta quits once that process's network namespace is gone.
            subprocess.run(
                [
                    "pasta",
                    "--quiet",
                    "--config-net",
                    "--no-map-gw",
                    "--tcp-ports",
                    "none",
                    "--udp-ports",
                    "none",
                    "--tcp-ns",
                    spec,
                    "--udp-ns",
                    "none",
                    "--dns-forward",
                    DNS_FORWARD,
                    "--userns",
                    f"/proc/{os.getpid()}/fd/{owner}",  # pasta closes inherited descriptors first
                    str(pid),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
        finally:
            os.close(owner)


def child_pid(info: Any) -> int:
    """bwrap's --info-fd JSON: the sandboxed process's PID on the host."""
    data = b""
    while chunk := info.read1(4096):
        data += chunk
        try:
            return int(json.loads(data)["child-pid"])
        except json.JSONDecodeError:
            continue  # not all of it yet
    msg = "bwrap exited before starting the sandbox"
    raise Unavailable(msg)


def wait_for_user_map(pid: int) -> None:
    """Wait until bwrap's child has mapped this user into the namespace that owns its network.

    bwrap reports the child's PID before the child writes its uid_map. Until then this user
    is unmapped there, so `ip` started through nsenter loses CAP_NET_ADMIN at exec and the
    route fails with EPERM. The child maps that namespace before nesting the sandbox's own,
    so a nonempty /proc/<pid>/uid_map, whichever of the two it shows, means it is mapped.
    """
    deadline = time.monotonic() + USER_MAP_SECONDS
    path = Path(f"/proc/{pid}/uid_map")
    while not path.read_text().strip():  # a missing file: the child is gone
        if time.monotonic() > deadline:
            msg = f"bwrap did not map the sandbox's user within {USER_MAP_SECONDS}s"
            raise Unavailable(msg)
        time.sleep(USER_MAP_POLL_SECONDS)


SELFTEST = r"""
import json, os, socket, sys
host_pid, home, uid, open_port, closed_port = int(sys.argv[1]), sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
addresses = sys.argv[6:]
problems = []
try:
    os.kill(host_pid, 0)
    problems.append(f"host process {host_pid} is visible")
except ProcessLookupError:
    pass
for path in ("/run/docker.sock", "/var/run/docker.sock", "/run/podman", f"/run/user/{uid}/bus",
             f"/run/user/{uid}/podman", "/tmp/.X11-unix", f"{home}/.config", f"{home}/.aws",
             f"{home}/.ssh", f"{home}/.gnupg", f"{home}/.docker", f"{home}/.omp/agent", f"{home}/.local/share/keyrings"):
    if os.path.lexists(path):
        problems.append(f"{path} exists")
def reach(host, port):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family) as s:
        s.settimeout(3)
        try:
            s.connect((host, port))
        except OSError:
            return False
        return True
if not reach("127.0.0.1", open_port):
    problems.append(f"forwarded port {open_port} unreachable")
for host in ["127.0.0.1", *addresses]:
    if reach(host, closed_port):
        problems.append(f"host listener reachable at {host}:{closed_port}")
for target in ("/usr/omp-sandbox-probe", os.path.join(os.path.dirname(home), "omp-sandbox-probe")):
    try:
        open(target, "w").close()
        problems.append(f"{target} is writable")
    except OSError:
        pass
try:
    os.unshare(os.CLONE_NEWUSER)
    problems.append("can create user namespaces")
except OSError:
    pass
print(json.dumps(problems))
"""


def selftest(sandbox: Sandbox) -> None:
    """Prove the isolation on this host before any session: a host PID, host sockets, HOME
    credentials, a host listener (by loopback and every host address), the read-only root and
    nested user namespaces must all be out of reach, and a forwarded port must work."""
    with (
        socket.create_server(("0.0.0.0", 0), backlog=8) as closed,  # noqa: S104 - must answer on every host address for the probe
        socket.create_server(("127.0.0.1", 0), backlog=8) as forwarded,
        tempfile.TemporaryDirectory(dir=sandbox.scratch) as cwd,
    ):
        res = sandbox.run(
            [
                shutil.which("python3", path="/usr/bin:/bin") or "python3",
                "-c",
                SELFTEST,
                str(os.getpid()),
                str(HOME),
                str(UID),
                str(port := forwarded.getsockname()[1]),
                str(closed.getsockname()[1]),
                *(a for a in host_addresses() if "%" not in a),
            ],
            View(
                sandbox.env({}),
                Path(cwd),
                writable=[Path(cwd)],
                ports=[port],
            ),
            timeout=60,
        )
    if res.returncode != 0:
        msg = f"sandbox self-test exited {res.returncode}: {res.stderr.strip()[-2000:]}"
        raise Unavailable(msg)
    if problems := json.loads(res.stdout):
        msg = "sandbox self-test failed: " + "; ".join(problems)
        raise Unavailable(msg)


# --- credential broker -------------------------------------------------------------------


class BrokerServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: object, client_address: object) -> None:
        if isinstance(sys.exception(), ConnectionError):
            return  # a session closed its kept-alive connection; nothing was asked
        super().handle_error(request, client_address)


@dataclass(frozen=True)
class Turn:
    """A conversation's last request, as the provider counted it."""

    request_bytes: int
    messages: int  # how many messages it sent
    prefix: str  # context_digest of everything it sent
    cached_tokens: int  # cacheRead + cacheWrite: the prefix the next request reads back
    uncached_tokens: int  # its input after the last cache breakpoint
    at: float  # time.monotonic() when its reply arrived


def context_digest(context: dict, messages: int) -> str:
    """What a request shares with an earlier one as a cache prefix: the system prompt, the
    tools and its first `messages` messages."""
    head = [
        context.get("systemPrompt"),
        context.get("tools"),
        (context.get("messages") or [])[:messages],
    ]
    return hashlib.sha256(json.dumps(head, sort_keys=True).encode()).hexdigest()


def tokens_in(request_bytes: int) -> int:
    """At most this many tokens in so many bytes of JSON context."""
    return -(-max(request_bytes, 0) // BYTES_PER_INPUT_TOKEN)


@dataclass
class Grant:
    """One session's bearer: what it spent, what requests in flight hold, its cap, and each
    conversation's last request (key: omp's sessionId and the model)."""

    cap: Decimal
    spent: Decimal = Decimal(0)
    reserved: Decimal = Decimal(0)
    in_flight: int = 0
    revoked: bool = False
    refused: list[str] = field(default_factory=list)
    turns: dict[tuple[str, str], Turn] = field(default_factory=dict)


@dataclass(frozen=True)
class Price:
    """What one request to a model can cost, in USD per token, from the gateway's catalog."""

    write: Decimal  # the dearer of uncached input and cache write
    read: Decimal  # cache read
    output: Decimal
    max_tokens: int

    @classmethod
    def of(cls, model: dict) -> Price | None:
        cost, max_tokens = model.get("cost") or {}, model.get("maxTokens")
        try:
            input_rate = dollars(cost["input"]) / 1_000_000
            output_rate = dollars(cost["output"]) / 1_000_000
            write = dollars(cost.get("cacheWrite", 0)) / 1_000_000
            read = dollars(cost.get("cacheRead", cost["input"])) / 1_000_000
        except KeyError, TypeError, ArithmeticError:
            return None  # no usable price: requests to it are refused
        if not isinstance(max_tokens, int) or max_tokens <= 0:
            return None
        top = max(input_rate, write)
        return cls(top, min(read, top), output_rate, max_tokens)

    def input_cost(self, request_bytes: int, last: Turn | None) -> Decimal:
        """An upper bound on what a request's prompt costs. `last` is the same
        conversation's previous request when its prompt is a prefix of this one and its
        cache is still live: its cached tokens cost reads, the rest writes. Without it every
        byte may be a token written to the cache."""
        if last is None:
            return self.write * tokens_in(request_bytes)
        new = last.uncached_tokens + tokens_in(request_bytes - last.request_bytes)
        return self.read * last.cached_tokens + self.write * new

    def reservation(
        self, input_cost: Decimal, wanted_tokens: int, available: Decimal
    ) -> tuple[Decimal, int] | None:
        """What to reserve for a request and the output tokens it may use within `available`;
        None when not even a short reply fits."""
        room = available - input_cost
        tokens = min(wanted_tokens, int(room / self.output)) if room > 0 else 0
        if tokens < min(MIN_OUTPUT_TOKENS, wanted_tokens):
            return None
        return input_cost + tokens * self.output, tokens


class Broker:
    """Serves one provider's models to sandboxed sessions through `omp auth-gateway stdio`."""

    def __init__(self, model: str, log: Path) -> None:
        """`model` is the trial model as `provider/id`; sessions may call any model of its
        provider (subagent roles), each bearer within its session's cost cap."""
        provider, _, model_id = model.partition("/")
        if not provider or not model_id:
            msg = f"--model {model!r}: the sandbox needs an exact provider/id"
            raise Unavailable(msg)
        self.provider = provider
        self.lock = threading.Condition()
        self.grants: dict[str, Grant] = {}
        self.prices: dict[str, Price | None] = {}
        self.pending: dict[int, dict | None] = {}
        self.next_id = 0
        self.failure = ""
        self.throttled = (
            0  # throttled answers from the provider, for the runner's backoff
        )
        self.log = log.open("a")
        self.gateway = subprocess.Popen(
            ["omp", "auth-gateway", "stdio"],
            cwd=tempfile.gettempdir(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.log,
            text=True,
        )
        self.ready = threading.Event()
        self.reader = threading.Thread(target=self.read_gateway, daemon=True)
        self.reader.start()
        if not self.ready.wait(READY_SECONDS):
            self.close()
            msg = f"omp auth-gateway stdio did not start: {self.failure or 'no ready line'}"
            raise Unavailable(msg)
        broker = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                broker.serve(self, None)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                broker.serve(self, self.rfile.read(length))

            def log_message(self, fmt: str, *args: object) -> None:
                pass  # refusals are recorded on the bearer's grant

        self.server = BrokerServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        wanted = model.partition(":")[0]  # a thinking suffix is no part of the id
        if wanted not in self.load_prices():
            self.close()
            msg = f"the credential broker cannot serve {wanted}: no credential for it on this host"
            raise Unavailable(msg)

    def read_gateway(self) -> None:
        assert self.gateway.stdout is not None  # noqa: S101 - opened with PIPE above
        # The gateway's protocol lines are JSON; anything else is noise.
        for message in json_events(self.gateway.stdout):
            if message.get("ready"):
                self.ready.set()
                continue
            with self.lock:
                if message.get("id") in self.pending:
                    self.pending[message["id"]] = message
                    self.lock.notify_all()
        with self.lock:
            self.failure = (
                self.failure or f"omp auth-gateway exited {self.gateway.wait()}"
            )
            self.lock.notify_all()

    def call(self, path: str, body: dict | None) -> dict:
        """Wait for the gateway's reply, or synthesize a 502 without an `id` if none arrives."""
        assert self.gateway.stdin is not None  # noqa: S101 - opened with PIPE above
        with self.lock:
            if self.failure:
                return {"status": 502, "body": {"error": self.failure}}
            self.next_id += 1
            request_id = self.next_id
            self.pending[request_id] = None
            line = {"id": request_id, "path": path} | (
                {"body": body} if body is not None else {}
            )
            try:
                self.gateway.stdin.write(json.dumps(line) + "\n")
                self.gateway.stdin.flush()
            except OSError as error:
                self.failure = f"omp auth-gateway stdin: {error}"
            while self.pending[request_id] is None and not self.failure:
                self.lock.wait()
            answer = self.pending.pop(request_id)
        return answer or {"status": 502, "body": {"error": self.failure}}

    def load_prices(self) -> dict[str, Price | None]:
        """The provider's served models and their prices, kept for reservations."""
        answer = self.call("/v1/pi/models", None)
        body = answer.get("body") if answer["status"] == HTTPStatus.OK else None
        models = body.get("models") or [] if isinstance(body, dict) else []
        prices = {
            f"{m.get('provider')}/{m.get('id')}": Price.of(m)
            for m in models
            if m.get("provider") == self.provider
        }
        with self.lock:
            self.prices = prices
        return prices

    def issue(self, cap: Decimal) -> str:
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.grants[token] = Grant(cap)
        return token

    def revoke(self, token: str) -> Grant:
        """End a session's bearer once its requests in flight finish; their cost counts."""
        with self.lock:
            grant = self.grants[token]
            grant.revoked = True
            while grant.in_flight and not self.failure:
                self.lock.wait()
            return grant

    def grant_for(self, header: str) -> Grant | None:
        scheme, _, token = header.partition(" ")
        if scheme != "Bearer":
            return None
        with self.lock:
            for known, grant in self.grants.items():
                if hmac.compare_digest(known, token):
                    return grant
        return None

    def serve(self, handler: BaseHTTPRequestHandler, raw: bytes | None) -> None:
        path = urlsplit(handler.path).path
        grant = self.grant_for(handler.headers.get("Authorization", ""))
        if grant is None or grant.revoked:
            reply(handler, 401, {"error": "unknown or revoked trial bearer"})
            return
        if raw is None and path == "/v1/pi/models":
            answer = self.call(path, None)
            body = answer.get("body") or {}
            if answer["status"] == HTTPStatus.OK:
                body = {
                    **body,
                    "models": [
                        m
                        for m in body.get("models", [])
                        if m.get("provider") == self.provider
                    ],
                }
            reply(handler, answer["status"], body)
            return
        if raw is None or path != "/v1/pi/stream":
            self.refuse(handler, grant, 404, f"{handler.command} {path}")
            return
        self.stream(handler, grant, raw)

    def price_of(self, model: object) -> Price | None:
        """The price of one of this provider's models; None refuses the request."""
        if not isinstance(model, str) or model.partition("/")[0] != self.provider:
            return None
        with self.lock:
            price = self.prices.get(model)
        return price or self.load_prices().get(model)  # served since startup, or never

    def stream(self, handler: BaseHTTPRequestHandler, grant: Grant, raw: bytes) -> None:
        body = json.loads(raw)
        # omp's pi-native client names the model in `modelId`; the stdio gateway reads `model`.
        model = body.get("model") or body.get("modelId")
        price = self.price_of(model)
        if price is None:
            self.refuse(handler, grant, 403, f"model {model}")
            return
        options = body.get("options") if isinstance(body.get("options"), dict) else {}
        wanted = options.get("maxTokens")
        if not isinstance(wanted, int) or not 0 < wanted <= price.max_tokens:
            wanted = price.max_tokens
        context = body.get("context") if isinstance(body.get("context"), dict) else {}
        key = (str(options.get("sessionId") or ""), model)
        sent = len(context.get("messages") or [])
        input_cost = price.input_cost(
            len(raw), self.cached_turn(grant, key, raw, context)
        )
        # Reserve before dispatch, atomically with every other request on this bearer:
        # requests in flight can never together pass the cap, and the reply's length is
        # bounded by what the reservation covers.
        with self.lock:
            available = grant.cap - grant.spent - grant.reserved
            held = price.reservation(input_cost, wanted, available)
            if held is not None:
                reserved, tokens = held
                grant.reserved += reserved
                grant.in_flight += 1
                self.lock.notify_all()
        if held is None:
            self.refuse(
                handler,
                grant,
                402,
                f"cost cap ${grant.cap}: ${available} left after spend and requests in flight",
            )
            return
        body = {**body, "model": model, "options": {**options, "maxTokens": tokens}}
        answer: dict = {"status": 502, "body": {"error": "the gateway call failed"}}
        try:
            answer = self.call("/v1/pi/stream", body)
        finally:
            response_body = answer.get("body")
            cost, usage = stream_usage(response_body)
            with self.lock:
                grant.reserved -= reserved
                if cost is not None:
                    grant.spent += cost
                elif answer["status"] == HTTPStatus.OK or "id" not in answer:
                    # A stream ran or its reply was lost; either may have been billed.
                    grant.spent += reserved
                grant.in_flight -= 1
                self.throttled += stream_throttled(answer["status"], response_body)
                if usage is not None:
                    grant.turns[key] = Turn(
                        len(raw),
                        sent,
                        context_digest(context, sent),
                        usage["cacheRead"] + usage["cacheWrite"],
                        usage["input"],
                        time.monotonic(),
                    )
                self.lock.notify_all()
        reply(handler, answer["status"], response_body, answer.get("encoding"))

    def cached_turn(
        self, grant: Grant, key: tuple[str, str], raw: bytes, context: dict
    ) -> Turn | None:
        """The conversation's previous request when this one extends it and its cache is
        still live, so its counted prefix bounds this request's cache reads."""
        with self.lock:
            last = grant.turns.get(key)
        if (
            last is None
            or time.monotonic() - last.at > CACHE_SECONDS
            or len(raw) < last.request_bytes
            or len(context.get("messages") or []) < last.messages
            or context_digest(context, last.messages) != last.prefix
        ):
            return None
        return last

    def refuse(
        self, handler: BaseHTTPRequestHandler, grant: Grant, status: int, what: str
    ) -> None:
        with self.lock:
            grant.refused.append(what)
        reply(handler, status, {"error": f"refused by the trial broker: {what}"})

    def close(self) -> None:
        if hasattr(self, "server"):
            self.server.shutdown()
            self.server.server_close()
        if self.gateway.stdin is not None:
            self.gateway.stdin.close()
        try:
            self.gateway.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.gateway.kill()
            self.gateway.wait()
        self.reader.join(timeout=10)  # it ends at the gateway's end of output
        if self.gateway.stdout is not None:
            self.gateway.stdout.close()
        self.log.close()


def final_events(body: object) -> Iterator[dict]:
    """A pi-native SSE body's done and error events."""
    if not isinstance(body, str):
        return
    for line in body.splitlines():
        if not line.startswith("data: ") or line == "data: [DONE]":
            continue
        try:
            event = json.loads(line[6:])
        except json.JSONDecodeError:
            continue  # SSE comments and keepalives
        if isinstance(event, dict) and event.get("type") in ("done", "error"):
            yield event


def stream_usage(body: object) -> tuple[Decimal | None, dict[str, int] | None]:
    """The cost reported by a final pi-native SSE event, if any, and a done event's
    prompt token counts: input, cacheRead and cacheWrite."""
    cost, counts = None, None
    for event in final_events(body):
        message = event.get("message") or event.get("error")
        usage = (message.get("usage") or {}) if isinstance(message, dict) else {}
        total = (usage.get("cost") or {}).get("total")
        if isinstance(total, int | float):
            cost = dollars(total)
        fields = {k: usage.get(k) for k in ("input", "cacheRead", "cacheWrite")}
        complete = all(isinstance(v, int) and v >= 0 for v in fields.values())
        counts = fields if event["type"] == "done" and complete else None
    return cost, counts


def stream_throttled(status: int, body: object) -> bool:
    """Whether the provider throttled a request: by its HTTP status or its error event's."""
    return status in THROTTLE_STATUSES or any(
        isinstance(error := event.get("error"), dict)
        and error.get("errorStatus") in THROTTLE_STATUSES
        for event in final_events(body)
    )


def reply(
    handler: BaseHTTPRequestHandler,
    status: int,
    body: object,
    encoding: str | None = None,
) -> None:
    if isinstance(body, str):
        data = base64.b64decode(body) if encoding == "base64" else body.encode()
        ctype = (
            "application/octet-stream" if encoding == "base64" else "text/event-stream"
        )
    else:
        data, ctype = json.dumps(body).encode(), "application/json"
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
    except BrokenPipeError, ConnectionResetError:
        pass  # the session was stopped (a trigger probe ends at its verdict); its cost still counts


def broker_models_yml(provider: str, port: int, token: str) -> str:
    """models.yml for the sandboxed profile: the trial provider goes to the broker; no other
    provider and no key from the user's models.yml enters the sandbox."""
    return json.dumps(
        {
            "providers": {
                provider: {
                    "baseUrl": f"http://127.0.0.1:{port}",
                    "apiKey": token,
                    "transport": "pi-native",
                }
            }
        },
        indent=2,
    )
