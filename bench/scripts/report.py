"""Pair the planned baseline and candidate runs, including gaps in the evidence."""

import json
from collections import Counter
from decimal import Decimal
from itertools import product
from pathlib import Path

import stats
import suite

INDEX_VERSION = 1
ARMS = ("baseline", "candidate")
RESOURCES = ("cost", "seconds", "tokens", "tool_calls", "tool_errors", "asks")


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError, json.JSONDecodeError:
        return {}


def _sum(values):
    total = 0
    for value in values:
        if value is None:
            return None
        total += value
    return total


def _resources(result: dict, metrics: dict) -> dict:
    # The gateway settles actual spend. Journal price estimates are not a substitute.
    tokens = metrics.get("tokens") or {}
    calls = metrics.get("tool_calls")
    return {
        "cost": result.get("cost"),
        "seconds": result.get("seconds"),
        "tokens": _sum(
            tokens.get(k) for k in ("input", "output", "cacheRead", "cacheWrite")
        ),
        "tool_calls": _sum(calls.values()) if calls is not None else None,
        "tool_errors": metrics.get("tool_errors"),
        "asks": calls.get("ask", 0) if calls is not None else None,
    }


def _totals(pairs: list[dict], arm: str) -> dict:
    if not pairs:
        return dict.fromkeys(RESOURCES)
    totals = {key: _sum(pair[arm][key] for pair in pairs) for key in RESOURCES[1:]}
    costs = [pair[arm]["cost"] for pair in pairs]
    totals["cost"] = None if None in costs else str(sum(map(Decimal, costs)))
    return totals


def _workload_cost(pairs, arm, key, weights):
    totals = {kind: Counter() for kind in weights}
    counts = Counter()
    for pair in pairs:
        kind, family = pair["kind"], pair["family"]
        if kind not in stats.SAMPLES:
            continue
        value = pair[arm][key]
        if value is None or kind not in weights:
            return None
        totals[kind][family] += Decimal(str(value))
        counts[kind, family] += 1
    cost = Decimal(0)
    for kind, families in totals.items():
        if not families:
            return None
        means = sum(total / counts[kind, f] for f, total in families.items())
        cost += Decimal(str(weights[kind])) * means / len(families)
    return cost


def _score(case, checks, grades):
    planned = Counter(item["name"] for item in case.get("checks", ()))
    if Counter(item["name"] for item in checks) != planned:
        return "incomplete", "missing or mismatched checks"
    expected = case.get("expectations", [])
    graded = grades.get("expectations", [])
    if expected and grades.get("calibration") != "ok":
        return "incomplete", "missing or uncalibrated grades"
    if Counter(item["text"] for item in graded) != Counter(expected):
        return "incomplete", "missing or mismatched expectations"
    results = [*checks, *graded]
    if not results or any(not isinstance(item.get("passed"), bool) for item in results):
        return "incomplete", "unresolved checks or grades"
    failures = [
        item.get("name") or item["text"] for item in results if not item["passed"]
    ]
    return ("fail", "; ".join(failures)) if failures else ("pass", "")


def _valid_models(index, arm, metrics):
    model = index["model"]
    observed = set(metrics.get("models") or ())
    if "roles" not in index:
        return observed == {model}
    roles = index["roles"][arm]
    workers = metrics.get("worker_models")
    evidence = metrics.get("workers") or {}
    if (
        metrics.get("main_models") != [model]
        or not isinstance(workers, list)
        or evidence.get("unobserved", True)
        or len(workers) != evidence.get("observed")
    ):
        return False
    expected = {model}
    for worker in workers:
        role = worker.get("role")
        if not isinstance(role, str) or not role:
            return False
        approved = roles.get(role, model)
        if worker.get("models") != [approved]:
            return False
        expected.add(approved)
    return observed == expected


