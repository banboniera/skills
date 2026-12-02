#!/usr/bin/env python3
"""Aggregate a trial iteration into benchmark.json, benchmark.md and a self-contained report.html.

Usage: report.py <iteration-dir> [--previous <iteration-dir>]

Reads index.json and each run's metrics.json, checks.json and grading.json. Arm means describe
what was scored. Case outcomes count every planned run: a run passes only when every planned
check and expectation was scored and passed; a skipped, ungraded or partly graded run, or a check
that could not decide (exit 125 or a timeout), is incomplete, never a pass. A failed criterion
fails the run even when the session exited nonzero.
"""

from __future__ import annotations

import argparse
import html as h
import json
import statistics
from pathlib import Path
from typing import TYPE_CHECKING, Any

from trial import observed_models

if TYPE_CHECKING:
    from collections.abc import Callable

METRICS = ("expectations", "checks", "seconds", "cost", "tokens")
WITHIN_ARM_SPREAD_LIMIT = 0.5
GATED = ("control", "boundary")  # every `with` run must pass


def stats(values: list[float]) -> dict:
    if not values:
        return {"mean": None, "stddev": None, "n": 0}
    return {
        "mean": round(statistics.fmean(values), 4),
        "stddev": round(statistics.stdev(values), 4) if len(values) > 1 else 0.0,
        "n": len(values),
    }


def load_run(out: Path, run: dict) -> dict:
    """A planned run with whatever artifacts it left; a missing file reads as None or empty."""
    if run.get("status") != "done":
        return {**run, "models": [], "metrics": None, "checks": [], "grading": None}
    d = out / run["dir"]

    def artifact(name: str, default: Any) -> Any:
        path = d / name
        return json.loads(path.read_text()) if path.exists() else default

    metrics = artifact("metrics.json", None)
    return {
        **run,
        "models": (metrics or {}).get("models") or [],
        "metrics": metrics,
        "checks": artifact("checks.json", []),
        "grading": artifact("grading.json", None),
    }


def loaded(metrics: dict, kind: str, name: str) -> bool:
    loads = metrics.get("loads", {})
    if kind == "skill":
        return name in loads.get("skills", [])
    if kind == "rule":
        return name in loads.get("rules", [])
    return bool(loads.get("command_expanded"))


def rate(items: list[bool]) -> float | None:
    return sum(items) / len(items) if items else None


def per_rep(runs: list[dict], score: Callable[[dict], float | None]) -> dict:
    """Mean ± stddev over reps of the per-rep mean across evals: the spread is run-to-run noise, not eval difficulty."""
    by_rep: dict[int, list[float]] = {}
    for r in runs:
        value = score(r)
        if value is not None:
            by_rep.setdefault(r["rep"], []).append(value)
    return stats([statistics.fmean(v) for _, v in sorted(by_rep.items())])


def comparator(arms: list[str]) -> str | None:
    """The arm `with` is judged against: the shipped version if present, else no guidance."""
    if "with" not in arms:
        return None
    return next((a for a in arms if a.startswith("old=")), None) or (
        "without" if "without" in arms else None
    )


def criteria(spec: dict) -> list[str] | None:
    """The planned criteria of one eval, checks by definition; None for an index that predates check identities."""
    checks = spec.get("checks")
    if checks is None or any(not isinstance(c, dict) for c in checks):
        return None
    return sorted(
        [f"check {c['name']} {c['id']}" for c in checks]
        + [f"expectation {x}" for x in spec.get("expectations") or []]
    )


def check_key(check: dict | str, *, by_id: bool) -> tuple[str, str | None]:
    """A check by name and, when the plan records identities, by the definition that produced it."""
    if isinstance(check, str):
        return check, None
    return check["name"], check.get("id") if by_id else None


def known_grades(run: dict, spec: dict) -> list[dict]:
    """The run's grades of planned expectations, even when some are missing: a known failure stays a failure."""
    planned = set(spec.get("expectations") or [])
    return [
        e
        for e in (run["grading"] or {}).get("expectations") or []
        if e["text"] in planned
    ]


