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

if TYPE_CHECKING:
    from collections.abc import Callable

_KINDS = ("target", "control", "stop", "proceed")
_SOURCES = ("local", "external")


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


def _proofs(errors, case, prefix):
    has_expectations = isinstance(case.get("expectations"), list) and bool(
        case["expectations"]
    )
    required = has_expectations or (
        isinstance(case.get("checks"), list) and bool(case["checks"])
    )
    if required or "reference" in case:
        _artifact(errors, case.get("reference"), f"{prefix}reference", has_expectations)
    if required or "wrong" in case:
        wrong = case.get("wrong")
        if required and wrong == []:
            errors.append(
                f"{prefix}wrong must include at least one plausible wrong result"
            )
        for label, artifact in _objects(errors, wrong, f"{prefix}wrong"):
            _artifact(errors, artifact, label, has_expectations)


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


def _case(errors, case, label, ids):
    prefix = f"{label}."
    fields = _Fields(errors, case, prefix)
    _identity(fields, ids)
    fields.check("family", _text, "a nonempty string")
    fields.check(
        "kind", lambda kind: kind in _KINDS, "target, control, stop, or proceed"
    )
    fields.check("prompt", _text, "a nonempty string")
    fields.check("fixture", _path, "a suite-relative path", optional=True)
    fields.check("setup", _text, "a nonempty command", optional=True)
    fields.check("max_time", _duration, "a positive duration (e.g. 20m)", optional=True)
    for key in ("prior_prompts", "expectations"):
        fields.texts(key, optional=True)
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
    _proofs(errors, case, prefix)


def _schema(data):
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
    if data.get("routing") and not data.get("skill"):
        errors.append("routing requires a skill name")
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
    if isinstance(contract, dict):
        contract_fields = _Fields(errors, contract, "contract.")
        contract_fields.check("behavior", _text, "a nonempty string")
        contract_fields.check(
            "min_effect", lambda n: _number(n) and 0 <= n <= 1, "a number from 0 to 1"
        )
        contract_fields.check(
            "max_cost_ratio", lambda n: _number(n) and n > 0, "a positive number"
        )
        contract_fields.check(
            "goal",
            lambda v: v in ("quality", "efficiency"),
            "quality or efficiency",
            optional=True,
        )
        if contract.get("goal") == "efficiency":
            contract_fields.check(
                "max_quality_loss",
                lambda n: _number(n) and 0 < n <= 1,
                "a number in (0, 1]",
            )
            contract_fields.check(
                "max_cost_ratio",
                lambda n: _number(n) and n < 1,
                "below 1 for efficiency",
            )
            contract_fields.check("min_effect", lambda n: n == 0, "zero for efficiency")
        elif "max_quality_loss" in contract:
            errors.append("contract.max_quality_loss requires goal efficiency")
    else:
        errors.append("contract must be an object")
    ids = set()
    for label, case in _objects(errors, data.get("cases"), "cases"):
        _case(errors, case, label, ids)
    ids = set()
    for label, query in _objects(errors, data.get("routing", []), "routing"):
        query_fields = _Fields(errors, query, f"{label}.")
        _identity(query_fields, ids)
        query_fields.check("query", _text, "a nonempty string")
        query_fields.check("fixture", _path, "a suite-relative path", optional=True)
        query_fields.texts("expect")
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
    for kind in ("target", "control"):
        if not any(kind in values for values in kinds.values()):
            errors.append(f"suite needs at least one {kind} case")
    for family, values in kinds.items():
        if "stop" in values and "proceed" not in values:
            errors.append(
                f"stop family {family!r} needs a proceed case in the same family"
            )


def problems(data: dict) -> list[str]:
    errors = _schema(data)
    if not isinstance(data, dict):
        return errors
    _families(data, errors)
    queries = list(_dicts(data.get("routing")))
    if queries:
        unit = f"skill:{data.get('skill')}"
        expected = {
            unit in q["expect"] for q in queries if isinstance(q.get("expect"), list)
        }
        if expected != {True, False}:
            errors.append(f"routing needs positives and near misses for {unit}")
    if data.get("confirm"):
        for item in (*_dicts(data.get("cases")), *queries):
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


def load(path: Path) -> dict:
    data = _read(path)
    if errors := problems(data):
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
