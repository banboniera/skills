"""Paired inference over independent families, never individual repetitions."""

import math
from collections import defaultdict
from statistics import NormalDist, fmean, variance

SAMPLES = ("target", "adjacent", "ordinary")
_ARMS = ("baseline", "candidate")


def _chernoff(mean, n, parts):
    # Scale each family delta into [0,1]. Its MGF is bounded by the Bernoulli
    # MGF at the same expectation. Invert n * KL(observed || bound) = log(1/alpha).
    observed = (mean + 1) / 2
    low, high = 0.0, observed
    limit = math.log(20 * parts) / n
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


def _lower(contract, mean, n, var=0, parts=1):
    """One-sided 95% bound, Bonferroni across the weighted strata."""
    if contract.get("bound", "chernoff") == "chernoff":
        return _chernoff(mean, n, parts)
    if n <= 1:
        return -1
    # Maurer & Pontil (2009), theorem 11, rescaled to [-1, 1].
    # The range correction is essential even if all outcomes are identical.
    log = math.log(40 * parts)
    radius = math.sqrt(2 * var * log / n) + 14 * log / (3 * (n - 1))
    return max(-1, mean - radius)


def _threshold(contract):
    if contract.get("goal") == "efficiency":
        return -contract["max_quality_loss"]
    return contract["min_effect"]


def required_gain(contract: dict, families: int) -> float | None:
    """Smallest possible observed mean at zero variance, not a power estimate."""
    threshold = _threshold(contract)
    if _lower(contract, 1, families) <= threshold:
        return None
    low, high = threshold, 1.0
    for _ in range(53):
        mid = (low + high) / 2
        if _lower(contract, mid, families) > threshold:
            high = mid
        else:
            low = mid
    return high


def collateral_feasible(contract, count, parts):
    floor = -contract.get("max_quality_loss", 0)
    return _lower(contract, 1, count, parts=parts) > floor


def workload_feasible(contract: dict, counts: dict[str, int]) -> bool:
    """Could unanimous wins clear the prespecified weighted bound?"""
    weights = contract["usage_weights"]
    lower = 0
    for kind, weight in weights.items():
        n = counts.get(kind, 0)
        if not n:
            return False
        lower += weight * _lower(contract, 1, n, parts=len(weights))
    return lower > _threshold(contract)


def _family_counts():
    return dict.fromkeys(("wins", "losses", "ties", "incomplete"), 0)


def _outcome(baseline, candidate):
    if "incomplete" in (baseline, candidate):
        return "incomplete"
    if baseline == candidate:
        return "ties"
    return "wins" if candidate == "pass" else "losses"


def _gain(counts):
    if counts["incomplete"]:
        return None
    return (counts["wins"] - counts["losses"]) / sum(counts.values())


def _evidence(contract, lower, upper):
    benefit = contract["min_effect"]
    loss = contract.get("max_quality_loss", 0)
    if lower is None:
        return "invalid"
    if lower > benefit:
        return "improved"
    if upper < -loss:
        return "regressed"
    if lower > -loss and upper < benefit:
        return "equivalent"
    return "inconclusive"


def _unknown():
    return {
        "mean": None,
        "lower": None,
        "upper": None,
        "pass_rate": dict.fromkeys(_ARMS),
    }


def _rates(pairs, arm):
    passes = defaultdict(int)
    totals = defaultdict(int)
    cases = {}
    for pair in pairs:
        outcome = pair[arm]["outcome"]
        if outcome == "incomplete":
            return None, None
        family, case = pair["family"], pair["case"]
        passes[family] += outcome == "pass"
        totals[family] += 1
        cases[case] = cases.get(case, True) and outcome == "pass"
    return fmean(passes[k] / n for k, n in totals.items()), fmean(cases.values())


def _slice(pairs, contract, parts):
    counts = defaultdict(_family_counts)
    for pair in pairs:
        outcome = _outcome(pair["baseline"]["outcome"], pair["candidate"]["outcome"])
        counts[pair["family"]][outcome] += 1
    families = {k: _gain(v) for k, v in counts.items()}
    result = {
        **_unknown(),
        "families": families,
        "family_counts": dict(counts),
        "variance": None,
        "all_reps": {},
    }
    for arm in _ARMS:
        result["pass_rate"][arm], result["all_reps"][arm] = _rates(pairs, arm)
    if None not in families.values():
        n = len(families)
        mean = fmean(families.values())
        var = variance(families.values(), mean) if n > 1 else None
        result.update(
            mean=mean,
            variance=var,
            lower=_lower(contract, mean, n, var, parts),
            upper=-_lower(contract, -mean, n, var, parts),
        )
    result["evidence"] = _evidence(contract, result["lower"], result["upper"])
    return result