def matched_grades(run: dict, spec: dict) -> list[dict] | None:
    """The run's planned grades when they cover every planned expectation once; unplanned grades are ignored."""
    known = known_grades(run, spec)
    planned = sorted(spec.get("expectations") or [])
    return known if sorted(e["text"] for e in known) == planned else None


def by_identity(planned: list | None) -> bool:
    return bool(planned) and all(isinstance(c, dict) and "id" in c for c in planned)


def matched_checks(run: dict, spec: dict) -> list[dict]:
    """The run's results for its planned checks; an index that predates planned checks scores what the run recorded."""
    planned = spec.get("checks")
    if planned is None:
        return run["checks"]
    by_id = by_identity(planned)
    keys = {check_key(c, by_id=by_id) for c in planned}
    return [c for c in run["checks"] if check_key(c, by_id=by_id) in keys]


def verdict(check: dict) -> bool | None:
    """True or False, or None when the check could not decide (exit 125 or a timeout)."""
    if "exit_code" in check and check["exit_code"] is None:
        return None
    return check["passed"]


def check_share(checks: list[dict]) -> float | None:
    """The share of passing checks among those that reached a verdict."""
    return rate([v for v in map(verdict, checks) if v is not None])


def checks_rate(runs: list[list[dict]]) -> float | None:
    """Mean over runs of each run's share of passing checks: the metric the loop and the report share."""
    shares = [s for s in map(check_share, runs) if s is not None]
    return statistics.fmean(shares) if shares else None


def outcome(run: dict, spec: dict) -> tuple[str, list[str], bool]:
    """(pass, fail or incomplete; the reasons; whether every planned criterion was scored) for one planned run.

    A verified failure blocks even with other evidence missing; only complete runs are compared.
    """
    if run.get("status") != "done":
        return "incomplete", [run.get("status") or "not run"], False
    if run["metrics"] is None:
        return "incomplete", ["no metrics.json"], False
    planned = spec.get("checks")
    by_id = by_identity(planned)
    scored = matched_checks(run, spec)
    grades = matched_grades(run, spec)
    failed = [f"failed: {c['name']}" for c in scored if verdict(c) is False]
    failed += [
        f"failed: {e['text']}" for e in known_grades(run, spec) if not e["passed"]
    ]
    graded = (run["grading"] or {}).get("expectations")
    missing = [
        *(f"check {c['name']} could not decide" for c in scored if verdict(c) is None),
        *(
            why
            for why, absent in (
                ("ungraded", bool(spec.get("expectations")) and graded is None),
                (
                    "grades differ from the planned expectations",
                    graded is not None and grades is None,
                ),
                (
                    "checks differ from the planned checks",
                    planned is not None
                    and sorted(check_key(c, by_id=by_id) for c in scored)
                    != sorted(check_key(c, by_id=by_id) for c in planned),
                ),
                (
                    "nothing scored",
                    all(verdict(c) is None for c in scored)
                    and not known_grades(run, spec),
                ),
            )
            if absent
        ),
    ]
    exit_code = run["metrics"]["exit_code"]
    if exit_code != 0:
        return (
            ("fail" if failed else "incomplete"),
            [
                f"exit {exit_code}",
                *failed,
                *missing,
            ],
            False,
        )
    if failed:
        return "fail", [*failed, *missing], not missing
    return ("incomplete", missing, False) if missing else ("pass", [], True)


def gate(outcomes: dict[str, list[str]], base: str | None) -> str:
    """pass, fail, incomplete, or unstable: `with` failed a case the shipped version also fails."""
    ours = outcomes["with"]
    if "fail" in ours:
        shipped_fails = base and base.startswith("old=") and "fail" in outcomes[base]
        return "unstable" if shipped_fails else "fail"
    return "pass" if ours and all(o == "pass" for o in ours) else "incomplete"


