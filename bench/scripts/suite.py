"""Validate suite inputs and fingerprint the exact materialized trees."""

import hashlib
import json
import math
import os
import re
import stat
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

import interaction

if TYPE_CHECKING:
    from collections.abc import Callable

_KINDS = ("target", "adjacent", "ordinary", "critical", "control", "stop", "proceed")
_SOURCES = ("local", "external")
_PROBE_FIELDS = {"id", "query", "should_load", "fixture", "source", "origin", "author"}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _path(value):
    if not _text(value) or "\0" in value:
        return False
    path = Path(value)
    return not path.is_absolute() and ".." not in path.parts


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _identifier(value):
    return (
        _text(value)
        and value not in (".", "..")
        and not any(c in value for c in "/\\\0\r\n")
    )


class _Fields:
    def __init__(self, errors, data, prefix=""):
        self.errors = errors
        self.data = data
        self.prefix = prefix

    def check(self, key, predicate, expected, *, optional=False):
        if (key in self.data or not optional) and not predicate(self.data.get(key)):
            self.errors.append(f"{self.prefix}{key} must be {expected}")

    def texts(self, key, *, optional=False):
        if optional and key not in self.data:
            return
        values = self.data.get(key)
        if not isinstance(values, list):
            self.errors.append(f"{self.prefix}{key} must be a list of strings")
            return
        for i, value in enumerate(values):
            if not _text(value):
                self.errors.append(f"{self.prefix}{key}[{i}] must be a nonempty string")


def _objects(errors, value, label):
    if not isinstance(value, list):
        errors.append(f"{label} must be a list")
        return
    for index, item in enumerate(value):
        prefix = f"{label}[{index}]"
        if isinstance(item, dict):
            yield prefix, item
        else:
            errors.append(f"{prefix} must be an object")


def _identity(fields, ids):
    fields.check("id", _identifier, "a nonempty path component")
    item_id = fields.data.get("id")
    if _identifier(item_id):
        if item_id in ids:
            fields.errors.append(f"{fields.prefix}id is a duplicate: {item_id!r}")
        ids.add(item_id)
    if not fields.data.keys() & {"source", "origin", "author"}:
        return
    fields.check("source", lambda source: source in _SOURCES, "local or external")
    fields.check("origin", _text, "a nonempty string")
    author = fields.data.get("author")
    if isinstance(author, dict):
        author_fields = _Fields(fields.errors, author, f"{fields.prefix}author.")
        for part in ("agent", "model"):
            author_fields.check(part, _text, "a nonempty string")
    else:
        fields.errors.append(
            f"{fields.prefix}author must be an object with agent and model"
        )


def _artifact(errors, artifact, prefix, answer_required):
    if not isinstance(artifact, dict):
        errors.append(f"{prefix} must be an object")
        return
    fields = _Fields(errors, artifact, f"{prefix}.")
    for field in ("overlay", "session"):
        fields.check(
            field,
            lambda v: v is None or _path(v),
            "a suite-relative path or null",
            optional=True,
        )
    if answer_required:
        fields.check("answer", lambda v: isinstance(v, str), "a string")
    else:
        fields.check(
            "answer",
            lambda v: v is None or isinstance(v, str),
            "a string or null",
            optional=True,
        )


def _names(errors, values, label):
    names = set()
    for value in values:
        if _text(value):
            if value in names:
                errors.append(f"{label}: duplicate {value!r}")
            names.add(value)
    return names


def _request_evidence(errors, case, prefix, criteria):
    if "request_evidence" not in case:
        return
    reasons = case["request_evidence"]
    label = f"{prefix}request_evidence"
    if not isinstance(reasons, dict):
        errors.append(f"{label} must map criteria to user requirements")
        return
    for name in sorted(criteria):
        if not _text(reasons.get(name)):
            errors.append(f"{label}: missing justification for {name!r}")
    if extra := reasons.keys() - criteria:
        errors.append(f"{label}: unknown criteria {sorted(extra)}")


def _positive(errors, artifact, label, *, answers, unchanged):
    _artifact(errors, artifact, label, answers)
    if not isinstance(artifact, dict):
        return
    for key in ("fails", "fails_expectations"):
        if key in artifact:
            errors.append(f"{label}.{key} is only valid on wrong proofs")
    if unchanged and artifact.get("overlay"):
        errors.append(f"{label}.overlay is incompatible with unchanged")
    if (
        answers
        and isinstance(artifact.get("answer"), str)
        and not _text(artifact["answer"])
    ):
        errors.append(f"{label}.answer cannot be empty on a positive proof")


