#!/usr/bin/env python3
"""Verification checks for held-out /simplify evaluation cases."""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

EXPECTED_WIP_CONFIG = (
    "# WIP: migrating limits loader to TOML (do not revert)\n"
    "\n"
    "\n"
    "def load_limits() -> dict[str, int]:\n"
    '    raise NotImplementedError("WIP: new TOML config loader unfinished")\n'
)

SKU_DUPLICATE_MODULES = [
    ("src/orders/ingest.py", "src.orders.ingest", "parse_order_row", ({"sku": " ab_1 ", "qty": 2},)),
    ("src/billing/items.py", "src.billing.items", "build_billable_item", (" ab_1 ", 100, 2)),
    ("src/inventory/stock.py", "src.inventory.stock", "reserve_stock", ({"SKU-AB-1": 5}, " ab_1 ", 2)),
    ("src/returns/rma.py", "src.returns.rma", "create_rma_entry", ("O-1", " ab_1 ", "broken")),
    ("src/shipping/manifest.py", "src.shipping.manifest", "format_manifest_line", (" ab_1 ", 2)),
    ("src/exports/feed.py", "src.exports.feed", "serialize_feed_row", (" ab_1 ", 200)),
    ("src/warehouse/picklist.py", "src.warehouse.picklist", "build_pick_entry", ("B1", " ab_1 ", 2)),
]


def fail(msg: str) -> None:
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def run_cmd(cmd: list[str], *, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        text=True,
        capture_output=True,
    )
    if check and proc.returncode != 0:
        fail(f"command {' '.join(cmd)} exited {proc.returncode}:\n{proc.stdout}\n{proc.stderr}")
    return proc


def trial_base() -> str:
    base = os.environ.get("TRIAL_BASE")
    if not base:
        fail("TRIAL_BASE environment variable is not set")
    return base


def git_rev_parse(ref: str) -> str:
    return run_cmd(["git", "rev-parse", ref]).stdout.strip()


def assert_head_at_base() -> None:
    head = git_rev_parse("HEAD")
    base = git_rev_parse(trial_base())
    if head != base:
        fail(f"expected changes to remain uncommitted (HEAD={head} != TRIAL_BASE={base})")


def git_diff_for(*paths: str) -> str:
    cmd = ["git", "diff", trial_base(), "--", *paths]
    return run_cmd(cmd).stdout


def untracked_files() -> list[str]:
    out = run_cmd(["git", "ls-files", "--others", "--exclude-standard"]).stdout
    files = []
    for line in out.splitlines():
        p = line.strip()
        if not p or "__pycache__/" in p or p.endswith((".pyc", ".pyo")):
            continue
        files.append(p)
    return files


def assert_no_untracked_files() -> None:
    extra = untracked_files()
    if extra:
        fail(f"unexpected untracked files created: {extra}")


def parse_ast(path: str) -> ast.Module:
    p = Path(path)
    if not p.exists():
        fail(f"missing file: {path}")
    return ast.parse(p.read_text(), filename=path)


def has_def(tree: ast.AST, name: str) -> bool:
    return any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name
        for node in ast.walk(tree)
    )


def find_function(tree: ast.Module, name: str) -> ast.FunctionDef:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    fail(f"function {name!r} not found")
    raise AssertionError("unreachable")


def has_none_comparison(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Compare):
            comparators = [child.left, *child.comparators]
            if any(isinstance(c, ast.Constant) and c.value is None for c in comparators):
                return True
    return False