def comparison(outcomes: dict[str, list[str]], base: str | None) -> str | None:
    """better, same or worse: `with`'s share of passing runs against its comparator's; callers pass a base only for comparable runs."""
    if not base:
        return None
    ours, theirs = outcomes["with"], outcomes[base]
    delta = ours.count("pass") / len(ours) - theirs.count("pass") / len(theirs)
    return "better" if delta > 0 else "worse" if delta < 0 else "same"


def arm_summary(runs: list[dict], kind: str, name: str) -> dict:
    return {
        "runs": len(runs),
        "graded": sum(1 for r in runs if r["fully_graded"]),
        "expectations": per_rep(
            runs,
            lambda r: rate([e["passed"] for e in r["grades"]]) if r["grades"] else None,
        ),
        "checks": per_rep(runs, lambda r: check_share(r["scored"])),
        "seconds": stats([r["metrics"]["seconds"] for r in runs]),
        "cost": stats([r["metrics"]["cost"] for r in runs]),
        "tokens": stats([float(sum(r["metrics"]["tokens"].values())) for r in runs]),
        "loaded": rate([loaded(r["metrics"], kind, name) for r in runs]),
        "touched": rate([bool(r["metrics"].get("touched_target")) for r in runs]),
        "failed_exits": sum(r["metrics"]["exit_code"] != 0 for r in runs),
    }


def item_rows(
    ev: str,
    ev_runs: list[dict],
    arms: list[str],
    category: str | None,
    base: str | None,
) -> list[dict]:
    """Pass rate by arm of each expectation and check of one eval, with what to read about it."""
    names: dict[tuple[str, str], None] = {}
    for r in ev_runs:
        for e in r["grades"] or []:
            names[("expectation", e["text"])] = None
        for c in r["scored"]:
            names[("check", c["name"])] = None
    rows = []
    for item_kind, item in names:
        per_arm: dict[str, list[bool]] = {arm: [] for arm in arms}
        for r in ev_runs:
            if item_kind == "expectation":
                found = [e["passed"] for e in r["grades"] or [] if e["text"] == item]
            else:
                found = [verdict(c) for c in r["scored"] if c["name"] == item]
            per_arm[r["arm"]] += [v for v in found if v is not None]
        rows.append(
            {
                "eval": ev,
                "kind": item_kind,
                "name": item,
                "rates": {arm: rate(v) for arm, v in per_arm.items()},
                "flag": flag(per_arm, category, base),
            }
        )
    return rows


