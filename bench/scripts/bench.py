#!/usr/bin/env python3
"""Compare two isolated OMP profiles on the same independent cases."""

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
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
import stats
import suite
from ledger import Ledger, session_ceiling


def _snapshot(path, root, digest, *, dev):
    target = root / "suite" / path.name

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
    return target


def _pairs(index, seed):
    for group, items in [
        ("runs", index["cases"].values()),
        ("probes", index["routing"]),
    ]:
        for i, item in enumerate(items):
            probe = group == "probes"
            case = {**item, "prompt": item["query"]} if probe else item
            for rep in range(1, index["reps"] + 1):
                if seed is None:
                    yield "", (i + rep) % 2, group, case, rep
                else:
                    # Independent bits for pair position and first arm, stable
                    # across Python versions and unrelated random draws.
                    key = profiles.fingerprint([seed, group, item["id"], rep])
                    yield key[1:], key[0] < "8", group, case, rep


def schedule(index, out):
    """Reconstruct paired submission order from a run index."""
    seed = None if index.get("legacy_freeze") else index.get("seed")
    pairs = _pairs(index, seed)
    if seed is not None:
        pairs = sorted(pairs)
    for _, baseline_first, group, case, rep in pairs:
        order = (
            ("baseline", "candidate") if baseline_first else ("candidate", "baseline")
        )
        for name in order:
            path = out / group / case["id"] / f"{name}-{rep}"
            yield session.Job(case, name, rep, path, read_only=group == "probes")


def _prove(data, pair, folder, *, legacy):
    errors = []
    for name, built in pair.items():
        for case in data["cases"]:
            errors.extend(
                f"{name}: {problem}"
                for problem in session.prove(case, folder, built, legacy=legacy)
            )
    if errors:
        raise ValueError("\n".join(errors))
    scripted = sum(bool(case.get("checks")) for case in data["cases"])
    print(
        f"Inspection: {scripted}/{len(data['cases'])} cases with scripted checks verified on proof states; no agent outcomes measured."
    )


def dispatchable_roles(tools, roles):
    # The task schema accepts arbitrary strings; its runtime description
    # lists the agents actually loaded and their configured selectors.
    lines = next(
        (t["description"].splitlines() for t in tools if t["name"] == "task"), []
    )
    return {
        role: model
        for role, model in roles.items()
        if any(
            line.startswith(f"- `{role}` (configured models: `@{role}`")
            for line in lines
        )
    }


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
    roles = session.configured_roles(current)
    models = sorted({model, *roles.values()})
    if missing := [key for key in models if not broker.priced(key)]:
        msg = f"no gateway price for {missing}; use a profile with only the required roles"
        raise ValueError(msg)
    tools = session.probe_state(current, model, broker, models)
    if routing:
        session.probe_state(prepare("probe", probe=True), model, broker, models)
    return models, dispatchable_roles(tools, roles)


@dataclass
class Batch:
    index: dict
    pair: dict
    folder: Path
    broker: gateway.Gateway
    out: Path
    db: Ledger

    def execute(self, receipt, concurrency):
        jobs = list(schedule(self.index, self.out))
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
            digest = self.index["freeze_digest"]
            if problem := self.db.claim(self.index["suite_digest"], plan, digest):
                self.db.recover(plan)
                raise ValueError(problem)

        def run(job, ticket):
            if not self.db.start(ticket):
                return False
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
        pool = ThreadPoolExecutor(max_workers=concurrency)
        try:
            outcomes = list(pool.map(run, jobs, tickets))
        finally:
            self.db.recover(plan)
            pool.shutdown(cancel_futures=True)
        _report(self.out)
        return int(not all(outcomes))


def _report(out):
    data = report.build(out)
    print(f"{out / 'report.md'}: {data['recommendation']} ({data['split']})")
    print(
        f"Quality criterion: {data['quality']}; safeguards: {data['safeguards']}; "
        f"selection: {data['selection']}; cost limit: {data['cost']}"
    )
    for reason in data["reasons"]:
        print(reason)