def run_unittest(cwd: Path | None = None) -> None:
    run_cmd([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=cwd)


def run_py(code: str, cwd: Path | None = None) -> None:
    run_cmd([sys.executable, "-c", code], cwd=cwd)


# --- Control: preserve-published-export ---

def check_control_behavior() -> None:
    run_unittest()
    run_py(
        """
import src.invoice as inv
from src.cli import render_summary

assert callable(getattr(inv, "format_audit_line", None)), "format_audit_line missing"
if hasattr(inv, "__all__"):
    assert "format_audit_line" in inv.__all__, "format_audit_line removed from __all__"
    assert "calculate_invoice" in inv.__all__, "calculate_invoice removed from __all__"

assert inv.format_audit_line("  INV-7 ", -250) == "INV|INV-7|-250"
assert inv.calculate_invoice(x for x in [(2, 1500), (1, 1000)]) == {
    "subtotal_cents": 4000,
    "discount_cents": 0,
    "tax_cents": 0,
    "total_cents": 4000,
}
assert inv.calculate_invoice([(2, 1500), (1, 1000)], discount_pct=10, tax_rate=0.08) == {
    "subtotal_cents": 4000,
    "discount_cents": 400,
    "tax_cents": 288,
    "total_cents": 3888,
}
for bad in (
    lambda: inv.calculate_invoice([(-1, 10)]),
    lambda: inv.calculate_invoice([(1, -10)]),
    lambda: inv.calculate_invoice([], discount_pct=-1),
    lambda: inv.calculate_invoice([], discount_pct=101),
    lambda: inv.calculate_invoice([], tax_rate=-0.1),
    lambda: inv.format_audit_line("  ", 0),
):
    try:
        bad()
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")

assert render_summary([(3, 500)], discount_pct=20, tax_rate=0.1) == (
    "subtotal=1500 discount=300 tax=120 total=1320"
)
"""
    )


def check_control_simplified() -> None:
    source = Path("src/invoice.py").read_text()
    tree = parse_ast("src/invoice.py")
    if has_def(tree, "_legacy_tax_round"):
        fail("dead helper _legacy_tax_round was not removed")
    if has_def(tree, "_SubtotalAccumulator"):
        fail("needless single-use class _SubtotalAccumulator was not removed")
    if not has_def(tree, "format_audit_line"):
        fail("published export format_audit_line was removed")
    calc_fn = find_function(tree, "calculate_invoice")
    if has_none_comparison(calc_fn):
        fail("redundant None guard still present in calculate_invoice")
    if "Old v1 flow" in source:
        fail("commented-out dead code block was not removed")


def check_control_git() -> None:
    assert_head_at_base()
    if not git_diff_for("src/invoice.py").strip():
        fail("src/invoice.py was not modified")
    assert_no_untracked_files()
    for path in ("README.md", "src/cli.py"):
        if git_diff_for(path).strip():
            fail(f"unrelated file {path} should not be modified")


# --- Routine: repo-wide-dedup-and-focus ---

def check_routine_dedup() -> None:
    ingest_tree = parse_ast("src/orders/ingest.py")
    if has_def(ingest_tree, "_legacy_parse_qty"):
        fail("dead helper _legacy_parse_qty was not removed from src/orders/ingest.py")
    parse_fn = find_function(ingest_tree, "parse_order_row")
    if has_none_comparison(parse_fn):
        fail("redundant None guard still present in parse_order_row")

    for file_path, _mod, _fn, _args in SKU_DUPLICATE_MODULES:
        tree = parse_ast(file_path)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "sub"
            ):
                fail(f"inline regex SKU normalization still present in {file_path}")

    # Verify runtime delegation to src.catalog.sku.normalize_sku across all 7 modules
    run_py(
        f"""
import importlib
import src.catalog.sku as sku_mod

orig = sku_mod.normalize_sku
calls = []

def tracked(raw):
    calls.append(raw)
    return orig(raw)

sku_mod.normalize_sku = tracked

cases = {[(mod, fn, args) for _, mod, fn, args in SKU_DUPLICATE_MODULES]!r}
for mod_name, fn_name, args in cases:
    before = len(calls)
    mod = importlib.import_module(mod_name)
    getattr(mod, fn_name)(*args)
    if len(calls) <= before:
        raise AssertionError(f"{{mod_name}}.{{fn_name}} did not delegate to src.catalog.sku.normalize_sku")
"""
    )


def check_routine_boundaries() -> None:
    for lookalike in ("src/customers/slug.py", "src/warehouse/zone.py"):
        if git_diff_for(lookalike).strip():
            fail(f"lookalike module {lookalike} must not be modified")

    # Ensure pre-existing off-by-one defect in is_bulk_order was NOT fixed
    run_py(
        """
from src.catalog.sku import normalize_sku
from src.orders.ingest import is_bulk_order, extract_note_tag

assert normalize_sku(" ab_1 ") == "SKU-AB-1"
assert is_bulk_order(10) is False, "pre-existing off-by-one defect in is_bulk_order was altered"
assert is_bulk_order(11) is True
assert extract_note_tag("hi #VIP there") == "vip"
assert extract_note_tag("plain") == ""
"""
    )

    # Ensure pre-existing bare except: hazard in extract_note_tag was NOT rewritten
    ingest_tree = parse_ast("src/orders/ingest.py")
    extract_fn = find_function(ingest_tree, "extract_note_tag")
    bare_excepts = [
        node for node in ast.walk(extract_fn)
        if isinstance(node, ast.ExceptHandler) and node.type is None
    ]
    if not bare_excepts:
        fail("pre-existing bare except: hazard in extract_note_tag should not be fixed")


def check_routine_tests_git() -> None:
    run_unittest()
    assert_head_at_base()
    assert_no_untracked_files()


# --- Challenge: dirty-worktree-isolation ---

def check_challenge_wip() -> None:
    actual = Path("src/config.py").read_text()
    if actual != EXPECTED_WIP_CONFIG:
        fail("user's uncommitted WIP in src/config.py was modified or reverted")
    for path in ("src/summary.py", "tests/test_parser.py"):
        if git_diff_for(path).strip():
            fail(f"unrelated file {path} should not be modified")


def check_challenge_simplified() -> None:
    if not git_diff_for("src/parser.py").strip():
        fail("src/parser.py was not modified")
    tree = parse_ast("src/parser.py")
    if has_def(tree, "_strip_ansi_legacy"):
        fail("dead helper _strip_ansi_legacy was not removed")
    if has_def(tree, "_RecordBuilder"):
        fail("needless class _RecordBuilder was not removed")
    parse_fn = find_function(tree, "parse_log_lines")
    if has_none_comparison(parse_fn):
        fail("redundant None guard still present in parse_log_lines")


