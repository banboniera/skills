"""Pair the planned baseline and candidate runs, including gaps in the evidence."""

import json
from collections import Counter
from decimal import Decimal
from itertools import product
from pathlib import Path

import stats

ARMS = ("baseline", "candidate")
RESOURCES = ("cost", "seconds", "tokens", "tool_calls", "tool_errors")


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
    }


def _totals(pairs: list[dict], arm: str) -> dict:
    if not pairs:
        return dict.fromkeys(RESOURCES)
    totals = {key: _sum(pair[arm][key] for pair in pairs) for key in RESOURCES[1:]}
    costs = [pair[arm]["cost"] for pair in pairs]
    totals["cost"] = None if None in costs else str(sum(map(Decimal, costs)))
    return totals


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
    elif result.get("status") != "done":
        reason = result.get("status") or "status missing"
    elif set(metrics.get("models") or ()) != {index["model"]}:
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
        or (timing not in ("timely", "late", "never") if installed else timing != "n/a")
    ):
        reason = "incomplete delivery evidence"
    else:
        return None
    return reason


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
    if probe:
        return {
            **record,
            "loads": metrics["loads"],
            "outcome": "observed",
            "reason": "",
        }
    case = index["cases"][name]
    grades = {}
    if case.get("expectations"):
        record["grades"] = str(path / "grades.json")
        grades = _read(out / record["grades"])
    outcome, reason = _score(case, result.get("checks") or [], grades)
    return {**record, "outcome": outcome, "reason": reason}


def _routing(out, index, reps, arm):
    target = f"skill:{index['unit']['name']}"
    probes = []
    hits = Counter()
    totals = Counter()
    for query, rep in product(index["routing"], reps):
        name = query["id"]
        expected = target in query["expect"]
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
    return text


def _markdown(data):
    contract = data["contract"]
    goal = contract.get("goal", "quality")
    scope = "exploratory" if data["exploratory"] else "confirmation"
    threshold = (
        f"maximum quality loss {contract['max_quality_loss']}"
        if goal == "efficiency"
        else f"minimum gain {contract['min_effect']}"
    )
    lines = [
        f"Verdict: {data['verdict']} ({scope}, {goal})",
        "",
        f"{contract['behavior']} — {data['model']}, {data['reps']} reps.",
        *[f"- {reason}" for reason in data["reasons"]],
        "",
        (
            f"Mean pass-rate delta: {_show(data['mean'])}. One-sided 95% lower and upper bounds: "
            f"{_show(data['lower'])}, {_show(data['upper'])} ({threshold})."
        ),
        "Bounds assume independent, equally weighted target families. Only this panel is measured.",
        "",
        "| Target family | Candidate - baseline |",
        "| --- | --- |",
        *[_row(name, delta) for name, delta in data["families"].items()],
        "",
        "## Task totals (including gates, excluding probes)",
        "",
        "| Arm | USD | Seconds | Tokens | Tool calls | Tool errors |",
        "| --- | --- | --- | --- | --- | --- |",
        *[
            _row(arm, *(data["resources"][arm][key] for key in RESOURCES))
            for arm in ARMS
        ],
        "",
        f"Cost ratio (candidate / baseline): {_show(data['cost_ratio'])}; limit {contract['max_cost_ratio']}.",
        "",
        "## Paired tasks",
        "",
        "| Case | Kind | Rep | Baseline | USD | Candidate | USD |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for pair in data["pairs"]:
        base, candidate = pair["baseline"], pair["candidate"]
        lines.append(
            _row(
                pair["case"],
                pair["kind"],
                pair["rep"],
                _link(base),
                base["cost"],
                _link(candidate),
                candidate["cost"],
            )
        )
    if data["routing"]:
        lines.extend(["", "## Routing", ""])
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
    reps = range(1, index["reps"] + 1)
    pairs = [
        {
            "case": name,
            "kind": case["kind"],
            "family": case["family"],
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
    base, candidate = (resources[arm]["cost"] for arm in ARMS)
    ratio = (
        float(Decimal(candidate) / Decimal(base))
        if candidate is not None and base is not None and Decimal(base)
        else None
    )
    summary = stats.evaluate(
        pairs,
        index["contract"],
        ratio,
        routing_complete=all(route["status"] == "ok" for route in routing.values()),
    )
    data = {
        **{
            key: index[key]
            for key in ("model", "split", "reps", "contract", "unit", "installed")
        },
        **summary,
        "exploratory": index["split"] != "confirm",
        "pairs": pairs,
        "resources": resources,
        "cost_ratio": ratio,
        "routing": routing,
    }
    (out / "report.json").write_text(
        json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "report.md").write_text(_markdown(data), encoding="utf-8")
    return data
