from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from src.parser import parse_log_lines


def summarize_logs(lines: Iterable[str]) -> dict[str, int]:
    counts = Counter(record["level"] for record in parse_log_lines(lines))
    return dict(counts)