def _invalid(index, key, result, metrics):
    name, arm, rep = key
    unit = index["unit"]
    skill = unit["kind"] == "skill"
    installed = index["installed"][arm]
    workers = metrics.get("workers") or {}
    timing = (metrics.get("delivery") or {}).get("timing")
    loads = metrics.get("loads")
    if not result:
        reason = "missing or unreadable result"
    elif (result.get("case"), result.get("arm"), result.get("rep")) != (name, arm, rep):
        reason = "wrong case, arm or repetition"
    elif result.get("status") not in ("done", "exhausted"):
        reason = result.get("status") or "status missing"
    elif not _valid_models(index, arm, metrics):
        reason = "missing or mixed model evidence"
    elif metrics.get("target_touched") or (
        skill
        and not installed
        and (workers.get("deliveries") or f"skill:{unit['name']}" in (loads or ()))
    ):
        reason = "exposure to absent target"
    elif skill and (
        not isinstance(loads, list)
        or workers.get("unobserved", True)
        or metrics.get("target_touched") is not False
        or (
            timing not in ("timely", "late", "never", "partial")
            if installed
            else timing != "n/a"
        )
    ):
        reason = "incomplete delivery evidence"
    else:
        return None
    return reason


def _probe_record(record, metrics):
    if metrics["delivery"].get("via") == "invoked":
        return {
            **record,
            "outcome": "incomplete",
            "reason": "explicit invocation is not automatic selection",
        }
    return {
        **record,
        "loads": metrics["loads"],
        "outcome": "observed",
        "reason": "",
    }


def _record(out, index, key, *, probe=False):
    name, arm, rep = key
    folder = "probes" if probe else "runs"
    path = Path(folder) / name / f"{arm}-{rep}"
    evidence = path / "result.json"
    result = _read(out / evidence)
    metrics = result.get("metrics") or {}
    record = {"evidence": str(evidence), **_resources(result, metrics)}
    if index["unit"]["kind"] == "skill":
        record["timing"] = (metrics.get("delivery") or {}).get("timing")
        record["workers"] = (metrics.get("workers") or {}).get("deliveries")
    if reason := _invalid(index, key, result, metrics):
        return {**record, "outcome": "incomplete", "reason": reason}
    if "interaction" in result:
        record["interaction"] = result["interaction"]
    if result["status"] == "exhausted":
        return {
            **record,
            "outcome": "incomplete" if probe else "fail",
            "reason": "session cap exhausted",
        }
    if probe:
        return _probe_record(record, metrics)
    case = index["cases"][name]
    if case.get("capability"):
        record["tools"] = metrics.get("tool_calls")
    grades = {}
    if case.get("expectations"):
        record["grades"] = str(path / "grades.json")
        grades = _read(out / record["grades"])
    outcome, reason = _score(case, result.get("checks") or [], grades)
    minimum = case.get("required_workers", {}).get(arm, 0)
    if minimum and outcome == "pass":
        seen = {worker["role"] for worker in metrics["worker_models"]}
        if len(seen.intersection(index["roles"][arm])) < minimum:
            outcome, reason = "fail", f"needed {minimum} distinct approved worker roles"
    return {**record, "outcome": outcome, "reason": reason}


def _routing(out, index, reps, arm):
    target = f"skill:{index['unit']['name']}"
    probes = []
    hits = Counter()
    totals = Counter()
    for query, rep in product(index["routing"], reps):
        name = query["id"]
        expected = query["should_load"]
        probe = _record(out, index, (name, arm, rep), probe=True)
        probe.update(query=name, rep=rep, expected=expected)
        probes.append(probe)
        if probe["outcome"] == "incomplete":
            continue
        # A worker-only load cannot establish main recall, but is still exposure on a near miss.
        loaded = target in probe["loads"] or (not expected and bool(probe["workers"]))
        probe["outcome"] = "load" if loaded else "no load"
        metric = "recall" if expected else "false_loads"
        totals[metric] += 1
        hits[metric] += loaded
    return {
        "status": "ok" if totals.total() == len(probes) else "incomplete",
        "probes": probes,
        **{
            key: {
                "hits": hits[key],
                "total": totals[key],
                "rate": hits[key] / totals[key] if totals[key] else None,
            }
            for key in ("recall", "false_loads")
        },
    }


def _selection(routing, contract, reasons):
    if not routing:
        return contract.get("routing", "not tested")
    incomplete = any(route["status"] != "ok" for route in routing.values())
    if incomplete:
        reasons.append("Routing evidence is incomplete or invalid.")
    candidate = routing["candidate"]
    limits = contract["routing"]
    recall = candidate["recall"]
    # A gap in one class cannot erase a measured violation in the other.
    positives = sum(probe["expected"] for probe in candidate["probes"])
    negatives = len(candidate["probes"]) - positives
    missed = (positives - recall["hits"]) / positives
    false = candidate["false_loads"]["rate"]
    blocked = False
    if recall["total"] == positives and missed > limits["max_miss_rate"]:
        reasons.append(f"Miss rate {missed:g} exceeds {limits['max_miss_rate']:g}.")
        blocked = True
    if (
        candidate["false_loads"]["total"] == negatives
        and false > limits["max_false_load_rate"]
    ):
        reasons.append(
            f"False load rate {false:g} exceeds {limits['max_false_load_rate']:g}."
        )
        blocked = True
    if blocked:
        return "blocked"
    return "incomplete" if incomplete else "passed"


