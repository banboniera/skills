"""Decision rules for a fixed, equally weighted panel of independent families."""

import math
from collections import defaultdict
from statistics import fmean


def _lower(mean: float, n: int) -> float:
    """One-sided 95% Chernoff bound on mean quality delta in [-1, 1]."""
    # Scale each family delta into [0,1]. Its MGF is bounded by the Bernoulli
    # MGF at the same expectation. Invert n * KL(observed || bound) = log(20).
    observed = (mean + 1) / 2
    low, high = 0.0, observed
    limit = math.log(20) / n
    for _ in range(53):
        mid = (low + high) / 2
        if mid in (low, high):
            break
        distance = observed * math.log(observed / mid)
        if observed < 1:
            distance += (1 - observed) * math.log((1 - observed) / (1 - mid))
        if distance >= limit:
            low = mid
        else:
            high = mid
    return 2 * low - 1


def _panel(pairs):
    """Each case has the same planned rep count. Never discard an incomplete pair."""
    by_family = defaultdict(list)
    gates = []
    missing = []
    for pair in pairs:
        baseline = pair["baseline"]["outcome"]
        candidate = pair["candidate"]["outcome"]
        delta = (candidate == "pass") - (baseline == "pass")
        if "incomplete" in (baseline, candidate):
            delta = None
            missing.append(f"Incomplete pair: {pair['case']} rep {pair['rep']}.")
        if pair["kind"] == "target":
            by_family[pair["family"]].append(delta)
        elif candidate == "fail":
            note = " (pre-existing)" if baseline == "fail" else ""
            gates.append(f"Gate failed: {pair['case']} rep {pair['rep']}{note}.")

    families = {
        name: None if None in values else fmean(values)
        for name, values in by_family.items()
    }
    return families, gates, missing


def evaluate(
    pairs: list[dict],
    contract: dict,
    cost_ratio: float | None,
    *,
    routing_complete: bool = True,
) -> dict:
    families, gates, missing = _panel(pairs)
    if not routing_complete:
        missing.append("Routing evidence is incomplete or invalid.")
    summary = {"families": families, "mean": None, "lower": None, "upper": None}
    if not families:
        missing.append("No target families to compare.")
    if missing:
        return {**summary, "verdict": "incomplete", "reasons": missing + gates}

    mean = fmean(families.values())
    lower = _lower(mean, len(families))
    upper = -_lower(-mean, len(families))
    summary.update(mean=mean, lower=lower, upper=upper)
    efficiency = contract.get("goal") == "efficiency"
    loss = contract["max_quality_loss"] if efficiency else contract["min_effect"]
    threshold = -loss if efficiency else contract["min_effect"]
    if upper < -loss:
        gates.append("The upper quality bound establishes a material loss.")
    if gates:
        return {**summary, "verdict": "worse", "reasons": gates}

    reasons = []
    if lower <= threshold:
        reasons.append(f"Lower quality bound must exceed {threshold:g}.")
    if cost_ratio is None or not 0 <= cost_ratio <= contract["max_cost_ratio"]:
        reasons.append("Cost ratio is unknown or exceeds the contract.")
    return {
        **summary,
        "verdict": "inconclusive" if reasons else "better",
        "reasons": reasons
        or ["Quality bound, cost ratio and candidate gates meet the contract."],
    }