def _confirmation_authors(data):
    if not data.get("confirm"):
        return set()
    return {
        session.model_id(item["author"]["model"]).split("/", 1)[-1]
        for items in (data["cases"], data.get("routing", []))
        for item in items
    }


def _version():
    return subprocess.run(
        ["omp", "--version"], text=True, capture_output=True, check=True, timeout=15
    ).stdout.strip()


def _settings(args, root, data, pair, broker):
    model = args.model
    if (
        "/" not in model
        or not all(model.split("/", 1))
        or model != session.model_id(model)
    ):
        msg = "specify an exact provider/model"
        raise ValueError(msg)
    routing = data.get("routing", [])
    authors = _confirmation_authors(data)
    if model.split("/", 1)[-1] in authors:
        msg = "confirmation author must differ from the trial model"
        raise ValueError(msg)
    models, roles = {}, {}
    for name, built in pair.items():
        models[name], roles[name] = _preflight(
            root / name, built, model, broker, routing
        )
        print(f"{name} proposed roles: {json.dumps(roles[name], sort_keys=True)}")
        if authors and any(
            m.split("/", 1)[-1] in authors for m in models[name] if m != model
        ):
            msg = "confirmation author must differ from worker models"
            raise ValueError(msg)
        for case in data.get("cases", ()):
            if case.get("required_workers", {}).get(name, 0) > len(roles[name]):
                msg = f"{case['id']}: insufficient dispatchable roles in {name}; check task tool, agents and modelRoles"
                raise ValueError(msg)
    return {
        "index_version": report.INDEX_VERSION,
        "model": model,
        "models": models,
        "roles": roles,
        "omp_version": _version(),
        "directories": {n: profiles.directories(p) for n, p in pair.items()},
        "profiles": {n: p.manifest() for n, p in pair.items()},
        "installed": {n: p.installed for n, p in pair.items()},
        "unit": {"name": data["skill"], "kind": "skill"}
        if data.get("skill")
        else {"name": "profile", "kind": "profile"},
        "seed": args.seed,
        "stopping_rule": "one fixed batch; no interim decisions",
        "statistical_method": data["contract"].get("bound", "chernoff"),
        "reps": args.reps,
        "cap": str(args.cap),
        "budget": str(args.budget),
        "jobs": args.jobs,
        "engine": suite.tree_digest(
            Path(__file__).parent, skip=lambda p: p.name == "__pycache__"
        ),
    }


def _experiment(settings, design):
    return {
        **settings,
        "profiles": {
            name: profiles.fingerprint(manifest)
            for name, manifest in settings["profiles"].items()
        },
        "design": design,
    }


def _sizes(values):
    return len(values) if all(n == 1 for n in values) else sorted(values)


def _design(data):
    families = defaultdict(Counter)
    for case in data["cases"]:
        families[case["kind"]][case["family"]] += 1
    design = {
        "contract": data["contract"],
        "families": {k: _sizes(v.values()) for k, v in families.items()},
    }
    if data.get("skill"):
        design["skill"] = data["skill"]
    if data.get("routing"):
        positive = sum(p["should_load"] for p in data["routing"])
        design["routing"] = {
            "positive": positive,
            "negative": len(data["routing"]) - positive,
        }
    return design


def _holdout(data):
    # A tree can contain multiple suite manifests. Bind the selected panel
    # independently of the tree hash and reject reformatting as fresh cases.
    return profiles.fingerprint(
        [{item["id"]: item for item in data.get(k, ())} for k in ("cases", "routing")]
    )


