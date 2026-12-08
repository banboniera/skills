from __future__ import annotations


def load_limits() -> dict[str, int]:
    return {"max_batch_size": 500, "max_line_length": 4096}