def _recommend(data):
    reasons = data["reasons"]
    if data["contract"].get("calibration"):
        return "calibration only"
    if mode := data["contract"].get("diagnostic"):
        reasons.append(f"Diagnostic comparison ({mode}); not evidence for adoption.")
        return "diagnostic only"
    for kind, sample in data["slices"].items():
        if sample["evidence"] == "regressed":
            reasons.append(f"Material regression on {kind} tasks.")
            return "revise"
    return _adoption(data)


def _adoption(data):
    reasons = data["reasons"]
    quality = data["quality"]
    checks = (data["safeguards"], data["selection"])
    if "blocked" in checks or quality == "loss":
        return "revise"
    if (
        "incomplete" in checks
        or data["evidence"] == "invalid"
        or data["cost"] == "unknown"
    ):
        return "keep baseline"
    if data["cost"] == "exceeded":
        return "revise"
    if (
        data["unit"]["kind"] == "skill"
        and data["installed"]["candidate"]
        and not any(
            p["candidate"]["timing"] == "timely"
            for p in data["pairs"]
            if p["kind"] == "target"
        )
    ):
        reasons.append("No target task shows timely candidate skill delivery.")
        return "keep baseline"
    if data["split"] == "confirm":
        floor = -data["contract"].get("max_quality_loss", 0)
        for kind, sample in data["slices"].items():
            if kind != "target" and sample["lower"] <= floor:
                reasons.append(f"{kind} lower bound must exceed {floor:g}.")
                quality = "uncertain"
        return "adopt" if quality == "met" else "keep baseline"

    return _pilot(data)


def _pilot(data):
    contract = data["contract"]
    reasons = data["reasons"]
    reasons.append("Exploratory evidence cannot confirm a gain.")
    if not contract.get("pilot") or (
        contract.get("goal") != "efficiency" and data["mean"] <= contract["min_effect"]
    ):
        return "keep baseline"
    if any(
        p["baseline"]["outcome"] == "pass" and p["candidate"]["outcome"] == "fail"
        for p in data["pairs"]
    ):
        reasons.append("A paired regression rules out a pilot.")
        return "keep baseline"
    reasons.append(f"Opt in only. Rollback: {contract['pilot']}")
    return "provisional"


def _show(value):
    if value is None:
        return "unknown"
    return f"{value:.5g}" if isinstance(value, float) else str(value)


def _row(*values):
    return (
        "| "
        + " | ".join(
            _show(value).replace("|", r"\|").replace("\n", " ") for value in values
        )
        + " |"
    )


def _link(record):
    text = f"[{record['outcome']}]({record['evidence']})"
    if "grades" in record:
        text += f" [grades]({record['grades']})"
    if record["reason"]:
        text += f": {record['reason']}"
    if "timing" in record:
        text += f"; {_show(record['timing'])}"
    if record.get("workers"):
        text += "; worker exposure (timing unknown)"
    if interaction := record.get("interaction"):
        text += "; " + ", ".join(
            f"{k}: {v}" for k, v in interaction.items() if k != "turns"
        )
    if "tools" in record:
        calls = record["tools"]
        text += "; " + (
            "calls unknown"
            if calls is None
            else ", ".join(f"{k}: {v}" for k, v in sorted(calls.items())) or "no calls"
        )
    return text


def _sizing(index, summary):
    contract = index["contract"]
    budget = contract.get("confirmation_budget_usd")
    if (
        index["split"] != "dev"
        or not budget
        or contract.get("diagnostic")
        or contract.get("calibration")
    ):
        return None
    scale = stats.pilot_scale(summary, contract)
    if not scale:
        return {
            "reason": "Need complete evidence, two families per stratum and means clearing primary and collateral limits."
        }
    sessions = 2 * index["reps"] * (len(index["cases"]) + len(index["routing"])) * scale
    ceiling = sessions * Decimal(index["cap"])
    return {
        "method": "80% power approximation at pilot means and sample variances (normal plug-in, not guaranteed). Scale the whole panel with fresh families; use the same repetitions and session cap. Excludes grading.",
        "families": {
            k: len(s["families"]) * scale for k, s in summary["slices"].items()
        },
        "sessions": sessions,
        "ceiling_usd": str(ceiling),
        "budget_usd": budget,
        "fits_budget": ceiling <= Decimal(str(budget)),
    }


