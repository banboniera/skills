"""Family-paired statistics and verdicts for guidance trials."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from statistics import fmean
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type Outcome = Literal["pass", "fail", "incomplete"]
ALPHA = 0.05


@dataclass(frozen=True)
class Evidence:
    deltas: Mapping[str, float | None]
    gates: Mapping[str, str]
    base_gates: Mapping[str, str]
    cost_ratio: float | None
    contract: Mapping
    base_kind: str
    complete: bool


def _lower_bound(mean: float, count: int) -> float:
    """Invert the one-sided bounded Chernoff inequality for deltas in [-1, 1]."""
    observed = (mean + 1) / 2
    low, high = 0.0, observed
    limit = -math.log(ALPHA) / count
    for _ in range(53):
        if (mid := (low + high) / 2) == low or mid == high:
            break
        # The moment-generating function of a [0, 1] observation is bounded
        # by that of a Bernoulli with its mean. Independence lets us multiply
        # those bounds, and their product is at most the average bound to the nth power.
        distance = observed * math.log(observed / mid)
        if observed < 1:
            distance += (1 - observed) * math.log((1 - observed) / (1 - mid))
        if distance >= limit:
            low = mid
        else:
            high = mid
    return 2 * low - 1


def family_deltas(
    cases: Mapping[str, dict],
    outcomes: Mapping[tuple[str, str], list[Outcome]],
    arm: str,
    base: str,
) -> dict[str, float | None]:
    """Give each target case one vote within its family, and never drop missing reps."""
    families = defaultdict(list)
    for case_id, case in cases.items():
        if case["kind"] != "target":
            continue
        candidate = outcomes.get((case_id, arm), ())
        comparator = outcomes.get((case_id, base), ())
        if (
            not candidate
            or len(candidate) != len(comparator)
            or "incomplete" in candidate
            or "incomplete" in comparator
        ):
            delta = None
        else:
            delta = Fraction(
                candidate.count("pass") - comparator.count("pass"), len(candidate)
            )
        families[case["family"]].append(delta)
    # Keep cancellation exact: rounding a mathematical tie into a win or loss
    # changes the sign test's sample size as well as its win count.
    return {
        family: float(sum(values) / len(values)) if None not in values else None
        for family, values in families.items()
    }


def _summary(deltas: Sequence[float]) -> dict:
    n = len(deltas)
    wins = sum(delta > 0 for delta in deltas)
    losses = sum(delta < 0 for delta in deltas)
    mean = upper = lower = None
    if n:
        mean = fmean(deltas)
        lower = _lower_bound(mean, n)
        upper = -_lower_bound(-mean, n)
    return {
        "wins": wins,
        "losses": losses,
        "ties": n - wins - losses,
        "mean": mean,
        "lower": lower,
        "upper": upper,
    }


def _classify(
    evidence: Evidence, summary: dict, gate_failures: list[str]
) -> tuple[str, list[str]]:
    if gate_failures:
        return "worse", gate_failures
    if summary["mean"] is None:
        return "inconclusive", ["No target families to compare."]
    min_effect = evidence.contract["min_effect"]
    if summary["upper"] < -min_effect:
        return "worse", ["The upper effect bound establishes a material loss."]

    blockers = []
    if summary["lower"] <= min_effect:
        blockers.append(
            "The lower effect bound does not meet the minimum worthwhile gain."
        )
    if (
        evidence.cost_ratio is None
        or evidence.cost_ratio > evidence.contract["max_cost_ratio"]
    ):
        blockers.append(
            "The cost ratio does not meet the contract or could not be calculated."
        )
    if not blockers:
        return "better", [
            "The lower effect bound, gates, and cost ratio meet the contract."
        ]
    if (
        evidence.base_kind == "without"
        and summary["upper"] < min_effect
        and all(state == "pass" for state in evidence.base_gates.values())
    ):
        return "not needed", [
            "The comparator passes every gate and the upper effect bound excludes a worthwhile benefit from the guidance."
        ]
    return "inconclusive", blockers


def verdict(evidence: Evidence) -> dict:
    """Apply the predeclared contract without drawing inference from partial data."""
    missing = [
        case
        for case, state in evidence.gates.items()
        if state == "incomplete" or case not in evidence.base_gates
    ]
    missing.extend(
        case for case, state in evidence.base_gates.items() if state == "incomplete"
    )
    gate_failures = [
        f"Gate {case}: failed"
        + (" (pre-existing)" if evidence.base_gates.get(case) == "fail" else "")
        for case, state in evidence.gates.items()
        if state == "fail"
    ]
    if not evidence.complete or None in evidence.deltas.values() or missing:
        reasons = ["Planned runs are missing, incomplete, or used mixed models."]
        reasons.extend(f"Gate {case}: incomplete" for case in dict.fromkeys(missing))
        return {
            "verdict": "incomplete",
            "reasons": reasons + gate_failures,
            **_summary(()),
        }

    summary = _summary(
        [delta for delta in evidence.deltas.values() if delta is not None]
    )
    decision, reasons = _classify(evidence, summary, gate_failures)
    return {"verdict": decision, "reasons": reasons, **summary}
