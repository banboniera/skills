"""Build the JSON and Markdown reports for a guidance trial directory."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import product
from pathlib import Path
from typing import TYPE_CHECKING

import stats

if TYPE_CHECKING:
    from collections.abc import Iterable

_TIMINGS = ("timely", "late", "never", "n/a")


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _reps(out: Path, index: dict) -> range:
    if "reps" in index:
        return range(1, index["reps"] + 1)
    first = last = 1
    for path in (out / "runs").glob("*/*/result.json"):
        arm, _, rep = path.parent.name.rpartition("-")
        if (
            path.parent.parent.name in index["cases"]
            and arm in index["arms"]
            and rep.isdecimal()
        ):
            first, last = min(first, int(rep)), max(last, int(rep))
    return range(first, last + 1)


def _expectations(path: Path, expected: Iterable[str]) -> list[bool | None] | str:
    grades = _read(path / "grades.json")
    if grades is None:
        return "grades missing" if expected else []
    if grades["calibration"] != "ok":
        return grades["calibration"]
    graded = grades["expectations"]
    if Counter(item["text"] for item in graded) != Counter(expected):
        return "expectations missing or mismatched"
    return [item["passed"] for item in graded]


def _outcome(result: dict, case: dict, path: Path) -> tuple[stats.Outcome, str | None]:
    if result["status"] != "done":
        return "incomplete", result["status"]
    planned = Counter(check["name"] for check in case.get("checks", ()))
    if Counter(check["name"] for check in result["checks"]) != planned:
        return "incomplete", "checks missing or mismatched"
    expected = case.get("expectations", ())
    if not planned and not expected:
        return "incomplete", "no scoring criteria"
    grades = _expectations(path, expected)
    if isinstance(grades, str):
        return "incomplete", grades
    outcomes = [check["passed"] for check in result["checks"]] + grades
    if None in outcomes:
        return "incomplete", "unresolved checks or expectations"
    return ("pass" if all(outcomes) else "fail"), None


@dataclass
class _Arm:
    ran: int = 0
    cost: Decimal = Decimal(0)
    delivery: Counter[str] = field(default_factory=Counter)


@dataclass
class _Trials:
    model: str
    outcomes: dict[tuple[str, str], list[stats.Outcome]] = field(
        default_factory=lambda: defaultdict(list)
    )
    arms: dict[str, _Arm] = field(default_factory=lambda: defaultdict(_Arm))
    models: set[str] = field(default_factory=set)
    incomplete: list[str] = field(default_factory=list)
    touched: list[str] = field(default_factory=list)


def _record_run(
    trials: _Trials, case_id: str, case: dict, arm: str, path: Path
) -> None:
    label = f"{case_id}/{path.name}"
    result = _read(path / "result.json")
    if result is None:
        outcome, reason = "incomplete", "result missing"
    else:
        outcome, reason = _outcome(result, case, path)
        arm_data = trials.arms[arm]
        arm_data.ran += 1
        arm_data.cost += Decimal(result["cost"])
        metrics = result.get("metrics") or {}
        models = set(metrics.get("models", ()))
        trials.models.update(models)
        if outcome != "incomplete" and models != {trials.model}:
            outcome, reason = "incomplete", "planned model not verified"
        if case["kind"] == "target":
            arm_data.delivery[
                metrics.get("delivery", {}).get("timing", "unobserved")
            ] += 1
        if metrics.get("target_touched"):
            trials.touched.append(label)
            outcome, reason = "incomplete", "comparator exposed to target"
    trials.outcomes[case_id, arm].append(outcome)
    if reason is not None:
        trials.incomplete.append(f"{label}: {reason}")


def _gate(outcomes: list[stats.Outcome]) -> stats.Outcome:
    if not outcomes or "incomplete" in outcomes:
        return "incomplete"
    return "fail" if "fail" in outcomes else "pass"


def _gates(cases: dict, trials: _Trials, arm: str) -> dict[str, str]:
    return {
        case_id: _gate(trials.outcomes.get((case_id, arm), []))
        for case_id, case in cases.items()
        if case["kind"] != "target"
    }


def _cost(index: dict, trials: _Trials) -> dict:
    means = {}
    arms = {}
    for arm in index["arms"]:
        values = trials.arms[arm]
        mean = values.cost / values.ran if values.ran else None
        means[arm] = mean
        arms[arm] = {
            "runs": values.ran,
            "total": str(values.cost),
            "mean": str(mean) if mean is not None else None,
        }
    candidate, base = means.get("with"), means.get(index["comparator"])
    ratio = float(candidate / base) if candidate is not None and base else None
    if ratio is not None and not math.isfinite(ratio):
        ratio = None
    return {"arms": arms, "ratio": ratio, "spent": str(index["spent"])}


def _installed(index: dict, arm: str) -> bool:
    return index.get("installed", {}).get(arm, arm != "without")


def _delivery(index: dict, trials: _Trials, reps: range) -> dict:
    count = sum(case["kind"] == "target" for case in index["cases"].values()) * len(
        reps
    )
    delivery = {}
    for arm in index["arms"]:
        observed = trials.arms[arm].delivery
        measured = observed["timely"] + observed["late"] + observed["never"]
        delivery[arm] = {
            "planned": count,
            "installed": _installed(index, arm),
            "counts": {timing: observed[timing] for timing in _TIMINGS},
            "unobserved": count - measured - observed["n/a"],
        }
    return delivery


def _models_match(result: dict, model: str) -> bool:
    return not any(
        name != model for name in (result.get("metrics") or {}).get("models", ())
    )


def _detectors(out: Path, index: dict, arm: str) -> dict[str, str]:
    kind = index["unit"]["kind"]
    if not _installed(index, arm) or kind not in {"skill", "rulebook"}:
        return {}
    expected = {"read": "read"}
    if kind == "skill":
        expected["invoke"] = "invoked"
    states = {}
    for probe, via in expected.items():
        result = _read(out / "controls" / f"{arm}-{probe}" / "result.json")
        if result is None:
            states[probe] = "missing"
        else:
            ok = (
                result["status"] == "done"
                and _models_match(result, index["model"])
                and (result.get("metrics") or {}).get("delivery", {}).get("via") == via
            )
            states[probe] = "pass" if ok else "fail"
    return states


def _rate(hits: int, total: int) -> dict:
    return {"hits": hits, "total": total, "rate": hits / total if total else None}


def _probe_results(out: Path, index: dict, arm: str, reps: range) -> dict:
    unit = index["unit"]
    kind = "rule" if unit["kind"] == "rulebook" else unit["kind"]
    target = f"{kind}:{unit['name']}"
    hits = Counter()
    totals = Counter()
    confusion = {}
    incomplete = []
    for query in index["routing"]:
        query_id = query["id"]
        positive = target in query["expect"]
        loads_by_query = Counter()
        for rep in reps:
            label = f"{query_id}/{arm}-{rep}"
            result = _read(out / "probes" / label / "result.json")
            if (
                result is None
                or result["status"] != "done"
                or not _models_match(result, index["model"])
            ):
                incomplete.append(label)
                continue
            loads = (result.get("metrics") or {}).get("loads", ())
            loads_by_query.update(loads)
            totals[positive] += 1
            hits[positive] += target in loads
        confusion[query_id] = dict(loads_by_query)
    return {
        "status": "incomplete" if incomplete else "ok",
        "recall": _rate(hits[True], totals[True]),
        "false_loads": _rate(hits[False], totals[False]),
        "confusion": confusion,
        "incomplete": incomplete,
    }


def _routing(out: Path, index: dict, reps: range) -> dict:
    routing = {}
    if not index["routing"]:
        return routing
    for arm in index["arms"]:
        detectors = _detectors(out, index, arm)
        result = (
            {
                "status": "invalid: detector",
                "recall": None,
                "false_loads": None,
                "confusion": {},
                "incomplete": [],
            }
            if any(state != "pass" for state in detectors.values())
            else _probe_results(out, index, arm, reps)
        )
        routing[arm] = {"detectors": detectors, **result}
    return routing


def _table(headers: tuple[str, ...], rows: Iterable[Iterable]) -> list[str]:
    def row(cells):
        values = [str(cell).replace("|", r"\|").replace("\n", " ") for cell in cells]
        return "| " + " | ".join(values) + " |"

    return [row(headers), row(["---"] * len(headers)), *(row(cells) for cells in rows)]


def _share(hits: int, total: int) -> str:
    return f"{100 * hits / total:.3g}% ({hits}/{total})" if total else "n/a"


def _number(value: float | None) -> str:
    return f"{value:.4g}" if value is not None else "n/a"


def _verdict_line(data: dict) -> str:
    line = f"Verdict: {data['verdict']}"
    if data["exploratory"]:
        line += " (exploratory)"
    if candidate := data["delivery"].get("with"):
        planned, timely = candidate["planned"], candidate["counts"]["timely"]
        if timely < planned:
            line += f" — with {100 * timely / planned:.3g}% timely; fix delivery before judging content"
    return line


def _gate_table(data: dict) -> list[str]:
    gates = data["gates"]
    base = data["comparator"]
    return (
        _table(
            ("Case", "with", base, "Notes"),
            (
                (
                    case,
                    state,
                    gates[base][case],
                    "pre-existing" if state == gates[base][case] == "fail" else "",
                )
                for case, state in gates["with"].items()
            ),
        )
        if gates["with"]
        else ["No gates in this run."]
    )


def _family_table(data: dict) -> list[str]:
    table = _table(
        ("Target family", "Pass rate delta"),
        (
            (family, "incomplete" if delta is None else f"{delta:+.2%}")
            for family, delta in data["families"].items()
        ),
    )
    if data["mean"] is None:
        return table
    return [
        *table,
        "",
        f"Wins/losses/ties: {data['wins']}/{data['losses']}/{data['ties']}.",
        (
            f"Mean delta: {_number(data['mean'])}. One-sided 95% lower and upper bounds: "
            f"{_number(data['lower'])}, {_number(data['upper'])} "
            f"(minimum worthwhile gain: {_number(data['contract']['min_effect'])})."
        ),
        data["scope"],
    ]


def _delivery_table(data: dict) -> list[str]:
    rows = []
    for arm, values in data["delivery"].items():
        denominator = values["planned"] if values["installed"] else 0
        shares = [
            _share(values["counts"][timing], denominator) for timing in _TIMINGS[:3]
        ]
        rows.append((arm, *shares, values["counts"]["n/a"], values["unobserved"]))
    return _table(
        ("Arm", "Timely", "Late", "Never", "Not installed", "Unobserved"), rows
    )


def _routing_tables(routing: dict) -> list[str]:
    if not routing:
        return ["No routing queries in this run."]
    metrics = _table(
        ("Arm", "Status", "Recall", "False loads", "Detector controls"),
        (
            (
                arm,
                values["status"],
                *(
                    _share(rate["hits"], rate["total"]) if rate else "n/a"
                    for rate in (values["recall"], values["false_loads"])
                ),
                ", ".join(
                    f"{probe}: {state}" for probe, state in values["detectors"].items()
                )
                or "n/a",
            )
            for arm, values in routing.items()
        ),
    )
    confusion = _table(
        ("Arm", "Query", "Loaded unit", "Probes"),
        (
            (arm, query, unit, count)
            for arm, values in routing.items()
            for query, units in values["confusion"].items()
            for unit, count in sorted(units.items())
        ),
    )
    return [*metrics, "", "### Confusion", "", *confusion]


def _cost_table(data: dict) -> list[str]:
    cost = data["cost"]
    return [
        *_table(
            ("Arm", "Runs recorded", "Total cost (USD)", "Mean cost/run (USD)"),
            (
                (arm, row["runs"], row["total"], row["mean"] or "n/a")
                for arm, row in cost["arms"].items()
            ),
        ),
        "",
        (
            f"Mean cost ratio (with / {data['comparator']}): {_number(cost['ratio'])} "
            f"(limit: {_number(data['contract']['max_cost_ratio'])}). Plan spend: USD {cost['spent']}."
        ),
    ]


def _markdown(data: dict) -> str:
    flags = [
        f"Plan {data['plan']}; {data['split']} split; model {data['model']}.",
        *data["reasons"],
        *data["flags"],
    ]
    sections = {
        "Gates": _gate_table(data),
        "Families": _family_table(data),
        "Delivery": _delivery_table(data),
        "Routing": _routing_tables(data["routing"]),
        "Cost": _cost_table(data),
        "Flags": [f"- {flag}" for flag in flags],
    }
    lines = [_verdict_line(data)]
    for title, body in sections.items():
        lines.extend(("", f"## {title}", "", *body))
    return "\n".join(lines) + "\n"


def _flags(index: dict, trials: _Trials, routing: dict) -> list[str]:
    flags = [*trials.incomplete]
    if "reps" not in index:
        flags.append("Planned rep count unavailable; inferred from recorded runs.")
    if missing_arms := {"with", index["comparator"]}.difference(index["arms"]):
        flags.append(f"Comparison arm not run: {', '.join(sorted(missing_arms))}.")
    if unexpected := trials.models - {index["model"]}:
        flags.append(f"Unexpected or mixed models: {', '.join(sorted(unexpected))}.")
    flags.extend(
        f"Target touched in an arm without the target: {label}."
        for label in trials.touched
    )
    for arm, values in routing.items():
        if values["status"] == "invalid: detector":
            flags.append(
                f"{arm} routing is invalid: detector control missing or failed."
            )
        flags.extend(
            f"Routing probe missing or incomplete: {label}."
            for label in values["incomplete"]
        )
    flags.append("WATCHDOG.md is unmeasured: the advisor is disabled in trials.")
    return flags


def build(out: Path) -> dict:
    """Read a run directory, write its reports, and return its JSON report."""
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    reps = _reps(out, index)
    trials = _Trials(index["model"])
    for (case_id, case), arm, rep in product(
        index["cases"].items(), index["arms"], reps
    ):
        _record_run(trials, case_id, case, arm, out / "runs" / case_id / f"{arm}-{rep}")
    base = index["comparator"]
    families = stats.family_deltas(index["cases"], trials.outcomes, "with", base)
    gates = {arm: _gates(index["cases"], trials, arm) for arm in ("with", base)}
    cost = _cost(index, trials)
    complete = (
        not trials.incomplete
        and trials.models <= {index["model"]}
        and {"with", base} <= set(index["arms"])
    )
    summary = stats.verdict(
        stats.Evidence(
            families,
            gates["with"],
            gates[base],
            cost["ratio"],
            index["contract"],
            base,
            complete,
        )
    )
    routing = _routing(out, index, reps)
    data = {
        **summary,
        **{
            key: index[key]
            for key in ("plan", "split", "model", "unit", "comparator", "contract")
        },
        "exploratory": index["split"] == "dev",
        "scope": (
            "Bounds assume independent outcomes across preselected families and "
            "cover only this equally weighted panel with the tested model and setup, "
            "not the frequency or effect on unseen workloads."
        ),
        "gates": gates,
        "families": families,
        "delivery": _delivery(index, trials, reps),
        "routing": routing,
        "cost": cost,
        "flags": _flags(index, trials, routing),
    }
    (out / "report.json").write_text(
        json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "report.md").write_text(_markdown(data), encoding="utf-8")
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="run directory containing index.json")
    build(parser.parse_args().out)


if __name__ == "__main__":
    main()
