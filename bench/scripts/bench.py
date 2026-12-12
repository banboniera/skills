#!/usr/bin/env python3
"""Compare two isolated OMP profiles on the same independent cases."""

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

import gateway
import profiles
import report
import rulecases
import sandbox
import session
import suite
from ledger import Ledger, session_ceiling


def _snapshot(path, root):
    path = path.resolve()
    digest = suite.digest(path)
    target = root / "suite" / path.name
    dev = not suite.is_confirm(path)

    def exclude(folder, names):
        if dev and Path(folder) == path.parent:
            return [
                n
                for n in names
                if n.startswith("confirm-") and (path.parent / n).is_dir()
            ]
        return []

    if root.is_relative_to(path.parent):
        msg = "put the suite and its fixtures in a dedicated directory"
        raise ValueError(msg)
    shutil.copytree(path.parent, target.parent, symlinks=True, ignore=exclude)
    if suite.digest(target) != digest or any(
        p.is_symlink() for p in target.parent.rglob("*")
    ):
        msg = "suite changed while copying or contains symbolic links"
        raise ValueError(msg)
    data = suite.load(target)
    return data, digest, target.parent


def _jobs(index, out):
    # Alternate which side starts first; keep both trials of a pair adjacent.
    for group, items in [
        ("runs", index["cases"].values()),
        ("probes", index["routing"]),
    ]:
        for i, item in enumerate(items):
            probe = group == "probes"
            case = {**item, "prompt": item["query"]} if probe else item
            for rep in range(1, index["reps"] + 1):
                order = (
                    ("baseline", "candidate")
                    if (i + rep) % 2
                    else ("candidate", "baseline")
                )
                for name in order:
                    path = out / group / item["id"] / f"{name}-{rep}"
                    yield session.Job(case, name, rep, path, read_only=probe)


def _prove(data, pair, folder):
    errors = []
    for name, built in pair.items():
        for case in data["cases"]:
            errors.extend(
                f"{name}: {problem}" for problem in session.prove(case, folder, built)
            )
    if errors:
        raise ValueError("\n".join(errors))
    scripted = sum(bool(case.get("checks")) for case in data["cases"])
    print(
        f"Smoke: {scripted}/{len(data['cases'])} cases with scripted checks verified on proof states; no agent outcomes measured."
    )


def _preflight(root, built, model, broker, routing):
    def prepare(name, *, probe=False):
        path = root / name
        session.prepare_copy({}, root, built, path / "work")
        return session.profile(path, built, read_only=probe)

    current = prepare("trial")
    if built.installed:
        entry = session.skill_listing(current, built.skill_file(current.agent))
        if entry["name"] != built.skill or not entry["description"].strip():
            msg = f"expected a discoverable skill named {built.skill}"
            raise ValueError(msg)
    models = sorted({model, *session.configured_roles(current).values()})
    if missing := [key for key in models if not broker.priced(key)]:
        msg = f"no gateway price for {missing}; use a profile with only the required roles"
        raise ValueError(msg)
    session.probe_state(current, model, broker, models)
    if routing:
        session.probe_state(prepare("probe", probe=True), model, broker, models)
    return models


