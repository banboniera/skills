"""Tests for sandbox.py and the trial isolation built on it: python3 -m unittest discover -s <this dir>.

The sandbox tests run bwrap and pasta for real and skip where they cannot start; the broker
tests use a fake `omp auth-gateway stdio` and loopback HTTP only.
"""

import argparse
import contextlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from decimal import Decimal
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch

import common
import sandbox
from common import expand_env
from runner import start_isolation
from workspace import Guidance, freeze_guidance, sandbox_profile


def sandbox_available() -> bool:
    try:
        sandbox.require_tools()
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            jail = sandbox.Sandbox(Path(d))
            view = sandbox.View(jail.env({}), Path(d), [Path(d)])
            res = jail.run(["true"], view, timeout=30)
    except sandbox.Unavailable, OSError:
        return False
    return res.returncode == 0


SANDBOX = sandbox_available()


@unittest.skipUnless(SANDBOX, "bwrap and pasta cannot start a sandbox here")
class Isolation(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)

    def run_python(self, jail: sandbox.Sandbox, code: str, *args: str, ports=()):
        return jail.run(
            ["/usr/bin/python3", "-c", code, *args],
            sandbox.View(jail.env({}), self.scratch, [self.scratch], ports=ports),
            timeout=60,
        )

    def test_the_self_test_passes_on_this_host(self) -> None:
        sandbox.selftest(sandbox.Sandbox(self.scratch))

    def test_the_self_test_fails_when_a_host_socket_is_exposed(self) -> None:
        bus = Path(f"/run/user/{os.getuid()}")
        if not (bus / "bus").exists():
            self.skipTest("no session bus socket on this host")
        exposed = sandbox.Sandbox(self.scratch, [bus])
        with self.assertRaisesRegex(sandbox.Unavailable, "bus exists"):
            sandbox.selftest(exposed)

    def test_host_addresses_are_unreachable_only_through_the_blackholes(self) -> None:
        jail = sandbox.Sandbox(self.scratch)
        # pasta copies the default route's address into the namespace, where it is local.
        others = [a for a in sandbox.host_addresses() if ":" not in a]
        probe = (
            "import socket, sys\n"
            "for host in sys.argv[2:]:\n"
            "    with socket.socket() as s:\n"
            "        s.settimeout(3)\n"
            "        print(host, s.connect_ex((host, int(sys.argv[1]))) == 0)\n"
        )
        with socket.create_server(("0.0.0.0", 0)) as listener:  # noqa: S104 - every host address
            port = str(listener.getsockname()[1])
            blocked = self.run_python(jail, probe, port, *others)
            with patch.object(sandbox, "host_addresses", return_value=[]):
                open_ = self.run_python(jail, probe, port, *others)
        self.assertNotIn(" True", blocked.stdout, blocked.stdout + blocked.stderr)
        if " True" not in open_.stdout:
            self.skipTest("no host address outside the namespace's own subnet")

    def test_only_forwarded_loopback_ports_reach_the_host(self) -> None:
        jail = sandbox.Sandbox(self.scratch)
        probe = (
            "import socket, sys\n"
            "for port in sys.argv[1:]:\n"
            "    with socket.socket() as s:\n"
            "        print(port, s.connect_ex(('127.0.0.1', int(port))) == 0)\n"
        )
        with (
            socket.create_server(("127.0.0.1", 0)) as opted,
            socket.create_server(("127.0.0.1", 0)) as other,
        ):
            ports = [opted.getsockname()[1], other.getsockname()[1]]
            res = self.run_python(jail, probe, *map(str, ports), ports=ports[:1])
        self.assertEqual(
            res.stdout.split("\n")[:2], [f"{ports[0]} True", f"{ports[1]} False"]
        )

    def test_localhost_reaches_a_forwarded_ipv4_only_service(self) -> None:
        # A client that stops at the first address localhost resolves to, as pg_isready does
        # on a reset: on ::1 it would reach the host's ::1, where this service is not.
        jail = sandbox.Sandbox(self.scratch)
        probe = (
            "import socket, sys\n"
            "first = socket.getaddrinfo('localhost', int(sys.argv[1]), type=socket.SOCK_STREAM)[0]\n"
            "with socket.socket(first[0]) as s:\n"
            "    s.settimeout(5)\n"
            "    print(first[4][0], s.connect_ex(first[4]) == 0)\n"
        )
        with socket.create_server(("127.0.0.1", 0)) as service:
            port = service.getsockname()[1]
            res = self.run_python(jail, probe, str(port), ports=[port])
        self.assertEqual(res.stdout.strip(), "127.0.0.1 True", res.stderr)

    def test_a_failed_network_setup_never_starts_the_command(self) -> None:
        marker = self.scratch / "started"
        jail = sandbox.Sandbox(self.scratch)
        with (
            patch.object(sandbox, "DNS_FORWARD", "not-an-address"),
            self.assertRaisesRegex(sandbox.Unavailable, "network setup failed"),
        ):
            jail.run(
                ["touch", str(marker)],
                sandbox.View(jail.env({}), self.scratch, [self.scratch]),
                timeout=30,
            )
        self.assertFalse(marker.exists())

    def test_routes_wait_until_the_namespace_maps_this_user(self) -> None:
        # The window bwrap leaves open, held open: a user namespace with no uid_map yet.
        unmapped = subprocess.Popen(
            ["unshare", "--user", "--net", "sh", "-c", "echo ready; exec sleep 60"],
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(unmapped.wait)
        self.addCleanup(unmapped.kill)
        self.assertEqual(unmapped.stdout.readline(), "ready\n")
        unmapped.stdout.close()
        pid = unmapped.pid
        route = [
            "nsenter",
            "--preserve-credentials",
            f"--user=/proc/{pid}/ns/user",
            f"--net=/proc/{pid}/ns/net",
            "ip",
            "route",
        ]
        early = subprocess.run(
            [*route, "add", "blackhole", "192.0.2.1/32"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertIn("Operation not permitted", early.stderr)  # the reported failure
        with (
            patch.object(sandbox, "USER_MAP_SECONDS", 0.05),
            self.assertRaisesRegex(
                sandbox.Unavailable, "did not map the sandbox's user"
            ),
        ):
            sandbox.Sandbox(self.scratch).connect(pid, [])
        uid_map = os.open(f"/proc/{pid}/uid_map", os.O_WRONLY)
        os.write(uid_map, f"0 {os.getuid()} 1\n".encode())
        os.close(uid_map)
        sandbox.Sandbox(self.scratch).connect(pid, [])
        routes = subprocess.run(
            [*route, "show"], capture_output=True, text=True, check=True
        )
        self.assertIn("blackhole", routes.stdout)

    def test_concurrent_sandbox_starts_all_get_their_network(self) -> None:
        jail = sandbox.Sandbox(self.scratch)
        view = sandbox.View(jail.env({}), self.scratch, [self.scratch])
        failures: list[str] = []

        def start() -> None:
            try:
                jail.run(["true"], view, timeout=60)
            except sandbox.Unavailable as error:
                failures.append(str(error))

        for _ in range(4):
            starts = [threading.Thread(target=start) for _ in range(25)]
            for thread in starts:
                thread.start()
            for thread in starts:
                thread.join()
        self.assertEqual(failures, [])


class Hosts(unittest.TestCase):
    def test_localhost_names_only_the_ipv4_loopback(self) -> None:
        fedora = (
            "# Loopback entries; do not change.\n"
            "127.0.0.1   localhost localhost.localdomain localhost4\n"
            "::1         localhost localhost.localdomain localhost6\n"
            "::1         localhost\n"
            "127.0.0.1\tkubernetes.docker.internal\n"
        )
        self.assertEqual(
            sandbox.sandbox_hosts(fedora),
            "# Loopback entries; do not change.\n"
            "127.0.0.1   localhost localhost.localdomain localhost4\n"
            "::1 localhost6\n"
            "127.0.0.1\tkubernetes.docker.internal\n",
        )
        self.assertEqual(
            sandbox.sandbox_hosts("::1 localhost\n"),
            "127.0.0.1 localhost localhost.localdomain\n",
        )


class FailClosed(unittest.TestCase):
    def test_a_missing_tool_refuses_the_run(self) -> None:
        args = argparse.Namespace(no_sandbox=False, sandbox_ro=None, model=None)
        real = shutil.which
        with (
            patch.object(
                sandbox.shutil,
                "which",
                side_effect=lambda name, **_: None if name == "pasta" else real(name),
            ),
            self.assertRaises(SystemExit) as refused,
        ):
            start_isolation(args, None, None)
        self.assertIn("refusing to run without the sandbox", str(refused.exception))
        self.assertIn("pasta", str(refused.exception))

    def test_no_sandbox_runs_on_the_host_and_says_so(self) -> None:
        args = argparse.Namespace(no_sandbox=True, sandbox_ro=None, model=None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertIsNone(start_isolation(args, None, None))
        self.assertIn("sandbox off (--no-sandbox)", out.getvalue())


class EnvExpansion(unittest.TestCase):
    def test_braced_names_expand_and_bare_dollars_stay(self) -> None:
        with patch.dict(os.environ, {"HOME": "/home/u", "PATH": "/usr/bin"}):
            env = expand_env(
                {
                    "PATH": "${TRIAL_COPY}/.omp-trial/refuse:${PATH}",
                    "CARGO_TARGET_DIR": "${HOME}/.cache/omp-trials/cargo-target",
                    "DATA": "${EVAL_SET_DIR}/data",
                    "LITERAL": "$HOME and $ and ${not-a-name}",
                },
                Path("/sets/x"),
                Path("/trials/omp-trial-1/project"),
            )
        self.assertEqual(
            env,
            {
                "PATH": "/trials/omp-trial-1/project/.omp-trial/refuse:/usr/bin",
                "CARGO_TARGET_DIR": "/home/u/.cache/omp-trials/cargo-target",
                "DATA": "/sets/x/data",
                "LITERAL": "$HOME and $ and ${not-a-name}",
            },
        )

    def test_an_undefined_name_is_an_error(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            self.assertRaisesRegex(ValueError, r"\$\{MISSING\} is not defined"),
        ):
            expand_env({"X": "${MISSING}"}, Path("/sets/x"), None)


FAKE_GATEWAY = """\
import json, sys, threading
if sys.argv[1:3] != ["auth-gateway", "stdio"]:
    sys.exit(2)
print(json.dumps({"ready": True, "version": "test"}), flush=True)
out = threading.Lock()
price = {"input": 1, "output": 10, "cacheWrite": 1.25}  # USD per million tokens
opus = {"input": 4, "output": 20, "cacheRead": 0.2, "cacheWrite": 5}
conversations = {}

def usage_of(sent):
    \"\"\"A fixed cost, or Anthropic's prompt caching: the last prompt is read back, the rest
    written, at 4 bytes a token.\"\"\"
    context, options = sent["context"], sent["options"]
    if not context.get("grow"):
        return {"cost": {"total": context.get("cost", 0.003)}}
    tokens = len(json.dumps(context)) // 4
    last = conversations.get(options["sessionId"], 0)
    read = last if tokens >= last else 0
    conversations[options["sessionId"]] = tokens
    output = min(options["maxTokens"], 1000)
    total = (read * opus["cacheRead"] + (tokens - read) * opus["cacheWrite"]
             + output * opus["output"]) / 1e6
    return {"input": 0, "cacheRead": read, "cacheWrite": tokens - read, "output": output,
            "cost": {"total": total}}

def answer(request):
    status = request.get("body", {}).get("context", {}).get("status", 200)
    if request["path"] == "/v1/pi/models":
        body = {"models": [{"provider": "p", "id": "m", "cost": price, "maxTokens": 4000},
                           {"provider": "p", "id": "big", "cost": opus, "maxTokens": 128000},
                           {"provider": "q", "id": "x", "cost": price, "maxTokens": 4000}]}
    elif status != 200:
        body = {"error": "gateway refused before streaming"}
    else:
        sent = request["body"]
        if hold := sent["context"].get("hold"):
            open(hold).read()  # a FIFO: blocks until the test releases this request
        message = {"model": sent["model"], "maxTokens": sent["options"]["maxTokens"]}
        if not sent["context"].get("omit_usage"):
            message["usage"] = usage_of(sent)
        done = {"type": "done", "message": message}
        if failed := sent["context"].get("error_status"):
            done = {"type": "error", "reason": "error",
                    "error": {"stopReason": "error", "errorStatus": failed,
                              "usage": {"cost": {"total": 0}}}}
        body = ": keepalive\\n\\ndata: " + json.dumps(done) + "\\n\\ndata: [DONE]\\n\\n"
    with out:
        print(json.dumps({"id": request["id"], "status": status, "body": body}), flush=True)

# The real gateway answers requests concurrently, in completion order.
for line in sys.stdin:
    request = json.loads(line)
    if request.get("body", {}).get("context", {}).get("disconnect"):
        break  # exit after receiving the stream request, before sending an answer
    threading.Thread(target=answer, args=(request,)).start()
"""


class Broker(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        fake = root / "bin/omp"
        fake.parent.mkdir()
        fake.write_text(f"#!{sys.executable}\n{FAKE_GATEWAY}")
        fake.chmod(0o755)
        path = patch.dict(
            os.environ, {"PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}"}
        )
        path.start()
        self.addCleanup(path.stop)
        self.log = root / "broker.log"

    def request(self, broker: sandbox.Broker, token: str, body: dict | None = None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{broker.port}/v1/pi/{'stream' if body else 'models'}",
            data=json.dumps(body).encode() if body else None,
            headers={"Authorization": f"Bearer {token}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as res:  # noqa: S310 - fixed http URL on loopback
                return res.status, res.headers["Content-Type"], res.read().decode()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.headers["Content-Type"], error.read().decode()

    def test_a_bearer_spends_within_its_cap_on_its_provider_until_revoked(self) -> None:
        broker = sandbox.Broker("p/m", self.log)
        self.addCleanup(broker.close)
        token = broker.issue(Decimal("0.05"))
        status, _, body = self.request(broker, token)
        self.assertEqual(
            (status, [m["id"] for m in json.loads(body)["models"]]),
            (200, ["m", "big"]),  # the provider's models only
        )
        stream = {"modelId": "p/m", "context": {"cost": 0.03}}
        first = self.request(broker, token, stream)
        self.assertEqual(first[:2], (200, "text/event-stream"))
        self.assertIn(
            '"model": "p/m"', first[2]
        )  # modelId reaches the gateway as model
        self.assertEqual(self.request(broker, token, stream)[0], 200)
        self.assertEqual(self.request(broker, token, stream)[0], 402)  # $0.06 >= $0.05
        self.assertEqual(self.request(broker, token, {"modelId": "q/x"})[0], 403)
        grant = broker.revoke(token)
        self.assertEqual(grant.spent, Decimal("0.06"))
        self.assertEqual((grant.reserved, len(grant.refused)), (0, 2))
        self.assertEqual(self.request(broker, token)[0], 401)
        self.assertEqual(self.request(broker, "made-up")[0], 401)

    def test_cost_accounting_distinguishes_unreported_cost_from_zero(self) -> None:
        broker = sandbox.Broker("p/m", self.log)
        self.addCleanup(broker.close)
        # A 51-byte request reserves 26 input tokens at $1.25/M and 4000 output at $10/M.
        cases = [
            ({"omit_usage": True}, 200, Decimal("0.0400325")),
            ({"cost": 0}, 200, Decimal(0)),
            *(
                ({"status": status}, status, Decimal(0))
                for status in (400, 429, 502, 529)
            ),
        ]
        for context, status, spent in cases:
            with self.subTest(context=context):
                token = broker.issue(Decimal("0.05"))
                answer = self.request(
                    broker, token, {"modelId": "p/m", "context": context}
                )
                self.assertEqual(answer[0], status)
                grant = broker.revoke(token)
                self.assertEqual((grant.spent, grant.reserved), (spent, 0))

    def test_gateway_exit_before_reply_charges_the_reservation(self) -> None:
        broker = sandbox.Broker("p/m", self.log)
        self.addCleanup(broker.close)
        token = broker.issue(Decimal("0.05"))
        answer = self.request(
            broker, token, {"modelId": "p/m", "context": {"disconnect": True}}
        )
        self.assertEqual(answer[0], 502)
        grant = broker.revoke(token)
        # 26 input tokens at $1.25/M and 4000 output at $10/M.
        self.assertEqual((grant.spent, grant.reserved), (Decimal("0.0400325"), 0))

    def test_throttled_answers_are_counted(self) -> None:
        broker = sandbox.Broker("p/m", self.log)
        self.addCleanup(broker.close)
        token = broker.issue(Decimal(1))
        self.assertEqual(
            self.request(broker, token, {"modelId": "p/m", "context": {}})[0], 200
        )
        self.assertEqual(broker.throttled, 0)
        self.request(broker, token, {"modelId": "p/m", "context": {"status": 429}})
        self.request(
            broker, token, {"modelId": "p/m", "context": {"error_status": 529}}
        )
        self.request(
            broker, token, {"modelId": "p/m", "context": {"error_status": 400}}
        )
        self.assertEqual(broker.throttled, 2)

    def test_requests_in_flight_reserve_their_cost_before_dispatch(self) -> None:
        broker = sandbox.Broker("p/m", self.log)
        self.addCleanup(broker.close)
        token = broker.issue(Decimal("0.05"))
        grant = broker.grants[token]
        held = Path(self.log.parent / "held")
        os.mkfifo(held)
        results: list[tuple] = []
        blocked = threading.Thread(
            target=lambda: results.append(
                self.request(
                    broker, token, {"modelId": "p/m", "context": {"hold": str(held)}}
                )
            )
        )
        blocked.start()
        with broker.lock:  # the gateway holds the first request; its reservation stands
            self.assertTrue(
                broker.lock.wait_for(lambda: grant.in_flight == 1, timeout=10)
            )
        # 4000 output tokens at $10/M hold $0.04; what is left covers no 1024-token reply.
        concurrent = self.request(broker, token, {"modelId": "p/m", "context": {}})
        self.assertEqual(concurrent[0], 402, concurrent)
        self.assertIn("left after spend and requests in flight", concurrent[2])
        with held.open("w"):
            pass  # releases the first request
        blocked.join(10)
        self.assertEqual(results[0][0], 200)
        self.assertIn('"maxTokens": 4000', results[0][2])
        with broker.lock:
            self.assertEqual((grant.spent, grant.reserved), (Decimal("0.003"), 0))
        # A bearer whose cap covers fewer tokens than the model's maximum gets a reply
        # shortened to fit: $0.02 at $10/M, less its input.
        tight = broker.issue(Decimal("0.02"))
        shortened = self.request(broker, tight, {"modelId": "p/m", "context": {}})
        self.assertEqual(shortened[0], 200)
        self.assertRegex(shortened[2], r'"maxTokens": 199\d')

    def test_a_cached_conversation_spends_close_to_its_cap(self) -> None:
        broker = sandbox.Broker("p/big", self.log)
        self.addCleanup(broker.close)
        token = broker.issue(Decimal(6))
        # A 960 KB context: priced whole as cache writes, it alone would reserve $2.40.
        messages = [{"role": "user", "content": "x" * 960_000}]
        status = 200
        for _ in range(200):
            request = {
                "modelId": "p/big",
                "options": {"sessionId": "conversation"},
                "context": {"grow": True, "systemPrompt": ["s"], "messages": messages},
            }
            status = self.request(broker, token, request)[0]
            if status != HTTPStatus.OK:
                break
            messages = [*messages, {"role": "assistant", "content": "y" * 2000}]
        grant = broker.revoke(token)
        self.assertEqual(status, 402)
        self.assertGreaterEqual(grant.spent, Decimal("5.5"))
        self.assertLessEqual(grant.spent, Decimal(6))

    def test_only_a_live_extended_prefix_counts_as_cached(self) -> None:
        broker = sandbox.Broker("p/m", self.log)
        self.addCleanup(broker.close)
        grant = sandbox.Grant(Decimal(1))
        context = {"systemPrompt": ["s"], "messages": [{"content": "a"}]}
        turn = sandbox.Turn(
            100, 1, sandbox.context_digest(context, 1), 50, 0, sandbox.time.monotonic()
        )
        grant.turns["k", "p/m"] = turn
        longer = {**context, "messages": [{"content": "a"}, {"content": "b"}]}
        self.assertIs(broker.cached_turn(grant, ("k", "p/m"), b"x" * 120, longer), turn)
        edited = {**longer, "systemPrompt": ["changed"]}
        self.assertIsNone(broker.cached_turn(grant, ("k", "p/m"), b"x" * 120, edited))
        self.assertIsNone(
            broker.cached_turn(grant, ("other", "p/m"), b"x" * 120, longer)
        )
        with patch.object(sandbox, "CACHE_SECONDS", -1):  # the cache has expired
            self.assertIsNone(
                broker.cached_turn(grant, ("k", "p/m"), b"x" * 120, longer)
            )

    def test_a_model_the_gateway_cannot_serve_refuses_to_start(self) -> None:
        with self.assertRaisesRegex(sandbox.Unavailable, "cannot serve p/other"):
            sandbox.Broker("p/other:high", self.log)

    def test_the_models_yml_routes_only_the_trial_provider(self) -> None:
        routed = json.loads(sandbox.broker_models_yml("p", 4000, "bearer"))
        self.assertEqual(
            routed,
            {
                "providers": {
                    "p": {
                        "baseUrl": "http://127.0.0.1:4000",
                        "apiKey": "bearer",
                        "transport": "pi-native",
                    }
                }
            },
        )


class Masks(unittest.TestCase):
    def test_what_the_jail_mounts_empty_is_hidden(self) -> None:
        for private in sandbox.PRIVATE_DIRS:
            self.assertTrue(sandbox.hidden(Path(private) / "repo"), private)
        self.assertTrue(sandbox.hidden(sandbox.HOME / "src/repo"))
        self.assertFalse(sandbox.hidden(Path("/srv/repo")))


class FrozenGuidance(unittest.TestCase):
    def test_the_profile_reads_frozen_guidance_and_no_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            agent = Path(d) / "agent-home"
            for name in (
                "config.yml",
                "agent.db",
                "auth.json",
                ".env",
                "mcp.json",
                "secret-placeholder.key",
            ):
                (agent / name).parent.mkdir(parents=True, exist_ok=True)
                (agent / name).write_text(name)
            skill = agent / "skills/pdf/SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text("frozen")
            work = Path(d) / "copy/project"
            work.mkdir(parents=True)
            home = Path(d) / "home"
            with (
                patch.object(common, "AGENT_DIR", agent),
                patch.object(Path, "home", return_value=home),
            ):
                guidance = freeze_guidance(Path(d) / "guidance", [])
            skill.write_text("edited after the freeze")
            profile = sandbox_profile(work, "routed", guidance)
            self.assertEqual(
                sorted(p.name for p in profile.iterdir()),
                ["config.yml", "models.yml", "skills"],
            )
            self.assertEqual((profile / "models.yml").read_text(), "routed")
            self.assertEqual((profile / "skills/pdf/SKILL.md").read_text(), "frozen")
            self.assertEqual(Guidance.load(guidance.root), guidance)


if __name__ == "__main__":
    unittest.main()