def _workload(slices, weights):
    # Never renormalize onto surviving strata. The union bound does not require
    # cross-stratum independence, including when a family occurs in two slices.
    if weights.keys() != slices.keys() or any(
        s["mean"] is None for s in slices.values()
    ):
        return _unknown()
    return {
        **{
            key: sum(w * slices[k][key] for k, w in weights.items())
            for key in ("mean", "lower", "upper")
        },
        "pass_rate": {
            arm: sum(w * slices[k]["pass_rate"][arm] for k, w in weights.items())
            for arm in _ARMS
        },
    }


def _partition(pairs, reasons):
    groups = defaultdict(list)
    safeguards = "passed"
    for pair in pairs:
        baseline = pair["baseline"]["outcome"]
        candidate = pair["candidate"]["outcome"]
        label = f"{pair['case']} rep {pair['rep']}"
        incomplete = "incomplete" in (baseline, candidate)
        if incomplete:
            reasons.append(f"Incomplete pair: {label}.")
        if pair["kind"] in SAMPLES:
            groups[pair["kind"]].append(pair)
        elif candidate == "fail":
            note = " (pre-existing)" if baseline == "fail" else ""
            reasons.append(f"Safeguard failed: {label}{note}.")
            safeguards = "blocked"
        elif incomplete and safeguards != "blocked":
            safeguards = "incomplete"
    return groups, safeguards


def evaluate(pairs: list[dict], contract: dict) -> dict:
    """Measure task quality independently of safeguards and adoption policy."""
    reasons = []
    groups, safeguards = _partition(pairs, reasons)
    weights = contract.get("usage_weights")
    parts = len(weights) if weights else 1
    slices = {k: _slice(v, contract, parts) for k, v in groups.items()}
    target = slices.get("target", {})
    primary = _workload(slices, weights) if weights else target or _unknown()
    lower, upper = primary["lower"], primary["upper"]
    evidence = _evidence(contract, lower, upper)
    if any(s["mean"] is None for s in slices.values()):
        evidence = "invalid"
    threshold = _threshold(contract)
    if lower is None:
        quality = "incomplete"
        reasons.append("Missing or incomplete sample strata.")
    elif upper < -contract.get("max_quality_loss", 0):
        quality = "loss"
        reasons.append("The upper quality bound establishes a material loss.")
    elif lower > threshold:
        quality = "met"
    else:
        quality = "uncertain"
        reasons.append(f"Lower quality bound must exceed {threshold:g}.")
    return {
        **{key: primary[key] for key in ("mean", "lower", "upper", "pass_rate")},
        "family_counts": target.get("family_counts", {}),
        "families": target.get("families", {}),
        "slices": slices,
        "evidence": evidence,
        "quality": quality,
        "safeguards": safeguards,
        "reasons": reasons,
    }


def pilot_scale(summary, contract):
    """Whole pilot-panel multiples for a plug-in 80% power approximation."""
    weights = contract.get("usage_weights", {"target": 1})
    parts = len(weights)
    slices = summary["slices"]
    threshold = _threshold(contract)
    if (
        summary["evidence"] == "invalid"
        or summary["mean"] <= threshold
        or any(slices[k]["variance"] is None for k in weights)
    ):
        return None
    collateral = slices.keys() - {"target"}
    floor = -contract.get("max_quality_loss", 0)
    if any(
        slices[k]["variance"] is None or slices[k]["mean"] <= floor for k in collateral
    ):
        return None
    # Normal approximation to the lower tail of the future observed mean,
    # protecting all strata by a union bound. Pilot variances are plug-ins.
    z = NormalDist().inv_cdf(1 - 0.2 / len(slices))

    def clears(scale):
        lower = 0
        for k, sample in slices.items():
            n = len(sample["families"]) * scale
            var = sample["variance"]
            observed = max(-1, sample["mean"] - z * math.sqrt(var / n))
            bound = _lower(contract, observed, n, var, parts)
            if k in collateral and bound <= floor:
                return False
            lower += weights.get(k, 0) * bound
        return lower > threshold

    low, high = 0, 1
    while not clears(high):
        if high >= 2**53:  # Beyond precise integer resolution in the bound.
            return None
        low, high = high, high * 2
    while high - low > 1:
        mid = (high + low) // 2
        if clears(mid):
            high = mid
        else:
            low = mid
    return high