@dataclass
class Batch:
    index: dict
    pair: dict
    folder: Path
    broker: gateway.Gateway
    out: Path
    db: Ledger

    def execute(self, receipt, concurrency):
        jobs = list(_jobs(self.index, self.out))
        cap = Decimal(self.index["cap"])
        self.out.mkdir(mode=0o700, parents=True, exist_ok=False)
        plan = self.db.record_plan(
            {
                "fingerprint": receipt,
                "out": str(self.out),
                "model": self.index["model"],
            },
            receipt,
            Decimal(self.index["budget"]),
        )
        session.save_json(
            self.out / "index.json", {**self.index, "plan": plan, "receipt": receipt}
        )
        keys = [str(job.path.relative_to(self.out)) for job in jobs]
        tickets = self.db.reserve_sessions(plan, keys, cap)
        if tickets is None:
            msg = "session reservation exceeds the approved budget"
            raise ValueError(msg)
        if self.index["split"] == "confirm":
            digest = profiles.fingerprint(self.index["profiles"]["candidate"])
            if problem := self.db.claim(self.index["suite_digest"], plan, digest):
                for ticket in tickets:
                    self.db.settle(ticket, Decimal(0))
                raise ValueError(problem)

        def run(job, ticket):
            trial = session.Trial(
                job,
                self.folder,
                self.pair[job.arm],
                self.index["model"],
                self.index["models"][job.arm],
                cap,
            )
            result = session.run_trial(
                trial, self.broker, lambda cost: self.db.settle(ticket, cost)
            )
            print(
                f"{job.path.relative_to(self.out)}: {result['status']}; USD {result['cost']}",
                flush=True,
            )
            return result["status"] == "done"

        print(f"Plan {plan}: {len(jobs)} sessions reserved")
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            outcomes = list(pool.map(run, jobs, tickets))
        _report(self.out)
        return int(not all(outcomes))


def _report(out):
    data = report.build(out)
    print(f"{out / 'report.md'}: {data['verdict']}")
    for reason in data["reasons"]:
        print(reason)


def _plan(args, root, data, pair, broker):
    model = args.model
    if (
        "/" not in model
        or not all(model.split("/", 1))
        or model != session.model_id(model)
    ):
        msg = "specify an exact provider/model"
        raise ValueError(msg)
    routing = data.get("routing", [])
    if data.get("confirm") and any(
        session.model_id(c["author"]["model"]).split("/", 1)[-1]
        == model.split("/", 1)[-1]
        for c in [*data["cases"], *routing]
    ):
        msg = "confirmation author must differ from the trial model"
        raise ValueError(msg)
    models = {
        name: _preflight(root / name, built, model, broker, routing)
        for name, built in pair.items()
    }
    version = subprocess.run(
        ["omp", "--version"], text=True, capture_output=True, check=True, timeout=15
    ).stdout.strip()
    return {
        "model": model,
        "models": models,
        "omp_version": version,
        "profiles": {n: p.manifest() for n, p in pair.items()},
        "installed": {n: p.installed for n, p in pair.items()},
        "unit": {"name": data["skill"], "kind": "skill"}
        if data.get("skill")
        else {"name": "profile", "kind": "profile"},
        "cases": {case["id"]: case for case in data["cases"]},
        "routing": routing,
        "contract": data["contract"],
        "split": "confirm" if data.get("confirm") else "dev",
        "reps": args.reps,
        "cap": str(args.cap),
        "budget": str(args.budget),
        "jobs": args.jobs,
        "out": str(args.out.absolute()),
        "engine": suite.tree_digest(
            Path(__file__).parent, skip=lambda p: p.name == "__pycache__"
        ),
    }


def _compare(args, root):
    data, digest, folder = _snapshot(args.suite, root)
    pair = profiles.pair(
        args.baseline, args.candidate, root / "profiles", data.get("skill")
    )
    print("Baseline -> candidate:", *profiles.difference(*pair.values()), sep="\n")
    if problems := sandbox.selftest(root):
        raise ValueError("\n".join(problems))
    _prove(data, pair, folder)
    if args.command == "smoke":
        return 0
    count = 2 * args.reps * (len(data["cases"]) + len(data.get("routing", [])))
    total = session_ceiling(args.cap, count)
    if args.budget < total:
        msg = f"budget of USD {args.budget} cannot cover {count} sessions at USD {args.cap} (USD {total})"
        raise ValueError(msg)
    if args.out.exists() or args.out.is_symlink():
        msg = "--out must be a new directory"
        raise ValueError(msg)
    with gateway.Gateway(root / "gateway.sock", root / "gateway.log") as broker:
        index = _plan(args, root, data, pair, broker)
        index["suite_digest"] = digest
        receipt = profiles.fingerprint(index)
        print(
            f"{args.model}: {count} sessions, {args.reps} repetitions; USD {args.cap}/session, USD {total} maximum. Grading excluded."
        )
        print(json.dumps(data["contract"], ensure_ascii=False))
        if args.approve is None:
            print(f"Receipt: {receipt}")
            return 0
        if args.approve != receipt:
            msg = "receipt mismatch; inspect and approve a fresh comparison"
            raise ValueError(msg)
        return Batch(index, pair, folder, broker, args.out, Ledger()).execute(
            receipt, args.jobs
        )