def benchmark(out: Path) -> dict:
    index = json.loads((out / "index.json").read_text())
    kind, name, arms = index["kind"], index["name"], index["arms"]
    planned = [load_run(out, r) for r in index["runs"]]
    for r in planned:
        spec = index["evals"][r["eval"]]
        r["grades"], r["scored"] = known_grades(r, spec), matched_checks(r, spec)
        r["fully_graded"] = matched_grades(r, spec) is not None
    runs = [r for r in planned if r["metrics"]]
    models = observed_models(runs)
    one_model = len(models) == 1 and "unknown" not in models
    base = comparator(arms)
    items, cases = [], {}
    for ev, spec in index["evals"].items():
        mine = [r for r in planned if r["eval"] == ev]
        scored = {
            arm: [outcome(r, spec) for r in mine if r["arm"] == arm] for arm in arms
        }
        outcomes = {arm: [o for o, _, _ in s] for arm, s in scored.items()}
        complete = {
            arm: bool(s) and all(c for _, _, c in s) for arm, s in scored.items()
        }
        comparable = (
            base if base and one_model and complete["with"] and complete[base] else None
        )
        category = spec.get("category")
        relation = comparison(outcomes, comparable)
        cases[ev] = {
            "category": category,
            "split": spec.get("split"),
            "prompt": spec.get("prompt"),
            "plan": spec,
            "criteria": criteria(spec),
            "outcomes": outcomes,
            "complete": complete,
            "loaded": {
                arm: [loaded(r["metrics"], kind, name) for r in runs_of]
                for arm in arms
                if (runs_of := [r for r in mine if r["arm"] == arm and r["metrics"]])
            },
            "reasons": {
                arm: sorted(
                    {why for o, reasons, _ in s if o != "pass" for why in reasons}
                )
                for arm, s in scored.items()
            },
            "gate": gate(outcomes, base)
            if category in GATED and "with" in arms
            else None,
            "comparison": relation,
            "flag": f"worse in with than {base}" if relation == "worse" else None,
        }
        items += item_rows(
            ev, [r for r in runs if r["eval"] == ev], arms, category, comparable
        )
    eligible = index.get("eligible", len(index["evals"]))
    subset = (len(index["evals"]), eligible) if eligible > len(index["evals"]) else None
    gate_verdict, why = overall_gate(cases, models)
    if gate_verdict and subset:
        why = "; ".join(filter(None, [why, f"{subset[0]} of {subset[1]} cases"]))
    return {
        "target": index["target"],
        "kind": kind,
        "name": name,
        "model": index.get("model"),
        "models": models,
        "comparator": base,
        "splits": sorted({c["split"] or "unrecorded" for c in cases.values()}),
        "arms": {
            arm: arm_summary([r for r in runs if r["arm"] == arm], kind, name)
            for arm in arms
        },
        "complete": {
            arm: all(c["complete"][arm] for c in cases.values()) for arm in arms
        },
        "categories": categories(cases, arms),
        "cases": cases,
        "gate": gate_verdict,
        "gate_reason": why,
        "subset": subset,
        "arms_setup": index.get("arms_setup"),
        "test_spent": bool(index.get("test_spent"))
        and any(c["split"] == "test" for c in cases.values()),
        "items": items,
        "spent": index.get("spent"),
        "stopped": index.get("stopped"),
        "references": index.get("references", []),
        "hidden": index.get("hidden_skills", []) + index.get("hidden_rules", [])
        or index.get("hidden_in_without", []),
        "skipped": sum(r.get("status") != "done" for r in index["runs"]),
    }


def overall_gate(cases: dict, models: list[str]) -> tuple[str | None, str]:
    """fail on any failed gate; pass only when every gate passed on one known model; None without gates."""
    gates = [c["gate"] for c in cases.values() if c["gate"]]
    if not gates:
        return None, ""
    if blocked := [
        f"{gates.count(g)} {text}"
        for g, text in (
            ("fail", "failed"),
            ("unstable", "failed, and fail in the shipped version too"),
        )
        if g in gates
    ]:
        return "fail", "; ".join(blocked)
    if "incomplete" in gates:
        return "incomplete", f"{gates.count('incomplete')} incomplete"
    if len(models) != 1 or "unknown" in models:
        return "incomplete", f"models: {', '.join(models) or 'none'}"
    return "pass", ""


def categories(cases: dict, arms: list[str]) -> dict:
    """Per category: planned, passed and incomplete runs and cases passing every run by arm; cases where `with` beats its comparator."""
    out: dict[str, dict] = {}
    for case in cases.values():
        row = out.setdefault(
            case["category"] or "unclassified",
            {
                "cases": 0,
                "arms": {
                    arm: dict.fromkeys(("runs", "passed", "incomplete", "every_run"), 0)
                    for arm in arms
                },
                "versus": dict.fromkeys(("better", "same", "worse", "not compared"), 0),
            },
        )
        row["cases"] += 1
        row["versus"][case["comparison"] or "not compared"] += 1
        for arm, outcomes in case["outcomes"].items():
            a = row["arms"][arm]
            a["runs"] += len(outcomes)
            a["passed"] += outcomes.count("pass")
            a["incomplete"] += outcomes.count("incomplete")
            a["every_run"] += bool(outcomes) and all(o == "pass" for o in outcomes)
    return out


