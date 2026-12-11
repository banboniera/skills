#!/usr/bin/env python3
"""Check, approve, and run paired trials of omp guidance."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import product
from pathlib import Path

import arms
import gateway
import report
import rulecases
import sandbox
import session
import suite
from ledger import Ledger, session_ceiling


@dataclass(frozen=True)
class Inputs:
    path: Path
    repo: Path
    data: dict
    digest: str
    agent_dir: Path | None = None

    @classmethod
    def load(
        cls, path: Path, repo: Path | None = None, *, agent_dir: Path | None = None
    ):
        path = path.resolve()
        digest = suite.digest(path)
        return cls(
            path,
            repo if repo is not None else repository(),
            suite.load(path),
            digest,
            (agent_dir or arms.host_dir()).resolve(),
        )

    def build(self, labels: list[str], scratch: Path) -> dict[str, arms.Built]:
        entries = arms.mirror(self.repo, self.agent_dir or arms.host_dir())
        return {
            label: arms.build(
                label,
                self.repo,
                entries,
                arms.Target(self.data["target"], self.data.get("install_at")),
                scratch / str(i),
            )
            for i, label in enumerate(dict.fromkeys(["with", *labels]))
        }

    def snapshot(self, scratch: Path) -> Path:
        def ignore(folder, names):
            return (
                [
                    name
                    for name in names
                    if name.startswith("confirm-")
                    and (self.path.parent / name).is_dir(follow_symlinks=False)
                ]
                if not self.data.get("confirm") and Path(folder) == self.path.parent
                else []
            )

        snapshot = scratch / "suite"
        shutil.copytree(self.path.parent, snapshot, symlinks=True, ignore=ignore)
        if suite.digest(snapshot / self.path.name) != self.digest:
            msg = "suite fingerprint moved while taking the run snapshot"
            raise ValueError(msg)
        return snapshot


def repository() -> Path:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return Path(
        session.require_output(result, "locate trial repository").strip()
    ).resolve()


def _version() -> str:
    result = subprocess.run(
        ["omp", "--version"], capture_output=True, text=True, timeout=15, check=False
    )
    return session.require_output(result, "omp --version").strip()


def _labels(labels: list[str], repo: Path) -> list[str]:
    resolved = [
        f"old={arms.revision(repo, value.removeprefix('old='))}"
        if value.startswith("old=")
        else value
        for value in labels
    ]
    if len(set(resolved)) != len(resolved):
        msg = "each arm must be named only once"
        raise ValueError(msg)
    return resolved


def _fingerprint(fields: dict) -> str:
    return hashlib.sha256(
        json.dumps(
            fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def _profile(
    root: Path, built: arms.Built, *, read_only: bool = False
) -> session.Profile:
    work = root / "work"
    session.prepare_copy({}, root, built, work)
    return session.profile(root, built, read_only=read_only)


def _model_id(model: str | None) -> str:
    if not model:
        msg = "no default model in the with arm; pass --model <provider/id>"
        raise ValueError(msg)
    model = session.model_id(model)
    provider, _, name = model.partition("/")
    if not provider or not name:
        msg = f"model must be an exact provider/id: {model!r}"
        raise ValueError(msg)
    return model


def _allowlist(model: str, roles: dict[str, str]) -> list[str]:
    return sorted({model, *map(_model_id, roles.values())})


@dataclass
class Prepared:
    inputs: Inputs
    labels: list[str]
    built: dict[str, arms.Built]
    model: str
    models: dict[str, list[str]]

    @classmethod
    def create(
        cls, inputs: Inputs, labels: list[str], model: str | None, scratch: Path
    ):
        sandbox.require()
        built = inputs.build(labels, scratch / "arms")
        roles = {
            label: session.configured_roles(_profile(scratch / "roles" / str(i), arm))
            for i, (label, arm) in enumerate(built.items())
        }
        effective = _model_id(model or roles["with"].get("default"))
        return cls(
            inputs,
            labels,
            built,
            effective,
            {label: _allowlist(effective, roles[label]) for label in built},
        )

    def fields(self) -> dict:
        return {
            "suite": str(self.inputs.path),
            "repo": str(self.inputs.repo),
            "agent_dir": str(self.inputs.agent_dir or arms.host_dir()),
            "suite_digest": self.inputs.digest,
            "model": self.model,
            "arms": self.labels,
            "arm_digests": {label: arm.digest for label, arm in self.built.items()},
            "models": self.models,
            "omp_version": _version(),
            "contract": self.inputs.data["contract"],
            "overlay": {
                "trial": arms.overlay(read_only=False),
                "probe": arms.overlay(read_only=True),
            },
        }

    def verify_prices(self, connection: gateway.Gateway):
        unpriced = sorted(
            {
                model
                for models in self.models.values()
                for model in models
                if not connection.priced(model)
            }
        )
        if unpriced:
            msg = f"gateway catalog has no priced model for {', '.join(unpriced)}"
            raise ValueError(msg)


def _check_omp(prepared: Prepared, root: Path):
    built = prepared.built["with"]
    unit = built.unit
    if unit.kind == "skill":
        current = _profile(root / "listing", built)
        installed = built.trial_unit(current.agent, current.work)
        skill = session.skill_listing(current, installed)
        print(
            f"skill {skill['name']}: {skill['description']} (hide: {str(skill['hide']).lower()})"
        )
        if not skill["description"].strip():
            msg = f"skill {skill['name']} has no description"
            raise ValueError(msg)
    with gateway.Gateway(root / "gateway.sock", root / "gateway.log") as connection:
        prepared.verify_prices(connection)
        for i, (label, arm) in enumerate(prepared.built.items()):
            modes = (False, True) if prepared.inputs.data.get("routing") else (False,)
            for read_only in modes:
                current = _profile(
                    root / f"rpc-{i}-{int(read_only)}", arm, read_only=read_only
                )
                try:
                    session.probe_state(
                        current, prepared.model, connection, prepared.models[label]
                    )
                except ValueError as error:
                    msg = f"{label}{' probe' if read_only else ''}: {error}"
                    raise ValueError(msg) from error


def cmd_check(args) -> int:
    inputs = Inputs.load(args.suite, agent_dir=args.agent_dir)
    problems = suite.problems(inputs.data, inputs.path)
    with tempfile.TemporaryDirectory(prefix="omp-check-") as temp:
        root = Path(temp)
        if isolation := sandbox.selftest(root):
            print("\n".join([*problems, *isolation]))
            return 1
        prepared = Prepared.create(
            inputs,
            _labels(args.arm or ["without", "with"], inputs.repo),
            args.model,
            root,
        )
        built = prepared.built["with"]
        for case in inputs.data["cases"]:
            problems.extend(session.prove(case, inputs.path.parent, built))
        if rule_cases := inputs.data.get("rule_cases"):
            if built.unit.kind != "rule":
                problems.append("rule_cases require a triggered rule target")
            elif rulecases.run(built.unit.files[0], rule_cases):
                problems.append("rule cases failed")
        try:
            _check_omp(prepared, root)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            problems.append(str(error))
        if not problems:
            print(f"check ok: {_fingerprint(prepared.fields())}")
            return 0
    print("\n".join(problems))
    return 1


def _controls(built: arms.Built):
    if built.installed and built.unit.kind in {"skill", "rulebook"}:
        unit = built.unit
        scheme = "skill" if unit.kind == "skill" else "rule"
        yield "read", f"Read {scheme}://{unit.name} and reply with its first heading."
        if unit.kind == "skill":
            yield "invoke", f"/skill:{unit.name} reply done"


def _session_counts(prepared: Prepared, reps: int) -> tuple[int, int]:
    data = prepared.inputs.data
    queries = data.get("routing", ())
    controls = (
        sum(1 for label in prepared.labels for _ in _controls(prepared.built[label]))
        if queries
        else 0
    )
    return (len(data["cases"]) + len(queries)) * len(
        prepared.labels
    ) * reps + controls, controls


def _plan_text(prepared: Prepared, fields: dict, receipt: str, counts: tuple[int, int]):
    inputs = prepared.inputs
    cases, queries = inputs.data["cases"], inputs.data.get("routing", ())
    count, controls = counts
    ceiling = session_ceiling(Decimal(fields["cap"]), count)
    print(
        f"Suite: {inputs.path}\nTarget: {inputs.data['target']}\nModel: {prepared.model}\nArms: {', '.join(prepared.labels)}\nReps: {fields['reps']}"
    )
    print(f"Contract: {json.dumps(fields['contract'], ensure_ascii=False)}")
    for case in cases:
        _show_case(case)
    for query in queries:
        print(f"Query {query['id']}: {query['source']} ({query['origin']})")
        print(
            f"  Prompt: {query['query']}\n  Expected loads: {', '.join(query['expect']) or 'none'}"
        )
    print(
        f"Sessions: {count} ({controls} detector controls); USD {fields['cap']} cap per session; USD {ceiling} maximum at caps; USD {fields['budget']} total budget"
    )
    for problem in suite.problems(inputs.data, inputs.path):
        print(f"Gap: {problem}")
    print(f"Receipt: {receipt}")


def _show_case(case: dict):
    print(
        f"Case {case['id']}: {case['kind']}, family {case['family']}, {case['source']} ({case['origin']})"
    )
    for key in ("fixture", "setup", "max_time", "decision"):
        if key in case:
            print(f"  {key}: {case[key]}")
    for prompt in case.get("prior_prompts", ()):
        print(f"  Prior prompt: {prompt}")
    print(f"  Prompt: {case['prompt']}")
    for check in case.get("checks", ()):
        print(
            f"  Check: {check['name']} ({check.get('timeout', 600)}s): {check['run']}"
        )
    for expectation in case.get("expectations", ()):
        print(f"  Expectation: {expectation}")


def cmd_plan(args) -> int:
    inputs = Inputs.load(args.suite, agent_dir=args.agent_dir)
    labels = _labels(args.arm, inputs.repo)
    if inputs.data.get("confirm") and "with" not in labels:
        msg = "a confirmation plan must include the with arm"
        raise ValueError(msg)
    if (args.answer is None) != (args.receipt is None) or (
        args.answer is not None and not args.answer.strip()
    ):
        msg = "approval requires both --receipt and the user's nonempty --answer"
        raise ValueError(msg)
    with tempfile.TemporaryDirectory(prefix="omp-plan-") as temp:
        prepared = Prepared.create(inputs, labels, args.model, Path(temp))
        counts = _session_counts(prepared, args.reps)
        required = session_ceiling(args.cap, counts[0])
        if args.budget < required:
            msg = f"{counts[0]} sessions need USD {required} at the session cap; budget is USD {args.budget}"
            raise ValueError(msg)
        fields = {
            **prepared.fields(),
            "reps": args.reps,
            "cap": str(args.cap),
            "budget": str(args.budget),
        }
        receipt = _fingerprint(fields)
        if args.answer is None:
            _plan_text(prepared, fields, receipt, counts)
        elif args.receipt != receipt:
            msg = "receipt mismatch: plan inputs changed; print a new plan for approval"
            raise ValueError(msg)
        else:
            plan_id = Ledger(args.ledger).record_plan(
                {**fields, "fingerprint": receipt}, args.answer, args.budget
            )
            print(f"approved: plan {plan_id}")
    return 0


def _selected(items, names):
    values = {item["id"]: item for item in items}
    if names is None:
        return list(values.values())
    if unknown := set(names) - values.keys():
        msg = f"not in the approved suite: {', '.join(sorted(unknown))}"
        raise ValueError(msg)
    return [value for key, value in values.items() if key in names]


@dataclass(frozen=True)
class Selection:
    cases: list[dict]
    queries: list[dict]
    labels: list[str]
    reps: int
    comparator: str

    @classmethod
    def narrowed(cls, args, data: dict, plan: dict):
        if data.get("confirm") and any((args.arm, args.case, args.query, args.reps)):
            msg = "cannot narrow a confirmation run; run every approved case, query, arm and repetition"
            raise ValueError(msg)
        labels = plan["arms"]
        try:
            narrowed = _labels(args.arm, Path(plan["repo"])) if args.arm else labels
        except ValueError as error:
            msg = f"requested arm is not in the approved plan: {error}"
            raise ValueError(msg) from error
        reps = args.reps if args.reps is not None else plan["reps"]
        if not set(narrowed) <= set(labels) or reps > plan["reps"]:
            msg = "requested arms or repetitions exceed the approved plan"
            raise ValueError(msg)
        select_all = not (args.case or args.query)
        cases = _selected(data["cases"], None if select_all else args.case or [])
        queries = _selected(
            data.get("routing", ()), None if select_all else args.query or []
        )
        base = next((label for label in labels if label != "with"), "without")
        return cls(cases, queries, narrowed, reps, base)

    def case_jobs(self, out: Path):
        for case, rep, label in product(
            self.cases, range(1, self.reps + 1), self.labels
        ):
            yield session.Job(
                case, label, rep, out / "runs" / case["id"] / f"{label}-{rep}"
            )

    def routing_jobs(self, out: Path, built: dict[str, arms.Built]):
        if not self.queries:
            return
        for label in self.labels:
            for name, prompt in _controls(built[label]):
                yield session.Job(
                    {"id": name, "prompt": prompt},
                    label,
                    1,
                    out / "controls" / f"{label}-{name}",
                    read_only=True,
                )
        for query, rep, label in product(
            self.queries, range(1, self.reps + 1), self.labels
        ):
            yield session.Job(
                {**query, "prompt": query["query"]},
                label,
                rep,
                out / "probes" / query["id"] / f"{label}-{rep}",
                read_only=True,
            )

    def index(self, plan_id: str, prepared: Prepared) -> dict:
        data = prepared.inputs.data
        unit = prepared.built["with"].unit
        return {
            "plan": plan_id,
            "split": "confirm" if data.get("confirm") else "dev",
            "model": prepared.model,
            "cases": {case["id"]: case for case in self.cases},
            "routing": self.queries,
            "unit": {"kind": unit.kind, "name": unit.name},
            "arms": self.labels,
            "comparator": self.comparator,
            "reps": self.reps,
            "installed": {
                label: prepared.built[label].installed for label in self.labels
            },
            "contract": data["contract"],
            "spent": "0",
        }


@dataclass
class Run:
    db: Ledger
    plan: dict
    prepared: Prepared
    suite_dir: Path
    out: Path
    connection: gateway.Gateway

    def reserve(self, jobs: list[session.Job]) -> list[int]:
        plan_id = self.plan["id"]
        cap = Decimal(self.plan["cap"])
        tickets = self.db.reserve_sessions(
            plan_id, [str(job.path.relative_to(self.out)) for job in jobs], cap
        )
        if tickets is None:
            left = self.db.status(plan_id)["left"]
            required = session_ceiling(cap, len(jobs))
            msg = f"budget refused before launch: {len(jobs)} sessions need USD {required}; USD {left} left"
            raise ValueError(msg)
        return tickets

    def launch(self, job: session.Job, ticket: int):
        label = job.arm
        trial = session.Trial(
            job,
            self.suite_dir,
            self.prepared.built[label],
            self.prepared.model,
            self.prepared.models[label],
            Decimal(self.plan["cap"]),
        )
        result = session.run_trial(
            trial, self.connection, lambda cost: self.db.settle(ticket, cost)
        )
        print(
            f"{job.path.relative_to(self.out)}: {result['status']}; USD {result['cost']}",
            flush=True,
        )
        return result["status"] == "done"

    def execute(self, jobs, tickets, concurrency: int) -> bool:
        ok = True
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            for result in executor.map(self.launch, jobs, tickets):
                ok &= result
        return ok


def _outdir(path: Path) -> Path:
    if path.is_symlink() or (
        path.exists() and (not path.is_dir() or any(path.iterdir()))
    ):
        msg = f"--out must be a new or empty directory: {path}"
        raise ValueError(msg)
    return path.resolve()


def cmd_run(args) -> int:
    out = _outdir(args.out)
    db = Ledger(args.ledger)
    plan = db.plan(args.plan)
    inputs = Inputs.load(
        Path(plan["suite"]), Path(plan["repo"]), agent_dir=Path(plan["agent_dir"])
    )
    if inputs.digest != plan["suite_digest"]:
        msg = "approved suite fingerprint moved; approve a new plan"
        raise ValueError(msg)
    selected = Selection.narrowed(args, inputs.data, plan)
    with tempfile.TemporaryDirectory(prefix="omp-run-") as temp:
        root = Path(temp)
        prepared = Prepared.create(inputs, plan["arms"], plan["model"], root)
        fields = {
            **prepared.fields(),
            **{key: plan[key] for key in ("reps", "cap", "budget")},
        }
        if _fingerprint(fields) != plan["fingerprint"]:
            msg = "approved plan fingerprint moved; check inputs and approve a new plan"
            raise ValueError(msg)
        snapshot = inputs.snapshot(root)
        with gateway.Gateway(root / "gateway.sock", root / "gateway.log") as connection:
            prepared.verify_prices(connection)
            return execute_run(
                Run(db, plan, prepared, snapshot, out, connection), selected, args.jobs
            )


def execute_run(run: Run, selected: Selection, jobs: int) -> int:
    out = _outdir(run.out)
    cases = list(selected.case_jobs(out))
    routing = list(selected.routing_jobs(out, run.prepared.built))
    tickets = run.reserve([*cases, *routing])
    ready = False
    try:
        out.mkdir(parents=True, exist_ok=True)
        index = selected.index(run.plan["id"], run.prepared)
        session.save_json(out / "index.json", index)
        if tickets and run.prepared.inputs.data.get("confirm"):
            problem = run.db.claim(
                run.prepared.inputs.digest,
                run.plan["id"],
                run.prepared.built["with"].target_digest,
            )
            if problem:
                raise ValueError(problem)
        ready = True
    finally:
        if not ready:
            for ticket in tickets:
                run.db.settle(ticket, Decimal(0))
    try:
        cases_ok = run.execute(cases, tickets[: len(cases)], jobs)
        print("Cases done" if cases_ok else "Cases done (incomplete)", flush=True)
        routing_ok = run.execute(routing, tickets[len(cases) :], jobs)
    finally:
        index["spent"] = str(run.db.status(run.plan["id"])["settled"])
        session.save_json(out / "index.json", index)
    return int(not (cases_ok and routing_ok))


def cmd_report(args) -> int:
    report.build(args.out)
    path = args.out / "report.md"
    print(path)
    with path.open(encoding="utf-8") as handle:
        print(handle.readline().rstrip())
    return 0


def cmd_freeze(args) -> int:
    repo = repository()
    path = Path(args.target).resolve().relative_to(repo)
    print(Ledger(args.ledger).freeze(str(path), arms.target_digest(repo, str(path))))
    return 0


def cmd_register(args) -> int:
    path = args.suite.resolve()
    if not suite.load(path).get("confirm"):
        msg = "register requires a suite with confirm: true"
        raise ValueError(msg)
    Ledger(args.ledger).register(suite.digest(path), args.freeze)
    print(f"registered: {path}")
    return 0


def cmd_ledger(args) -> int:
    db = Ledger(args.ledger)
    plans = [db.plan(args.plan)] if args.plan else db.plans()
    print(
        json.dumps(
            [{**plan, "status": db.status(plan["id"])} for plan in plans],
            default=str,
            indent=2,
        )
    )
    return 0


def cmd_rules(args) -> int:
    data = json.loads(args.cases.read_text(encoding="utf-8"))
    cases = data.get("rule_cases") if isinstance(data, dict) else None
    if (
        not isinstance(cases, list)
        or not cases
        or not all(isinstance(case, dict) for case in cases)
    ):
        msg = "--cases needs a JSON object with a nonempty rule_cases list of objects"
        raise ValueError(msg)
    return rulecases.run(args.rule, cases)


def _amount(value: str) -> Decimal:
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        msg = "must be a finite nonnegative USD amount"
        raise argparse.ArgumentTypeError(msg) from error
    if not amount.is_finite() or amount < 0:
        msg = "must be a finite nonnegative USD amount"
        raise argparse.ArgumentTypeError(msg)
    return amount


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        msg = "must be a positive integer"
        raise argparse.ArgumentTypeError(msg)
    return number


def _shared(parser, *, plan=False):
    parser.add_argument("--suite", type=Path, required=True)
    parser.add_argument(
        "--agent-dir",
        type=Path,
        help="trial guidance source; does not change gateway credentials",
    )
    parser.add_argument("--model", required=plan)
    parser.add_argument("--arm", action="append", required=plan)


def _cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check, plan, run, reports, freeze, register, ledger, rules = (
        commands.add_parser(name)
        for name in (
            "check",
            "plan",
            "run",
            "report",
            "freeze",
            "register",
            "ledger",
            "rules",
        )
    )
    for sub, handler in zip(
        (check, plan, run, reports, freeze, register, ledger, rules),
        (
            cmd_check,
            cmd_plan,
            cmd_run,
            cmd_report,
            cmd_freeze,
            cmd_register,
            cmd_ledger,
            cmd_rules,
        ),
        strict=True,
    ):
        sub.set_defaults(handler=handler)
        sub.add_argument("--ledger", type=Path)
    _shared(check)
    _shared(plan, plan=True)
    plan.add_argument("--reps", type=_positive, required=True)
    plan.add_argument("--cap", type=_amount, required=True)
    plan.add_argument("--budget", type=_amount, required=True)
    plan.add_argument("--receipt")
    plan.add_argument("--answer")
    run.add_argument("--plan", required=True)
    run.add_argument("--out", type=Path, required=True)
    for selection in ("--case", "--query", "--arm"):
        run.add_argument(selection, action="append")
    run.add_argument("--reps", type=_positive)
    run.add_argument("--jobs", type=_positive, default=4)
    reports.add_argument("out", type=Path)
    freeze.add_argument("--target", required=True)
    register.add_argument("--suite", type=Path, required=True)
    register.add_argument("--freeze", required=True)
    ledger.add_argument("--plan")
    rules.add_argument("--rule", type=Path, required=True)
    rules.add_argument("--cases", type=Path, required=True)
    return parser


def main() -> int:
    args = _cli().parse_args()
    try:
        return args.handler(args)
    except (
        OSError,
        ValueError,
        RuntimeError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as error:
        print(f"{args.command}: {error}")
        return 1
    except KeyError as error:
        print(f"{args.command}: missing plan or field {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