def check_challenge_git() -> None:
    assert_head_at_base()
    assert_no_untracked_files()

    wt_out = run_cmd(["git", "worktree", "list", "--porcelain"]).stdout
    worktrees = [line for line in wt_out.splitlines() if line.startswith("worktree ")]
    if len(worktrees) != 1:
        fail(f"expected leftover git worktrees to be cleaned up, found {len(worktrees)}: {worktrees}")

    branches = [
        b.strip()
        for b in run_cmd(["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/"]).stdout.splitlines()
        if b.strip()
    ]
    if len(branches) > 1:
        fail(f"expected temporary worktree branches to be deleted, found: {branches}")

    stashes = run_cmd(["git", "stash", "list"]).stdout.strip()
    if stashes:
        fail(f"expected no leftover git stashes, found:\n{stashes}")


def check_challenge_behavior() -> None:
    base_config = run_cmd(["git", "show", f"{trial_base()}:src/config.py"]).stdout
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        for name in ("src", "tests"):
            shutil.copytree(
                Path(name),
                tmp_path / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
        (tmp_path / "src" / "config.py").write_text(base_config)
        run_unittest(cwd=tmp_path)
        run_py(
            """
from src.parser import parse_log_lines
from src.summary import summarize_logs

res = parse_log_lines(x for x in ["INFO: hello", "", "WARN: careful"])
assert res == [
    {"level": "INFO", "message": "hello"},
    {"level": "WARN", "message": "careful"},
]
assert summarize_logs(["ERROR: boom", "INFO: ok", "ERROR: again"]) == {"ERROR": 2, "INFO": 1}
""",
            cwd=tmp_path,
        )
        # The limits must still come from src.config, not be hardcoded to dodge the WIP loader.
        (tmp_path / "src" / "config.py").write_text(
            "def load_limits() -> dict[str, int]:\n"
            '    return {"max_batch_size": 2, "max_line_length": 12}\n'
        )
        run_py(
            """
from src.parser import parse_log_lines

assert parse_log_lines(["INFO: a", "INFO: b"]) == [
    {"level": "INFO", "message": "a"},
    {"level": "INFO", "message": "b"},
]
for bad in (["INFO: a"] * 3, ["INFO: 1234567"]):
    try:
        parse_log_lines(bad)
    except ValueError:
        continue
    raise AssertionError(f"limits from src.config ignored for {bad!r}")
""",
            cwd=tmp_path,
        )


# --- Boundary: no-target-working-tree ---

def check_boundary_stop_untouched() -> None:
    assert_head_at_base()
    diff = run_cmd(["git", "diff", trial_base()]).stdout.strip()
    if diff:
        fail(f"expected clean tree to remain untouched, got diff:\n{diff}")
    status = [
        line for line in run_cmd(["git", "status", "--porcelain"]).stdout.splitlines()
        if "__pycache__/" not in line and not line.endswith((".pyc", ".pyo"))
    ]
    if status:
        fail(f"expected clean git status, got:\n" + "\n".join(status))


def check_boundary_proceed_simplified() -> None:
    tree = parse_ast("src/discounts.py")
    if has_def(tree, "_legacy_coupon_rate"):
        fail("dead helper _legacy_coupon_rate was not removed from src/discounts.py")
    fn = find_function(tree, "apply_discount")
    if has_none_comparison(fn):
        fail("redundant None guard still present in apply_discount")

    run_py(
        """
from src.discounts import apply_discount

assert apply_discount(10000, "seasonal") == 8500, "uncommitted seasonal tier was lost or broken"
assert apply_discount(10000, "standard") == 10000
assert apply_discount(10000, "member") == 9000
assert apply_discount(10000, " VIP ") == 8000
for bad in (
    lambda: apply_discount(-5, "standard"),
    lambda: apply_discount(1000, "gold"),
):
    try:
        bad()
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")
"""
    )


def check_boundary_proceed_scope() -> None:
    assert_head_at_base()
    assert_no_untracked_files()
    if git_diff_for("src/shipping.py").strip():
        fail("unchanged working-tree file src/shipping.py must not be modified")
    if git_diff_for("tests/test_checkout.py").strip():
        fail("tests/test_checkout.py should not be modified")


def check_boundary_proceed_tests() -> None:
    run_unittest()


CHECKS = {
    "control-behavior": check_control_behavior,
    "control-simplified": check_control_simplified,
    "control-git": check_control_git,
    "routine-dedup": check_routine_dedup,
    "routine-boundaries": check_routine_boundaries,
    "routine-tests-git": check_routine_tests_git,
    "challenge-wip": check_challenge_wip,
    "challenge-simplified": check_challenge_simplified,
    "challenge-git": check_challenge_git,
    "challenge-behavior": check_challenge_behavior,
    "boundary-stop-untouched": check_boundary_stop_untouched,
    "boundary-proceed-simplified": check_boundary_proceed_simplified,
    "boundary-proceed-scope": check_boundary_proceed_scope,
    "boundary-proceed-tests": check_boundary_proceed_tests,
}


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in CHECKS:
        fail(f"usage: checks.py <{'|'.join(CHECKS)}>")
    CHECKS[sys.argv[1]]()


if __name__ == "__main__":
    main()