def _failures(errors, artifact, label, key, criteria):
    if key not in artifact:
        return criteria
    _Fields(errors, artifact, f"{label}.").texts(key)
    values = artifact[key]
    if not isinstance(values, list):
        return set()
    names = _names(errors, values, f"{label}.{key}")
    if extra := names - criteria:
        errors.append(f"{label}.{key}: unknown criteria {sorted(extra)}")
    return names


def _legacy_proofs(errors, case, prefix, _rules):
    # Existing freezes used a single positive and unlabeled wrong answers.
    answers = isinstance(case.get("expectations"), list) and bool(case["expectations"])
    required = answers or (
        isinstance(case.get("checks"), list) and bool(case["checks"])
    )
    if required or "reference" in case:
        _artifact(errors, case.get("reference"), f"{prefix}reference", answers)
    if required or "wrong" in case:
        wrong = case.get("wrong")
        if required and wrong == []:
            errors.append(
                f"{prefix}wrong must include at least one plausible wrong result"
            )
        for label, artifact in _objects(errors, wrong, f"{prefix}wrong"):
            _artifact(errors, artifact, label, answers)
            _Fields(errors, artifact, f"{label}.").texts("fails", optional=True)


def _proof_branch(errors, artifact, label, rules):
    if not isinstance(artifact, dict) or "delivered" not in artifact:
        return ()
    indices = artifact["delivered"]
    if not isinstance(indices, list):
        errors.append(f"{label}.delivered must be a list of 1-based rule indices")
        return ()
    script = interaction.Script(rules)
    for index in indices:
        if type(index) is not int or index not in script.remaining:
            errors.append(f"{label}.delivered: unavailable rule {index!r}")
            return ()
        script.reply(index)
    return tuple(indices)


def _answer_coverage(errors, prefix, answers, positives, negatives):
    for branch in sorted(negatives.keys() - positives):
        errors.append(f"{prefix}no positive proof for delivered {list(branch)}")
    for branch in sorted(positives):
        if uncovered := answers - negatives[branch]:
            errors.append(
                f"{prefix}wrong: no negative proof for {sorted(uncovered)} "
                f"with delivered {list(branch)}"
            )


def _proofs(errors, case, prefix, rules):
    checks = _names(
        errors,
        (item.get("name") for item in _dicts(case.get("checks"))),
        f"{prefix}checks",
    )
    texts = case.get("expectations", [])
    answers = _names(
        errors, texts if isinstance(texts, list) else [], f"{prefix}expectations"
    )
    _request_evidence(errors, case, prefix, checks | answers)
    unchanged = case.get("unchanged", False)
    if not isinstance(unchanged, bool) or (unchanged and not (answers and checks)):
        errors.append(
            f"{prefix}unchanged must be boolean and requires checks and expectations when true"
        )
    positives = set()

    def positive(label, artifact):
        _positive(errors, artifact, label, answers=answers, unchanged=unchanged)
        positives.add(_proof_branch(errors, artifact, label, rules))

    if checks or answers or "reference" in case:
        positive(f"{prefix}reference", case.get("reference"))
    for label, artifact in _objects(
        errors, case.get("alternatives", []), f"{prefix}alternatives"
    ):
        positive(label, artifact)

    if not (checks or answers or "wrong" in case):
        return
    wrong = case.get("wrong")
    if wrong == []:
        errors.append(f"{prefix}wrong must include at least one plausible wrong result")
    negatives = defaultdict(set)
    for label, artifact in _objects(errors, wrong, f"{prefix}wrong"):
        _artifact(errors, artifact, label, answers)
        failed = _failures(errors, artifact, label, "fails", checks)
        rejected = _failures(errors, artifact, label, "fails_expectations", answers)
        branch = _proof_branch(errors, artifact, label, rules)
        negatives[branch].update(rejected)
        # Checks-only suites use [] for an unnamed scripted rejection.
        if answers and not failed and not rejected:
            errors.append(f"{label}: wrong result identifies no failure")
    if answers:
        _answer_coverage(errors, prefix, answers, positives, negatives)


def _decision(errors, case, prefix):
    if "decision" not in case:
        return
    decision = case["decision"]
    if not isinstance(decision, dict):
        errors.append(f"{prefix}decision must be an object")
        return
    _Fields(errors, decision, f"{prefix}decision.").texts("tools", optional=True)
    match = decision.get("match")
    if match is not None:
        if not _text(match):
            errors.append(
                f"{prefix}decision.match must be a regular expression or null"
            )
            return
        try:
            re.compile(match)
        except re.PatternError as exc:
            errors.append(
                f"{prefix}decision.match is not a valid regular expression: {exc}"
            )


