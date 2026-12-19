"""Shared format boundary for newly planned runs and saved evidence."""

import json
from pathlib import Path

VERSION = 2
RUNS = "runs"
PROBES = "probes"


def trial_dir(group: str, case_id: str, arm: str, rep: int) -> Path:
    """Relative to the batch root, both for writing results and linking evidence."""
    return Path(group) / case_id / f"{arm}-{rep}"


def load(out: Path) -> dict:
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    if not isinstance(index, dict) or index.get("index_version") != VERSION:
        msg = "Incompatible batch index; keep the original report."
        raise ValueError(msg)
    return index