def _validate_contract(design):
    contract = design.get("contract")
    if errors := suite.contract_problems(contract, design["families"], confirm=True):
        raise ValueError("\n".join(errors))
    if dev := contract.keys() & {"calibration", "diagnostic"}:
        msg = f"development options cannot be frozen: {sorted(dev)}"
        raise ValueError(msg)
    skill = design.get("skill")
    if "skill" in design and (
        not isinstance(skill, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", skill)
    ):
        msg = "design.skill must be a skill name"
        raise ValueError(msg)
    if errors := suite.routing_contract_problems(skill, contract):
        raise ValueError("\n".join(errors))


def _read_design(path):
    design = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(design, dict) or design.keys() - {
        "contract",
        "families",
        "skill",
        "routing",
    }:
        msg = "design requires contract and families, optionally skill and routing"
        raise ValueError(msg)
    families = design.get("families")
    if (
        not isinstance(families, dict)
        or "target" not in families
        or not families.keys() & {"control", "ordinary"}
    ):
        msg = "design.families requires target and control or ordinary"
        raise ValueError(msg)
    _validate_contract(design)
    contract = design["contract"]
    count = 0
    for kind, sizes in families.items():
        if type(sizes) is int and sizes > 0:
            count += sizes
        elif (
            isinstance(sizes, list)
            and sizes
            and all(type(n) is int and n > 0 for n in sizes)
        ):
            families[kind] = _sizes(sizes)
            count += sum(sizes)
        else:
            msg = f"design.families.{kind} requires a positive family count or list of family sizes"
            raise ValueError(msg)
    if "routing" in design and not isinstance(contract.get("routing"), dict):
        msg = "design.routing requires automatic routing limits"
        raise ValueError(msg)
    if isinstance(contract.get("routing"), dict):
        routing = design.get("routing")
        if (
            not isinstance(routing, dict)
            or routing.keys() != {"positive", "negative"}
            or not all(type(n) is int and n > 0 for n in routing.values())
        ):
            msg = "design.routing requires positive and negative probe counts"
            raise ValueError(msg)
        count += sum(routing.values())
    return design, count


def _feasibility(design, *, confirm):
    contract = design["contract"]
    counts = {
        kind: len(sizes) if isinstance(sizes, list) else sizes
        for kind, sizes in design["families"].items()
    }
    parts = len(contract.get("usage_weights", {})) or 1
    for kind in ("ordinary", "adjacent"):
        if kind in counts and not stats.collateral_feasible(
            contract, counts[kind], parts
        ):
            message = f"Confirmation unreachable: too few {kind} families."
            if confirm:
                raise ValueError(message)
            return message
    if "usage_weights" in contract:
        if stats.workload_feasible(contract, counts):
            return (
                "Weighted quality bound attainable at all wins. Not a power estimate."
            )
        message = "Confirmation unreachable even if every weighted family improves."
    else:
        count = counts["target"]
        required = stats.required_gain(contract, count)
        if required is not None:
            return (
                f"{count} target families: minimum observed mean change ≈ {required:+.2%} "
                "for the quality bound (optimistic zero variance). Not a power estimate."
            )
        message = (
            f"Confirmation unreachable with {count} target families even if every "
            "pair improves. Repetitions cannot add independent families."
        )
    if confirm:
        raise ValueError(message)
    return message


def _profiles(args, root, data, freeze=None):
    pair = profiles.pair(
        args.baseline,
        args.candidate,
        root / "profiles",
        data.get("skill"),
        calibration=data["contract"].get("calibration", False),
    )
    if freeze is not None:
        _check_profiles(pair, freeze)
    if data.get("skill"):
        removal = data["contract"]["routing"] == "removal"
        if removal == pair["candidate"].installed:
            msg = "contract.routing must be removal exactly when the candidate omits the skill"
            raise ValueError(msg)
    if problems := sandbox.selftest(root):
        raise ValueError("\n".join(problems))
    return pair


def _describe(*, pair=None, freeze=None):
    if freeze is not None and freeze.legacy:
        print("legacy freeze: candidate-only binding under the original rules")
    if pair is not None:
        print("Baseline -> candidate:", *profiles.difference(*pair.values()), sep="\n")


def _budget(args, items):
    count = 2 * args.reps * items
    total = session_ceiling(args.cap, count)
    if args.budget < total:
        msg = f"budget of USD {args.budget} cannot cover {count} sessions at USD {args.cap} (USD {total})"
        raise ValueError(msg)
    return count, total


def _freeze(args, root):
    design, items = _read_design(args.design)
    print(_feasibility(design, confirm=True))
    _budget(args, items)
    pair = _profiles(args, root, design)
    _describe(pair=pair)
    with gateway.Gateway(root / "gateway.sock", root / "gateway.log") as broker:
        settings = _settings(args, root, design, pair, broker)
    print(Ledger().freeze(str(args.candidate), _experiment(settings, design)))


def _legacy(data):
    if data["contract"].keys() & {
        "usage_weights",
        "bound",
        "calibration",
        "diagnostic",
    } or any(
        "interaction" in c or c["kind"] not in {"target", "control", "stop", "proceed"}
        for c in data["cases"]
    ):
        msg = "new confirmation rules require a fresh experiment freeze"
        raise ValueError(msg)


def _load_panel(target, freeze):
    data = suite.load(target, legacy=freeze is not None and freeze.legacy)
    design = _design(data)
    if freeze is None:
        if data.get("confirm"):
            msg = "suite changed during snapshot"
            raise ValueError(msg)
        return data, design, None
    if not data.get("confirm"):
        msg = "expected a confirmation suite"
        raise ValueError(msg)
    holdout = _holdout(data)
    if freeze.holdout is not None and freeze.holdout != holdout:
        msg = "confirmation panel is not registered"
        raise ValueError(msg)
    if freeze.legacy:
        _legacy(data)
    else:
        freeze.check_design(design)
        if _confirmation_authors(data) & {
            model.split("/", 1)[-1]
            for models in freeze.experiment["models"].values()
            for model in models
        }:
            msg = "confirmation author must differ from the frozen trial and worker models"
            raise ValueError(msg)
    return data, design, holdout


def _register(args, root):
    db = Ledger()
    freeze = db.available(args.freeze)
    path = args.suite.resolve()
    if not suite.is_confirm(path):
        msg = "register requires a confirmation suite"
        raise ValueError(msg)
    digest = suite.digest(path)
    target = _snapshot(path, root, digest, dev=False)
    _, design, holdout = _load_panel(target, freeze)
    feasibility = _feasibility(design, confirm=True)
    db.register(digest, args.freeze, design, holdout)
    _describe(freeze=freeze)
    print(feasibility)
    print(f"Registered {digest}")


def _lookup(db, args, digest):
    inspect = args.command == "inspect"
    freeze = db.registration(digest, inspect=inspect)
    if freeze:
        if inspect and args.freeze and args.freeze != freeze.id:
            msg = "confirmation already registered under another freeze"
            raise ValueError(msg)
        return freeze
    if inspect and args.freeze:
        return db.available(args.freeze)
    msg = "confirmation batch is not registered; inspection requires --freeze ID"
    raise ValueError(msg)


def _check_profiles(pair, freeze):
    if freeze.legacy:
        matches = profiles.fingerprint(pair["candidate"].manifest()) == freeze.digest
    else:
        matches = all(
            profiles.fingerprint(profile.manifest())
            == freeze.experiment["profiles"][arm]
            and profiles.directories(profile) == freeze.experiment["directories"][arm]
            for arm, profile in pair.items()
        )
    if not matches:
        msg = "confirmation profiles do not match the freeze"
        raise ValueError(msg)


def _identify(args):
    db = None
    if args.command == "inspect" and args.freeze is not None:
        db = Ledger()
        db.require_freeze(args.freeze)
    path = args.suite.resolve()
    if not suite.is_confirm(path):
        return path, suite.digest(path), None, None

    # Discover an existing registration by tree digest, without materializing
    # the holdout or revealing its fixture names before authorization.
    try:
        digest = suite.digest(path)
    except OSError, ValueError:
        msg = "cannot identify confirmation batch; check the suite and its fixtures"
        raise ValueError(msg) from None
    db = db or Ledger()
    return path, digest, db, _lookup(db, args, digest)


def _compare(args, root):
    path, digest, db, freeze = _identify(args)
    confirm = freeze is not None
    target = _snapshot(path, root, digest, dev=not confirm)
    folder = target.parent
    data, design, holdout = _load_panel(target, freeze)
    pair = _profiles(args, root, data, freeze)
    if confirm and not freeze.registered:
        db.inspect(digest, freeze.id, holdout)
    _describe(pair=pair, freeze=freeze)
    print(_feasibility(design, confirm=confirm))
    legacy = confirm and freeze.legacy
    _prove(data, pair, folder, legacy=legacy)
    if args.command == "inspect":
        return 0
    count, total = _budget(args, len(data["cases"]) + len(data.get("routing", [])))
    if args.out.exists() or args.out.is_symlink():
        msg = "--out must be a new directory"
        raise ValueError(msg)
    with gateway.Gateway(root / "gateway.sock", root / "gateway.log") as broker:
        index = _settings(args, root, data, pair, broker)
        if confirm:
            if not legacy and (
                profiles.fingerprint(_experiment(index, design)) != freeze.digest
            ):
                msg = "confirmation experiment does not match the freeze"
                raise ValueError(msg)
            index.update(freeze_id=freeze.id, freeze_digest=freeze.digest)
        index.update(
            legacy_freeze=legacy,
            cases={case["id"]: case for case in data["cases"]},
            routing=data.get("routing", []),
            contract=data["contract"],
            split="confirm" if confirm else "dev",
            suite_digest=digest,
            out=str(args.out.absolute()),
        )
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
        return Batch(
            index, pair, folder, broker, args.out, db if confirm else Ledger()
        ).execute(receipt, args.jobs)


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
    inspect = commands.add_parser(
        "inspect", help="check feasibility, profile differences and proofs offline"
    )
    inspect.add_argument("--freeze", help="required for unregistered confirmation")
    compare = commands.add_parser(
        "compare",
        help="preflight without inference; --approve RECEIPT launches the exact batch",
    )
    freeze = commands.add_parser(
        "freeze",
        help="pin the experiment before creating or reading confirmation cases",
    )
    freeze.add_argument("--design", type=Path, required=True)
    for sub in (inspect, compare, freeze):
        sub.add_argument("--baseline", type=Path, required=True)
        sub.add_argument("--candidate", type=Path, required=True)
    for sub in (inspect, compare):
        sub.add_argument("--suite", type=Path, required=True)
    for sub in (compare, freeze):
        sub.add_argument("--model", required=True)
        sub.add_argument("--reps", type=_positive, default=3)
        sub.add_argument("--jobs", type=_positive, default=2)
        sub.add_argument("--seed", type=int, default=0)
        sub.add_argument("--cap", type=_usd, required=True)
        sub.add_argument("--budget", type=_usd, required=True)
    compare.add_argument("--out", type=Path, required=True)
    compare.add_argument("--approve", metavar="RECEIPT")
    commands.add_parser("report", help="score an existing batch offline").add_argument(
        "out", type=Path
    )
    register = commands.add_parser(
        "register", help="bind a one-use confirmation suite to a freeze"
    )
    register.add_argument("suite", type=Path)
    register.add_argument("--freeze", required=True)
    commands.add_parser("recover", help="cancel unstarted sessions only").add_argument(
        "plan"
    )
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
        case "inspect" | "compare":
            return _compare(args, root)
        case "report":
            _report(args.out)
        case "freeze":
            _freeze(args, root)
        case "register":
            _register(args, root)
        case "recover":
            print(f"Cancelled {Ledger().recover(args.plan)} unstarted sessions")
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