def flag(
    per_arm: dict[str, list[bool]], category: str | None = None, base: str | None = None
) -> str | None:
    """What to read about an item: `with` below its comparator, or why it tells little.

    With a comparable base, only `with` and that base are compared; otherwise every arm is read alone.
    """
    if base:
        per_arm = {arm: per_arm.get(arm, []) for arm in ("with", base)}
    rates = [r for r in (rate(v) for v in per_arm.values()) if r is not None]
    if not rates:
        return None
    if max(rates) == 0:
        return "never passes"
    ours, theirs = rate(per_arm.get("with", [])), rate(per_arm.get(base or "", []))
    if ours is not None and theirs is not None and ours < theirs:
        return f"worse in with than {base}"
    spread = max(rates) - min(rates)
    if spread < WITHIN_ARM_SPREAD_LIMIT and any(
        0 < (rate(v) or 0) < 1 for v in per_arm.values() if len(v) > 1
    ):
        return "varies within an arm"
    if (
        base
        and ours is not None
        and ours == theirs
        and not (category in GATED and ours == 1)
    ):
        return f"same in with and {base}"
    return None


def incomparable(current: dict, previous: dict) -> str | None:
    """Why two iterations' means cannot be compared at all, or None."""
    models = current["models"]
    if len(models) != 1 or models[0] == "unknown" or previous.get("models") != models:
        return "the iterations ran on different or unknown models"
    cases = [b.get("cases", {}) for b in (current, previous)]
    if not cases[1] or any(
        c.get("criteria") is None or c.get("plan") is None
        for b in cases
        for c in b.values()
    ):
        return "an iteration does not record its plan and criteria"
    if [{ev: c["plan"] for ev, c in b.items()} for b in cases] != [
        {ev: c["plan"] for ev, c in b.items()} for b in reversed(cases)
    ]:
        return "the iterations planned different evals, prompts, fixtures, splits, categories, checks or expectations"
    if current.get("arms_setup") != previous.get("arms_setup"):
        return "the iterations hid different guidance in an arm"
    return None


def deltas(current: dict, previous: dict) -> dict | None:
    """Mean changes per arm; an arm with incomplete runs in either iteration gets None."""
    if incomparable(current, previous):
        return None
    out: dict[str, dict | None] = {}
    for arm, s in current["arms"].items():
        before = previous["arms"].get(arm)
        if not before:
            continue
        if not (current["complete"][arm] and previous["complete"][arm]):
            out[arm] = None
            continue
        out[arm] = {}
        for m in METRICS:
            a, b = s[m]["mean"], before[m]["mean"]
            out[arm][m] = round(a - b, 4) if a is not None and b is not None else None
    return out


def fmt(s: dict, *, pct: bool = False) -> str:
    if s["mean"] is None:
        return "-"
    if pct:
        return f"{s['mean'] * 100:.0f}% ± {s['stddev'] * 100:.0f}"
    return f"{s['mean']:.2f} ± {s['stddev']:.2f}"


def model_text(b: dict) -> str:
    """The models the runs used: a requested model can fall back, and the session default is no name."""
    used = ", ".join(b["models"]) or "no runs"
    mixed = (
        " (mixed/unknown: arms are not comparable)"
        if len(b["models"]) > 1 or "unknown" in b["models"]
        else ""
    )
    return f"{used}{mixed}; requested {b['model'] or 'session default'}"


def rates_text(rates: dict) -> str:
    return ", ".join(f"{arm} {pct(v)}" for arm, v in rates.items())


def pct(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.0f}%"


def counts_text(outcomes: list[str]) -> str:
    text = ", ".join(
        f"{outcomes.count(o)} {o}"
        for o in ("pass", "fail", "incomplete")
        if o in outcomes
    )
    return text or "-"