def _panel(data):
    weights = data["contract"].get("usage_weights")
    scope = (
        "Prespecified workload (Bonferroni across strata)"
        if weights
        else "Target only; no workload weights"
    )
    rates = data["pass_rate"]
    lines = [
        f"{scope}. Pass rates: baseline {_show(rates['baseline'])}, candidate {_show(rates['candidate'])}.",
        "Independent families have equal weight within each stratum. All-reps is the share of cases passing every repetition.",
        "",
        "| Stratum | Weight | Families | Baseline | Candidate | All-reps B | All-reps C | Delta | Lower | Upper | Evidence |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for kind, sample in data["slices"].items():
        lines.append(
            _row(
                kind,
                weights.get(kind) if weights else "—",
                len(sample["families"]),
                *(sample["pass_rate"][arm] for arm in ARMS),
                *(sample["all_reps"][arm] for arm in ARMS),
                sample["mean"],
                sample["lower"],
                sample["upper"],
                sample["evidence"],
            )
        )
    lines.extend(
        [
            "",
            "| Stratum | Family | Candidate - baseline | Wins | Losses | Ties | Incomplete |",
            "| --- | --- | --- | --- | --- | --- | --- |",
            *(
                _row(kind, name, delta, *sample["family_counts"][name].values())
                for kind, sample in data["slices"].items()
                for name, delta in sample["families"].items()
            ),
        ]
    )
    if plan := data["sizing"]:
        lines.extend(["", "## Confirmation sizing from development pilot", ""])
        if "reason" in plan:
            lines.append(plan["reason"])
        else:
            lines.extend(
                [
                    plan["method"],
                    f"Families: {plan['families']}; {plan['sessions']} sessions. USD {plan['ceiling_usd']} ceiling vs {plan['budget_usd']} available. Fits: {plan['fits_budget']}.",
                ]
            )
    return lines


def _markdown(data):
    contract = data["contract"]
    goal = contract.get("goal", "quality")
    scope = "confirmation" if data["split"] == "confirm" else "exploratory"
    if data["legacy_freeze"]:
        scope += ", legacy freeze"
    threshold = (
        f"maximum quality loss {contract['max_quality_loss']}"
        if goal == "efficiency"
        else f"minimum gain {contract['min_effect']}, maximum loss {contract.get('max_quality_loss', 0)}"
    )
    lines = [
        f"Recommendation: {data['recommendation']} ({scope}, {goal})",
        "",
        (
            f"Quality evidence: {data['evidence']} · Quality criterion: {data['quality']} · Safeguards: {data['safeguards']} · "
            f"Selection: {data['selection']} · Cost limit: {data['cost']}"
        ),
        "",
        f"{contract['behavior']} — {data['model']}, {data['reps']} reps.",
        *(f"- {reason}" for reason in data["reasons"]),
        "",
        (
            f"Mean pass-rate delta: {_show(data['mean'])}. One-sided 95% lower and upper bounds ({contract.get('bound', 'chernoff')}): "
            f"{_show(data['lower'])}, {_show(data['upper'])} ({threshold})."
        ),
        *_panel(data),
        "",
        "## Task totals (including gates, excluding probes)",
        "",
        "Observed totals are not workload-weighted. Seconds are cumulative. Ask calls and clarifications are not corrections.",
        "",
        "| Arm | USD | Seconds | Tokens | Tool calls | Tool errors | Ask calls |",
        "| --- | --- | --- | --- | --- | --- | --- |",
        *(
            _row(arm, *(data["resources"][arm][key] for key in RESOURCES))
            for arm in ARMS
        ),
        "",
        f"Candidate / baseline ({contract.get('cost_metric', 'usd')}, {'weighted workload' if contract.get('usage_weights') else 'task totals'}): {_show(data['cost_ratio'])}; limit {contract['max_cost_ratio']}.",
        "",
        "## Paired tasks",
        "",
        "| Case | Kind | Capability | Rep | Baseline | USD | Candidate | USD |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for pair in data["pairs"]:
        base, candidate = pair["baseline"], pair["candidate"]
        lines.append(
            _row(
                pair["case"],
                pair["kind"],
                pair["capability"] or "—",
                pair["rep"],
                _link(base),
                base["cost"],
                _link(candidate),
                candidate["cost"],
            )
        )
    if data["interventions"]:
        lines.extend(["", "## Original interventions (not trial results)", ""])
        for name, note in data["interventions"].items():
            lines.append(f"- {name}: {note}")
    if data["routing"]:
        limits = contract["routing"]
        lines.extend(
            [
                "",
                "## Routing",
                "",
                (
                    f"Maximum miss rate: {limits['max_miss_rate']:g}; "
                    f"maximum false load rate: {limits['max_false_load_rate']:g}."
                ),
                "",
            ]
        )
        for arm, route in data["routing"].items():
            recall, false = route["recall"], route["false_loads"]
            lines.append(
                f"- {arm} ({route['status']}): recall {recall['hits']}/{recall['total']}; "
                f"false loads {false['hits']}/{false['total']}."
            )
        lines.extend(
            [
                "",
                "| Query | Expected | Rep | Baseline | Candidate |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for base, candidate in zip(
            *(data["routing"][arm]["probes"] for arm in ARMS), strict=True
        ):
            lines.append(
                _row(
                    base["query"],
                    base["expected"],
                    base["rep"],
                    _link(base),
                    _link(candidate),
                )
            )
    return "\n".join(lines) + "\n"


def build(out: Path) -> dict:
    """Score only planned pairs in this run and link every observation to its source."""
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    if index.get("index_version") != INDEX_VERSION:
        msg = "Incompatible batch index; keep the original report."
        raise ValueError(msg)
    unit = index["unit"]
    errors = suite.routing_problems(
        unit["name"] if unit["kind"] == "skill" else None,
        index["contract"],
        index["cases"].values(),
        index["routing"],
    )
    if errors:
        raise ValueError("\n".join(errors))
    reps = range(1, index["reps"] + 1)
    pairs = [
        {
            "case": name,
            "kind": case["kind"],
            "family": case["family"],
            "capability": case.get("capability"),
            "rep": rep,
            **{arm: _record(out, index, (name, arm, rep)) for arm in ARMS},
        }
        for (name, case), rep in product(index["cases"].items(), reps)
    ]
    routing = (
        {arm: _routing(out, index, reps, arm) for arm in ARMS}
        if index["routing"]
        else {}
    )
    resources = {arm: _totals(pairs, arm) for arm in ARMS}
    contract = index["contract"]
    metric = contract.get("cost_metric", "usd")
    key = "cost" if metric == "usd" else metric
    if weights := contract.get("usage_weights"):
        base, candidate = (_workload_cost(pairs, arm, key, weights) for arm in ARMS)
    else:
        base, candidate = (resources[arm][key] for arm in ARMS)
    ratio = (
        float(Decimal(str(candidate)) / Decimal(str(base)))
        if candidate is not None and base is not None and Decimal(str(base))
        else None
    )
    summary = stats.evaluate(pairs, contract)
    reasons = summary["reasons"]
    if all(p["baseline"]["outcome"] == "pass" for p in pairs if p["kind"] == "target"):
        reasons.append("Baseline at ceiling: these targets cannot show a quality gain.")
    selection = _selection(routing, contract, reasons)
    if ratio is None:
        cost = "unknown"
        reasons.append("Cannot establish a cost ratio.")
    elif ratio > contract["max_cost_ratio"]:
        cost = "exceeded"
        reasons.append("Measured cost ratio exceeds the limit.")
    else:
        cost = "met"
    data = {
        **{
            key: index[key]
            for key in ("model", "split", "reps", "contract", "unit", "installed")
        },
        **summary,
        "legacy_freeze": index.get("legacy_freeze", index["split"] == "confirm"),
        "sizing": _sizing(index, summary),
        "selection": selection,
        "cost": cost,
        "pairs": pairs,
        "interventions": {
            name: note
            for name, case in index["cases"].items()
            if (note := case.get("incident", {}).get("intervention"))
        },
        "resources": resources,
        "cost_ratio": ratio,
        "routing": routing,
    }
    data["recommendation"] = _recommend(data)
    (out / "report.json").write_text(
        json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "report.md").write_text(_markdown(data), encoding="utf-8")
    return data