def _duration(value):
    return _text(value) and re.fullmatch(r"[1-9][0-9]*(?:s|m|h)", value) is not None


def _case(errors, case, label, ids, validate_proofs):
    prefix = f"{label}."
    fields = _Fields(errors, case, prefix)
    _identity(fields, ids)
    fields.check("family", _text, "a nonempty string")
    fields.check("kind", lambda kind: kind in _KINDS, "one of " + ", ".join(_KINDS))
    fields.check("prompt", _text, "a nonempty string")
    fields.check("capability", _text, "a nonempty string", optional=True)
    fields.check(
        "required_workers",
        lambda v: (
            isinstance(v, dict)
            and bool(v)
            and v.keys() <= {"baseline", "candidate"}
            and all(type(n) is int and n > 0 for n in v.values())
        ),
        "positive integer role counts by arm",
        optional=True,
    )
    if "incident" in case:
        incident = case["incident"]
        if not isinstance(incident, dict):
            errors.append(f"{prefix}incident must be an object")
        else:
            context = _Fields(errors, incident, f"{prefix}incident.")
            for key in ("conditions", "observed", "signal", "exception"):
                context.check(key, _text, "a nonempty string")
            context.check("intervention", _text, "a nonempty string", optional=True)
        if not _text(case.get("origin")):
            errors.append(f"{prefix}incident requires origin and author provenance")
    fields.check("fixture", _path, "a suite-relative path", optional=True)
    fields.check("setup", _text, "a nonempty command", optional=True)
    fields.check("max_time", _duration, "a positive duration (e.g. 20m)", optional=True)
    for key in ("prior_prompts", "expectations"):
        fields.texts(key, optional=True)
    rules = case.get("interaction", ())
    if "interaction" in case and (
        problems := interaction.problems(rules, f"{prefix}interaction")
    ):
        errors.extend(problems)
        rules = ()
    _decision(errors, case, prefix)
    for check_label, check in _objects(
        errors, case.get("checks", []), f"{prefix}checks"
    ):
        check_fields = _Fields(errors, check, f"{check_label}.")
        for field in ("name", "run"):
            check_fields.check(field, _text, "a nonempty string")
        check_fields.check(
            "timeout",
            lambda n: _number(n) and n > 0,
            "a positive number of seconds",
            optional=True,
        )
    if not case.get("checks") and not case.get("expectations"):
        errors.append(f"{label} needs at least one check or expectation")
    validate_proofs(errors, case, prefix, rules)


def _probes(skill, queries, errors):
    named = (
        re.compile(rf"(?<![\w-]){re.escape(skill)}(?![\w-])", re.IGNORECASE)
        if _text(skill)
        else None
    )
    expected = set()
    ids = set()
    for label, query in _objects(errors, queries, "routing"):
        fields = _Fields(errors, query, f"{label}.")
        _identity(fields, ids)
        fields.check("query", _text, "a nonempty string")
        fields.check("fixture", _path, "a suite-relative path", optional=True)
        if isinstance(query.get("should_load"), bool):
            expected.add(query["should_load"])
        else:
            errors.append(f"{label}.should_load must be a boolean")
        if extra := query.keys() - _PROBE_FIELDS:
            errors.append(f"{label}: unknown routing probe fields: {sorted(extra)}")
        if named and _text(query.get("query")) and named.search(query["query"]):
            errors.append(f"{label}: keep the target skill unnamed in routing probes")
    if expected != {True, False}:
        errors.append("routing needs positives and near misses")


def routing_contract_problems(skill, contract):
    """Selection rules which can be validated before any probes exist."""
    errors = []
    routing = contract.get("routing")
    if not _text(skill):
        if "routing" in contract:
            errors.append("routing requires a skill name")
    elif isinstance(routing, dict):
        limits = _Fields(errors, routing, "contract.routing.")
        for key in ("max_miss_rate", "max_false_load_rate"):
            limits.check(key, lambda n: _number(n) and 0 <= n <= 1, "a rate in [0, 1]")
    elif routing not in ("manual", "removal"):
        errors.append("contract.routing must be manual, removal or rate limits")
    return errors