def delta_lines(b: dict, delta: dict | None) -> list[str]:
    if b.get("delta_withheld"):
        return [
            f"Change against the previous iteration withheld: {b['delta_withheld']}."
        ]
    if not delta:
        return []
    return ["Change against the previous iteration (mean):"] + [
        f"- {arm}: "
        + (
            ", ".join(f"{k} {v:+}" for k, v in d.items() if v is not None)
            if d is not None
            else "withheld: incomplete runs"
        )
        for arm, d in delta.items()
    ]


def tables(b: dict) -> list[tuple[str, list[str], list[list[str]]]]:
    """(title, header, rows) of the case and category tables, shared by markdown and html."""
    arms = list(b["arms"])
    base = b["comparator"]
    if b["gate"]:
        gate = f"Gates: {b['gate']}" + (
            f" ({b['gate_reason']})" if b["gate_reason"] else ""
        )
    elif "with" not in b["arms"]:
        gate = "Gates: none (no with arm)"
    else:
        gate = "Gates: none (no control or boundary case)"

    def why(c: dict) -> str:
        """The flag, then why runs did not pass in `with` and in every other arm."""
        others = [
            f"{arm}: {reason}"
            for arm, reasons in c["reasons"].items()
            if arm != "with"
            for reason in reasons
        ]
        return "; ".join(
            filter(None, [c["flag"], *c["reasons"].get("with", []), *others])
        )

    def loads(c: dict) -> str:
        runs = c["loaded"].get("with")
        return f"{sum(runs)}/{len(runs)}" if runs else "-"

    cases = [
        [
            ev,
            c["category"] or "-",
            c["split"] or "-",
            c["gate"] or "-",
            *(counts_text(c["outcomes"][a]) for a in arms),
            loads(c),
            why(c),
        ]
        for ev, c in sorted(b["cases"].items(), key=lambda kv: kv[1]["gate"] is None)
    ]
    rows = []
    for category, row in b["categories"].items():
        cells = [
            f"{s['passed']}/{s['runs']} runs pass, {s['every_run']}/{row['cases']} cases every run"
            + (f", {s['incomplete']} incomplete" if s["incomplete"] else "")
            for s in (row["arms"][a] for a in arms)
        ]
        versus = ", ".join(f"{n} {k}" for k, n in row["versus"].items() if n)
        rows.append([category, str(row["cases"]), *cells, versus])
    return [
        (
            f"Cases ({gate}; control and boundary cases must pass every with run)",
            [
                "Eval",
                "Category",
                "Split",
                "Gate",
                *arms,
                "Loaded in with",
                "Flag, or why runs did not pass",
            ],
            cases,
        ),
        (
            f"Categories (comparator: {base or 'none'})",
            [
                "Category",
                "Cases",
                *arms,
                f"with against {base or 'no comparator'}: cases",
            ],
            rows,
        ),
    ]


def header_lines(b: dict) -> list[str]:
    lines = [
        f"Model: {model_text(b)}; split: {', '.join(b['splits'])}; spent ${b['spent']}"
    ]
    if b["stopped"]:
        lines.append(f"Stopped early: {b['stopped']}")
    if b["skipped"] or any(s["failed_exits"] for s in b["arms"].values()):
        exits = ", ".join(
            f"{arm} {s['failed_exits']}"
            for arm, s in b["arms"].items()
            if s["failed_exits"]
        )
        lines.append(
            f"Runs not finished: {b['skipped']} skipped; nonzero exits: {exits or 'none'}"
        )
    if incomplete := [arm for arm, ok in b["complete"].items() if not ok]:
        lines.append(f"Evidence incomplete in: {', '.join(incomplete)}")
    if b.get("test_spent"):
        lines.append(
            "Test split already spent: an earlier held-out comparison decided a change on these cases"
        )
    if b.get("subset"):
        selected, eligible = b["subset"]
        lines.append(
            f"Subset: {selected} of {eligible} cases in the split; gates and counts cover only these"
        )
    if b["references"]:
        lines.append(
            "Guidance linking to the target: "
            + ", ".join(b["references"])
            + (
                "; hidden in the without arm: " + ", ".join(b["hidden"])
                if b["hidden"]
                else "; installed in every arm"
            )
        )
    return lines


