#!/usr/bin/env python3
"""Compare opt-in human observations with a saved bench report, offline."""

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

_FLAGS = ("selected", "accepted", "abandoned", "reverted")
_METRICS = (*_FLAGS, "corrections", "review_seconds", "repair_seconds")
_FIELDS = {"id", *_METRICS}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _valid(field, value):
    if field in _FLAGS:
        return type(value) is bool
    if field == "corrections":
        return type(value) is int and value >= 0
    return _number(value) and value >= 0


def _observe(row, seen, label):
    if not isinstance(row, dict) or not _FIELDS.issuperset(row):
        msg = f"{label}: expected an observation with only known fields"
        raise ValueError(msg)
    identifier = row.get("id")
    if not _text(identifier) or identifier.strip() in seen:
        msg = f"{label}: expected a unique opaque task id"
        raise ValueError(msg)
    seen.add(identifier.strip())
    if (row.get("abandoned") and (row.get("accepted") or row.get("reverted"))) or (
        row.get("reverted") and row.get("accepted") is False
    ):
        msg = f"{label}: contradictory acceptance, abandonment or revert"
        raise ValueError(msg)
    for field in _METRICS:
        value = row.get(field)
        if value is None:
            continue
        if not _valid(field, value):
            msg = f"{label}: invalid {field}"
            raise ValueError(msg)
        yield field, value


def _arm(data, arm, seen):
    if not isinstance(data, dict) or data.keys() != {
        "eligible",
        "sampled",
        "observations",
    }:
        msg = f"{arm}: supply eligible, sampled and observations"
        raise ValueError(msg)
    eligible, sampled, rows = data["eligible"], data["sampled"], data["observations"]
    if not (
        type(eligible) is int
        and type(sampled) is int
        and isinstance(rows, list)
        and len(rows) <= sampled <= eligible
    ):
        msg = f"{arm}: expected an observations list with count <= sampled <= eligible"
        raise ValueError(msg)
    totals = Counter()
    counts = Counter()
    for index, row in enumerate(rows):
        for field, value in _observe(row, seen, f"{arm}.observations[{index}]"):
            totals[field] += value
            counts[field] += 1
    return {
        "eligible": eligible,
        "sampled": sampled,
        "missing_rows": sampled - len(rows),
        "metrics": {
            field: {
                "observed": counts[field],
                "missing": sampled - counts[field],
                "mean": totals[field] / counts[field] if counts[field] else None,
            }
            for field in _METRICS
        },
    }


def _direction(delta):
    if delta is None:
        return None
    if delta == 0:
        return "flat"
    return "higher" if delta > 0 else "lower"


def _offline(report):
    if not (
        isinstance(report, dict)
        and _text(report.get("split"))
        and _text(report.get("quality"))
        and isinstance(report.get("contract", {}), dict)
        and "mean" in report
    ):
        msg = "expected a saved bench report with split, quality and mean"
        raise ValueError(msg)
    mean = report["mean"]
    # The suite permits usage weights to sum to one within 1e-12.
    if mean is not None and not (_number(mean) and abs(mean) <= 1 + 1e-12):
        msg = "report mean must be a quality delta in [-1, 1] or null"
        raise ValueError(msg)
    contract = report.get("contract", {})
    calibration = contract.get("calibration", False)
    diagnostic = contract.get("diagnostic")
    evidence = report.get("evidence")
    predictive = evidence != "invalid" and not calibration and not diagnostic
    return {
        "split": report["split"],
        "quality": report["quality"],
        "evidence": evidence,
        "calibration": calibration,
        "diagnostic": diagnostic,
        "mean": mean,
        "direction": _direction(mean) if predictive else None,
    }


def _validate(report: Path, usage: Path):
    raw = report.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    data = json.loads(usage.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("report_sha256") != digest:
        msg = "usage report_sha256 must match the saved report exactly"
        raise ValueError(msg)
    required = {"report_sha256", "sampling", "baseline", "candidate"}
    if data.keys() != required or not _text(data["sampling"]):
        msg = "supply report_sha256, a sampling description, baseline and candidate"
        raise ValueError(msg)
    offline = _offline(json.loads(raw))
    seen = set()
    baseline = _arm(data["baseline"], "baseline", seen)
    candidate = _arm(data["candidate"], "candidate", seen)
    deltas = {}
    for field in _METRICS:
        base = baseline["metrics"][field]["mean"]
        trial = candidate["metrics"][field]["mean"]
        deltas[field] = None if None in (base, trial) else trial - base
    observed = _direction(deltas["accepted"])
    direction = offline["direction"]
    agreement = None if None in (observed, direction) else observed == direction
    confirmed = offline["split"] == "confirm" and offline["evidence"] in (
        "improved",
        "regressed",
    )
    return {
        "report_sha256": digest,
        "sampling": data["sampling"],
        "offline": offline,
        "baseline": baseline,
        "candidate": candidate,
        "candidate_minus_baseline": deltas,
        "acceptance_direction": observed,
        "same_direction": agreement,
        "confirmed_same_direction": agreement if confirmed else None,
        "interpretation": (
            "Descriptive only: observed acceptance versus offline quality, not an adoption decision. "
            "Selection and missing outcomes can bias comparisons. Replay does not measure human productivity."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True, help="saved report.json")
    parser.add_argument(
        "--usage", type=Path, required=True, help="opt-in observations JSON"
    )
    args = parser.parse_args()
    try:
        print(json.dumps(_validate(args.report, args.usage), indent=2, allow_nan=False))
    except (OSError, ValueError, OverflowError) as error:
        print(f"validate_usage: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