def _positive(value):
    number = int(value)
    if number < 1:
        msg = "expected a positive integer"
        raise argparse.ArgumentTypeError(msg)
    return number


def _usd(value):
    try:
        amount = Decimal(value)
    except InvalidOperation:
        amount = Decimal("NaN")
    if not amount.is_finite() or amount <= 0:
        msg = "expected a positive USD amount"
        raise argparse.ArgumentTypeError(msg)
    return amount


def _cli():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    smoke = commands.add_parser(
        "smoke", help="show profile differences and prove scripted checks offline"
    )
    compare = commands.add_parser(
        "compare",
        help="preflight without inference; --approve RECEIPT launches the exact batch",
    )
    for sub in (smoke, compare):
        for key in ("suite", "baseline", "candidate"):
            sub.add_argument("--" + key, type=Path, required=True)
    compare.add_argument("--model", required=True)
    compare.add_argument("--reps", type=_positive, default=3)
    compare.add_argument("--jobs", type=_positive, default=2)
    compare.add_argument("--cap", type=_usd, required=True)
    compare.add_argument("--budget", type=_usd, required=True)
    compare.add_argument("--out", type=Path, required=True)
    compare.add_argument("--approve", metavar="RECEIPT")
    commands.add_parser("report", help="score an existing batch offline").add_argument(
        "out", type=Path
    )
    commands.add_parser(
        "freeze", help="pin a candidate before opening confirmation tasks"
    ).add_argument("candidate", type=Path)
    register = commands.add_parser(
        "register", help="bind a one-use confirmation suite to a freeze"
    )
    register.add_argument("suite", type=Path)
    register.add_argument("--freeze", required=True)
    commands.add_parser("spend", help="inspect reservations and spend").add_argument(
        "plan"
    )
    rules = commands.add_parser(
        "rules", help="check deterministic OMP rule matching offline"
    )
    rules.add_argument("--rule", type=Path, required=True)
    rules.add_argument("--cases", type=Path, required=True)
    return parser.parse_args()


def _dispatch(args, root):
    match args.command:
        case "smoke" | "compare":
            return _compare(args, root)
        case "report":
            _report(args.out)
        case "freeze":
            candidate = profiles.build(args.candidate, root / "snapshot", None)
            print(
                Ledger().freeze(
                    str(args.candidate), profiles.fingerprint(candidate.manifest())
                )
            )
        case "register":
            data, digest, _ = _snapshot(args.suite, root)
            if not data.get("confirm"):
                msg = "register requires a confirmation suite"
                raise ValueError(msg)
            Ledger().register(digest, args.freeze)
            print(f"Registered {digest}")
        case "spend":
            print(json.dumps(Ledger().status(args.plan), default=str))
        case "rules":
            cases = json.loads(args.cases.read_text(encoding="utf-8")).get("rule_cases")
            if not cases:
                msg = "provide a nonempty rule_cases list"
                raise ValueError(msg)
            return rulecases.run(args.rule, cases)
    return 0


def main():
    args = _cli()
    try:
        with tempfile.TemporaryDirectory(prefix="bench-") as temp:
            return _dispatch(args, Path(temp))
    except (
        OSError,
        ValueError,
        RuntimeError,
        KeyError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as error:
        print(f"{args.command}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
