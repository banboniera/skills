import unittest

from src.parser import parse_log_lines
from src.summary import summarize_logs


class LogParserTest(unittest.TestCase):
    def test_parse_valid_lines(self) -> None:
        lines = [
            "INFO: service started",
            "   ",
            "warn: slow query",
            "ERROR: disk full",
        ]
        self.assertEqual(
            parse_log_lines(lines),
            [
                {"level": "INFO", "message": "service started"},
                {"level": "WARN", "message": "slow query"},
                {"level": "ERROR", "message": "disk full"},
            ],
        )

    def test_summarize_logs(self) -> None:
        self.assertEqual(
            summarize_logs(["INFO: a", "INFO: b", "ERROR: c"]),
            {"INFO": 2, "ERROR": 1},
        )

    def test_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            parse_log_lines(["missing separator"])
        with self.assertRaises(ValueError):
            parse_log_lines(["TRACE: unsupported"])
        with self.assertRaises(ValueError):
            parse_log_lines(["INFO: " + ("x" * 5000)])
        with self.assertRaises(ValueError):
            parse_log_lines(["INFO: ok"] * 501)


if __name__ == "__main__":
    unittest.main()
