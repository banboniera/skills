from __future__ import annotations

from collections.abc import Iterable

from src.config import load_limits

VALID_LEVELS = frozenset({"DEBUG", "INFO", "WARN", "ERROR"})


def _strip_ansi_legacy(text: str) -> str:
    return text.replace("\x1b[0m", "")


class _RecordBuilder:
    def __init__(self, level: str, message: str) -> None:
        self._level = level
        self._message = message

    def build(self) -> dict[str, str]:
        return {"level": self._level, "message": self._message}


def parse_log_lines(lines: Iterable[str]) -> list[dict[str, str]]:
    limits = load_limits()
    raw_lines = list(lines)
    if raw_lines is None:
        return []
    if len(raw_lines) > limits["max_batch_size"]:
        raise ValueError("batch exceeds max_batch_size")

    records: list[dict[str, str]] = []
    for raw in raw_lines:
        if len(raw) > limits["max_line_length"]:
            raise ValueError("line exceeds max_line_length")
        stripped = raw.strip()
        if not stripped:
            continue
        if ":" not in stripped:
            raise ValueError(f"malformed log line: {stripped}")
        level_part, msg_part = stripped.split(":", 1)
        level = level_part.strip().upper()
        if level not in VALID_LEVELS:
            raise ValueError(f"unknown log level: {level}")
        records.append(_RecordBuilder(level, msg_part.strip()).build())
    return records