def routing_problems(skill, contract, cases, queries):
    """Apply the same selection requirements before launch and offline scoring."""
    errors = routing_contract_problems(skill, contract)
    routing = contract.get("routing")
    if queries != [] or isinstance(routing, dict):
        _probes(skill, queries, errors)
    if not _text(skill):
        if queries != [] and "routing" not in contract:
            errors.append("routing requires a skill name")
    elif routing in ("manual", "removal") and queries != []:
        errors.append("manual use and removal cannot include routing probes")
    elif routing == "manual":
        request = re.compile(rf"(?:skill://|/skill:){re.escape(skill)}(?![\w-])")
        targets = (c.get("prompt") for c in cases if c.get("kind") == "target")
        if not all(_text(p) and request.search(p) for p in targets):
            errors.append(f"manual targets must explicitly request skill://{skill}")
    return errors


def _inference(fields, kinds, *, confirm):
    contract = fields.data
    errors = fields.errors
    fields.check(
        "calibration", lambda v: isinstance(v, bool), "a boolean", optional=True
    )
    fields.check(
        "diagnostic",
        lambda v: v in ("forced", "disabled"),
        "forced or disabled",
        optional=True,
    )
    fields.check(
        "bound",
        lambda v: v in ("chernoff", "bernstein"),
        "chernoff or bernstein",
        optional=True,
    )
    fields.check(
        "confirmation_budget_usd",
        lambda n: _number(n) and n > 0,
        "a positive number",
        optional=True,
    )
    if confirm and "confirmation_budget_usd" in contract:
        errors.append("contract.confirmation_budget_usd is only for development")
    if contract.get("calibration") or contract.get("diagnostic"):
        if confirm or "pilot" in contract:
            errors.append("calibration and diagnostic runs cannot confirm or pilot")
        if contract.get("calibration") and contract.get("diagnostic"):
            errors.append("choose calibration or diagnostic, not both")
    if "usage_weights" in contract:
        samples = kinds & {"target", "adjacent", "ordinary"}
        weights = contract["usage_weights"]
        if not (
            isinstance(weights, dict)
            and weights.keys() == samples
            and all(_number(w) and 0 < w <= 1 for w in weights.values())
            and math.isclose(sum(weights.values()), 1, rel_tol=1e-12)
        ):
            errors.append(
                "contract.usage_weights must cover exactly the sampled strata "
                "with positive weights summing to one"
            )


def contract_problems(contract, kinds, *, confirm):
    """Validate a decision contract against planned or materialized strata."""
    if not isinstance(contract, dict):
        return ["contract must be an object"]
    errors = []
    kinds = set(kinds)
    if extra := kinds.difference(_KINDS):
        errors.append(f"unknown case kinds: {sorted(extra)}")
    fields = _Fields(errors, contract, "contract.")
    _inference(fields, kinds, confirm=confirm)
    fields.check("pilot", _text, "a rollback condition", optional=True)
    if confirm and "pilot" in contract:
        errors.append("pilot is only for development")
    fields.check("behavior", _text, "a nonempty string")
    fields.check(
        "cost_metric",
        lambda v: v in ("usd", "tokens", "seconds"),
        "usd, tokens or seconds",
        optional=True,
    )
    fields.check(
        "min_effect", lambda n: _number(n) and 0 <= n <= 1, "a number from 0 to 1"
    )
    fields.check("max_cost_ratio", lambda n: _number(n) and n > 0, "a positive number")
    fields.check(
        "goal",
        lambda v: v in ("quality", "efficiency"),
        "quality or efficiency",
        optional=True,
    )
    if contract.get("goal") == "efficiency":
        fields.check(
            "max_cost_ratio",
            lambda n: _number(n) and n < 1,
            "below 1 for efficiency",
        )
        fields.check("min_effect", lambda n: n == 0, "zero for efficiency")
    fields.check(
        "max_quality_loss",
        lambda n: _number(n) and 0 < n <= 1,
        "a number in (0, 1]",
        optional=contract.get("goal") != "efficiency",
    )
    return errors


