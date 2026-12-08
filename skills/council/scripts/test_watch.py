"""Tests for watch.sh against a fake proc directory: python3 -m unittest test_watch (from this directory)."""

import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "watch.sh"


def status(state: str, reqs: int) -> str:
    return f"A [task] — {state} — A — 1m · {reqs} req\n"


class Watch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.proc = Path(temp.name)

    def watch(self, **env) -> subprocess.CompletedProcess:
        # PATH picks the bash the user runs (watch.sh needs bash 4+), not os.defpath's.
        env = {
            "PATH": os.environ["PATH"],
            "COUNCIL_PROC": str(self.proc),
            "POLL": "1",
            **env,
        }
        return subprocess.run(
            ["bash", "-c", f'source "{SCRIPT}" A'],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def later(self, delay: float, text: str) -> None:
        timer = threading.Timer(delay, (self.proc / "A").write_text, [text])
        timer.start()
        self.addCleanup(timer.cancel)  # runs before the directory goes

    def test_a_failed_status_read_keeps_the_member_watched(self):
        # No status at the first poll (t=1), running from t=1.5, ended at t=3.5.
        self.later(1.5, status("running", 1))
        self.later(3.5, status("completed", 2))
        started = time.monotonic()
        done = self.watch(STALL="100")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("A finished", done.stdout)
        self.assertGreaterEqual(time.monotonic() - started, 3.5)

    def test_a_member_still_running_after_its_kills_ends_the_watch(self):
        # A is a file, so writing A/kill fails, like a kill omp ignores.
        (self.proc / "A").write_text(status("running", 1))
        done = self.watch(STALL="1", KILL_TRIES="2")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("A still running after 2 kills; still running: A", done.stdout)
        self.assertNotIn("A stopped", done.stdout)

    def test_a_killed_member_leaves_only_when_its_status_ends(self):
        (self.proc / "A").write_text(status("running", 1))
        self.later(3.5, status("cancelled", 1))
        done = self.watch(STALL="1", KILL_TRIES="5")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("A killed: no new model request in 1s", done.stdout)
        self.assertTrue(done.stdout.rstrip().endswith("A stopped"), done.stdout)


if __name__ == "__main__":
    unittest.main()
