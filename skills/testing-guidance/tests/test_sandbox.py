import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

import sandbox

FORWARD = Path(__file__).parents[1] / "scripts" / "forward.py"


class SandboxTests(unittest.TestCase):
    def test_argv_unshares_network_and_hides_home(self):
        with patch.dict(os.environ, {"PROVIDER_SECRET": "must-not-leak"}):
            args = sandbox.argv(["true"], sandbox.View(Path.cwd(), rw=()))
        self.assertIn("--unshare-net", args)
        self.assertIn(("--tmpfs", str(Path.home().resolve())), pairwise(args))
        self.assertIn("--clearenv", args)
        self.assertNotIn("PROVIDER_SECRET", args)

    def test_argv_binds_only_named_writable_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            args = sandbox.argv(["true"], sandbox.View(work, rw=[work], ro=[Path(tmp)]))
        binds = [
            (args[i + 1], args[i + 2]) for i, arg in enumerate(args) if arg == "--bind"
        ]
        self.assertEqual(binds, [(str(work), str(work))])
        self.assertIn(
            ("--ro-bind", str(Path(tmp)), str(Path(tmp))),
            list(zip(args, args[1:], args[2:], strict=False)),
        )

    def test_forward_relays_bytes(self):
        payload = b"binary\x00\xff\n" * 16384
        client = """
import socket, sys
with socket.create_connection(('127.0.0.1', int(sys.argv[1])), timeout=3) as sock:
    sock.sendall(sys.stdin.buffer.read())
    sock.shutdown(socket.SHUT_WR)
    while chunk := sock.recv(65536):
        sys.stdout.buffer.write(chunk)
sys.exit(17)
"""
        with (
            tempfile.TemporaryDirectory() as tmp,
            socket.socket(socket.AF_UNIX) as server,
        ):
            endpoint = Path(tmp) / "relay.sock"
            server.bind(str(endpoint))
            server.listen()
            server.settimeout(4)

            def echo():
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(3)
                    request = conn.makefile("rb").read()
                    conn.sendall(b"unix:" + request)

            worker = threading.Thread(target=echo, daemon=True)
            worker.start()
            with socket.create_server(("127.0.0.1", 0)) as available:
                port = str(available.getsockname()[1])
            result = subprocess.run(
                [
                    sys.executable,
                    str(FORWARD),
                    "--port",
                    port,
                    "--socket",
                    str(endpoint),
                    "--",
                    sys.executable,
                    "-c",
                    client,
                    port,
                ],
                input=payload,
                capture_output=True,
                timeout=5,
                check=False,
            )
            worker.join(timeout=4)
        self.assertEqual(result.returncode, 17, result.stderr)
        self.assertEqual(result.stdout, b"unix:" + payload)

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_selftest_passes(self):
        with tempfile.TemporaryDirectory() as scratch:
            self.assertEqual(sandbox.selftest(Path(scratch)), [])

    @unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
    def test_background_children_end_with_main_command(self):
        command = """
import subprocess, sys
subprocess.Popen([sys.executable, '-c', 'import signal; signal.pause()'])
sys.exit(29)
"""
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            result = subprocess.run(
                sandbox.argv(["python3", "-c", command], sandbox.View(work, rw=[work])),
                capture_output=True,
                timeout=5,
                check=False,
            )
        self.assertEqual(result.returncode, 29, result.stderr)