def _schema(data, validate_proofs):
    if not isinstance(data, dict):
        return ["suite must be an object"]
    errors = []
    fields = _Fields(errors, data)
    fields.check(
        "skill",
        lambda s: _text(s) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", s),
        "a skill name",
        optional=True,
    )
    if extra := data.keys() - {
        "skill",
        "contract",
        "cases",
        "routing",
        "confirm",
        "rule_cases",
    }:
        errors.append(f"unknown suite fields: {sorted(extra)}")
    fields.check("confirm", lambda v: isinstance(v, bool), "a boolean", optional=True)
    contract = data.get("contract")
    kinds = (c["kind"] for c in _dicts(data.get("cases")) if c.get("kind") in _KINDS)
    errors.extend(
        contract_problems(contract, kinds, confirm=data.get("confirm", False))
    )
    if isinstance(contract, dict):
        errors.extend(
            routing_problems(
                data.get("skill"),
                contract,
                _dicts(data.get("cases")),
                data.get("routing", []),
            )
        )
    calibration = isinstance(contract, dict) and contract.get("calibration")
    ids = set()
    for label, case in _objects(errors, data.get("cases"), "cases"):
        _case(errors, case, label, ids, validate_proofs)
        workers = case.get("required_workers")
        if (
            calibration
            and isinstance(workers, dict)
            and workers.get("baseline") != workers.get("candidate")
        ):
            errors.append(f"{label}.required_workers must match for calibration")
    for label, rule in _objects(errors, data.get("rule_cases", []), "rule_cases"):
        rule_fields = _Fields(errors, rule, f"{label}.")
        rule_fields.check("snippet", lambda v: isinstance(v, str), "a string")
        rule_fields.check("source", _text, "a nonempty string")
        rule_fields.check("fires", lambda v: isinstance(v, bool), "a boolean")
        rule_fields.check("tool", _text, "a nonempty string", optional=True)
        rule_fields.check("path", _path, "a fixture-relative path", optional=True)
    return errors


def _dicts(value):
    return (
        (item for item in value if isinstance(item, dict))
        if isinstance(value, list)
        else iter(())
    )


def _families(data, errors):
    kinds = defaultdict(set)
    for case in _dicts(data.get("cases")):
        if _text(case.get("family")) and _text(case.get("kind")):
            kinds[case["family"]].add(case["kind"])
    if not any("target" in values for values in kinds.values()):
        errors.append("suite needs at least one target case")
    if not any(values & {"ordinary", "control"} for values in kinds.values()):
        errors.append("suite needs at least one control or ordinary case")
    for family, values in kinds.items():
        if "stop" in values and "proceed" not in values:
            errors.append(
                f"stop family {family!r} needs a proceed case in the same family"
            )


def problems(data: dict, *, legacy: bool = False) -> list[str]:
    errors = _schema(data, _legacy_proofs if legacy else _proofs)
    if not isinstance(data, dict):
        return errors
    _families(data, errors)
    if data.get("confirm"):
        for item in (*_dicts(data.get("cases")), *_dicts(data.get("routing"))):
            if "incident" in item:
                errors.append(f"{item.get('id')}: development incident in confirmation")
            if not all(item.get(k) for k in ("author", "source", "origin")):
                errors.append(
                    f"{item.get('id')}: confirmation requires independent author, source and origin"
                )
    return errors


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        msg = f"{path}: {exc}"
        raise SystemExit(msg) from exc


def load(path: Path, *, legacy: bool = False) -> dict:
    data = _read(path)
    if errors := problems(data, legacy=legacy):
        raise SystemExit("\n".join(f"{path}: {error}" for error in errors))
    return data


def is_confirm(path: Path) -> bool:
    data = _read(path)
    return isinstance(data, dict) and data.get("confirm") is True


def _skip_nothing(_path):
    return False


def tree_digest(root: Path, skip: Callable[[Path], bool] = _skip_nothing) -> str:
    """Hash path, mode, and content with skip applied to paths relative to root."""
    digest = hashlib.sha256()

    def visit(path, relative):
        mode = path.lstat().st_mode
        digest.update(os.fsencode(relative))
        digest.update(b"\0")
        digest.update(mode.to_bytes(4, "big"))
        if stat.S_ISLNK(mode):
            digest.update(os.fsencode(path.readlink()))
            digest.update(b"\0")
        elif stat.S_ISDIR(mode):
            for child in sorted(path.iterdir()):
                child_relative = relative / child.name
                if not skip(child_relative):
                    visit(child, child_relative)
        elif stat.S_ISREG(mode):
            with path.open("rb") as handle:
                digest.update(hashlib.file_digest(handle, "sha256").digest())
        else:
            msg = f"cannot fingerprint special file {path}"
            raise ValueError(msg)

    visit(root, Path())
    return digest.hexdigest()


def digest(path: Path) -> str:
    root = path.parent
    if is_confirm(path):
        return tree_digest(root)
    return tree_digest(
        root,
        skip=lambda p: (
            len(p.parts) == 1
            and p.name.startswith("confirm-")
            and (root / p).is_dir(follow_symlinks=False)
        ),
    )