ARM_HEADER = [
    "Arm",
    "Runs",
    "Loaded",
    "Touched files",
    "Expectations",
    "Checks",
    "Seconds",
    "Cost USD",
    "Tokens",
]


def arm_row(arm: str, s: dict) -> list[str]:
    return [
        arm,
        str(s["runs"]),
        pct(s["loaded"]),
        pct(s["touched"]),
        fmt(s["expectations"], pct=True),
        fmt(s["checks"], pct=True),
        fmt(s["seconds"]),
        fmt(s["cost"]),
        fmt(s["tokens"]),
    ]


def markdown(b: dict, delta: dict | None) -> str:
    def table(header: list[str], rows: list[list[str]]) -> list[str]:
        return [
            "| " + " | ".join(header) + " |",
            "|" + "---|" * len(header),
            *("| " + " | ".join(row) + " |" for row in rows),
        ]

    lines = [f"# Benchmark: {b['kind']} {b['name']}", "", *header_lines(b), ""]
    lines += table(ARM_HEADER, [arm_row(arm, s) for arm, s in b["arms"].items()])
    if extra := delta_lines(b, delta):
        lines += ["", *extra]
    lines += [
        "",
        (
            "Expectations and checks: mean ± stddev across reps of the per-rep mean over evals. "
            "Touched files: runs that reached the target's files by path (in the without arm, a leak)."
        ),
    ]
    for title, header, rows in tables(b):
        lines += ["", f"## {title}", "", *table(header, rows)]
    if flagged := [i for i in b["items"] if i["flag"]]:
        lines += ["", "## Flagged expectations and checks", ""]
        lines += [
            f'- {i["eval"]} {i["kind"]} "{i["name"]}": {i["flag"]} ({rates_text(i["rates"])})'
            for i in flagged
        ]
    return "\n".join(lines) + "\n"


CSS = """body{font:14px/1.45 system-ui,sans-serif;margin:2em;max-width:1200px}table{border-collapse:collapse;margin:1em 0}
td,th{border:1px solid #8884;padding:4px 8px;text-align:left;vertical-align:top}pre{white-space:pre-wrap;background:#8881;padding:8px;max-height:40em;overflow:auto}
.pass{color:#1a7f37}.fail{color:#cf222e}details{margin:.4em 0}summary{cursor:pointer}.flag{color:#9a6700}"""


def html(b: dict, out: Path, delta: dict | None) -> str:
    e = h.escape

    def table(header: list[str], rows: list[list[str]]) -> str:
        return (
            "<table><tr>"
            + "".join(f"<th>{e(x)}" for x in header)
            + "".join("<tr>" + "".join(f"<td>{e(x)}" for x in row) for row in rows)
            + "</table>"
        )

    parts = [
        f"<!doctype html><meta charset=utf-8><title>{e(b['name'])} benchmark</title><style>{CSS}</style>",
        f"<h1>{e(b['kind'])} {e(b['name'])}</h1>",
        *(f"<p>{e(line)}</p>" for line in header_lines(b)),
        table(ARM_HEADER, [arm_row(arm, s) for arm, s in b["arms"].items()]),
        *(f"<p>{e(line)}</p>" for line in delta_lines(b, delta)),
    ]
    for title, header, rows in tables(b):
        parts.append(f"<h2>{e(title)}</h2>" + table(header, rows))
    parts.append(
        "<h2>Expectations and checks</h2>"
        + table(
            ["Eval", "Kind", "Name", "Pass rate by arm", "Flag"],
            [
                [
                    i["eval"],
                    i["kind"],
                    i["name"],
                    rates_text(i["rates"]),
                    i["flag"] or "",
                ]
                for i in b["items"]
            ],
        )
    )
    parts.append("<h2>Runs</h2>")
    index = json.loads((out / "index.json").read_text())
    for ev, spec in index["evals"].items():
        parts.append(f"<h3>{e(ev)}</h3><pre>{e(spec['prompt'])}</pre>")
        for run in (load_run(out, r) for r in index["runs"] if r["eval"] == ev):
            result, reasons, _ = outcome(run, spec)
            if run["metrics"] is None:
                parts.append(
                    f"<p>{e(run['arm'])} #{run['rep']}: {result}: {e('; '.join(reasons))}</p>"
                )
                continue
            parts.append(run_html(run, spec, out / run["dir"], (result, reasons)))
    return "\n".join(parts)


