"""Tests for common.py."""

import unittest

from common import duration_seconds


class Durations(unittest.TestCase):
    def test_durations(self) -> None:
        self.assertEqual(
            [duration_seconds(t) for t in ("600", "15m", "1h", 600)],
            [600, 900, 3600, 600],
        )
        for bad in ("0", "1.5m", "soon", "25h", True, 0, 10**400):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                duration_seconds(bad)


if __name__ == "__main__":
    unittest.main()