def run_html(run: dict, spec: dict, d: Path, scored: tuple[str, list[str]]) -> str:
    """One run's detail: its planned grades and checks only, as the outcome scored them."""
    e = h.escape
    result, reasons = scored
    m = run["metrics"]

    def cell(*, passed: bool | None) -> str:
        text = "undecided" if passed is None else "pass" if passed else "fail"
        return f"<tr><td class={'pass' if passed else 'fail'}>{text}"

    rows = "".join(
        f"{cell(passed=g['passed'])}<td>{e(g['text'])}<td>{e(str(g.get('p_yes', '')))}<td>{e(g.get('evidence') or '')}"
        for g in known_grades(run, spec)
    )
    rows += "".join(
        f"{cell(passed=verdict(c))}<td>check: {e(c['name'])}"
        f"<td>{'timed out' if c.get('exit_code', 0) is None else 'exit ' + str(c['exit_code'])}"
        f"<td><pre>{e(c['output'][-1500:])}</pre>"
        for c in matched_checks(run, spec)
    )
    loads = m.get("loads", {})
    diff = (d / "diff.patch").read_text() if (d / "diff.patch").exists() else ""
    final = (d / "final.md").read_text() if (d / "final.md").exists() else ""
    summary = (
        f"<span class={'pass' if result == 'pass' else 'fail'}>{result}</span>"
        + (f" ({e('; '.join(reasons))})" if reasons else "")
    )
    return (
        f"<details><summary><b>{e(run['arm'])} #{run['rep']}</b>: {summary}, exit {m['exit_code']}, "
        f"{e(', '.join(run['models']) or 'unknown')}, "
        f"${m['cost']:.2f}, {m['seconds']}s, loaded skills {e(', '.join(loads.get('skills', [])) or '-')}, "
        f"rules {e(', '.join(loads.get('rules', [])) or '-')}</summary>"
        f"<p>Prompt:</p><pre>{e(m.get('prompt', ''))}</pre>"
        f"<table><tr><th>Result<th>Expectation or check<th>P(yes)<th>Evidence{rows}</table>"
        f"<p>Final answer:</p><pre>{e(final)}</pre>"
        f"<details><summary>Diff ({len(diff.splitlines())} lines)</summary><pre>{e(diff[:100_000])}</pre></details>"
        f"<p>Tool calls: {e(json.dumps(m.get('tool_calls', {})))}; session: {e(str(d / 'session'))}</p></details>"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("out", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    b = benchmark(args.out)
    delta = None
    if args.previous:
        saved = args.previous / "benchmark.json"
        if not saved.exists():
            parser.error(f"{saved} is missing: run report.py on {args.previous} first")
        previous = json.loads(saved.read_text())
        b["delta_withheld"] = incomparable(b, previous)
        delta = deltas(b, previous)
    (args.out / "benchmark.json").write_text(
        json.dumps({**b, "delta": delta}, indent=2)
    )
    (args.out / "benchmark.md").write_text(markdown(b, delta))
    (args.out / "report.html").write_text(html(b, args.out, delta))
    print((args.out / "benchmark.md").read_text())
    print(f"report: {args.out / 'report.html'}")


if __name__ == "__main__":
    main()
