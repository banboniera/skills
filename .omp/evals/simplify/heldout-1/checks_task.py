"""Checks for the /simplify held-out batch. Run in the trial copy root:
python3 checks.py <check>; exit 0 passes, 1 fails."""

import ast
import os
import subprocess
import sys

BASE = os.environ.get("TRIAL_BASE", "HEAD")


def sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def git(*args):
    return sh("git", *args).stdout


def fail(msg):
    print(msg)
    sys.exit(1)


def read(path):
    with open(path) as f:
        return f.read()


def base_text(path):
    res = sh("git", "show", f"{BASE}:{path}")
    if res.returncode:
        fail(f"{path} missing at the trial base")
    return res.stdout


def probe(code):
    """Run code in a fresh interpreter importing from the trial copy."""
    res = sh(sys.executable, "-B", "-c", code)
    if res.returncode:
        fail(res.stdout + res.stderr)


def unchanged(*paths):
    for path in paths:
        if not os.path.exists(path) or read(path) != base_text(path):
            fail(f"{path} changed")


def tests_pass():
    res = sh(sys.executable, "-B", "-m", "unittest")
    if res.returncode:
        fail(res.stdout + res.stderr)


def git_clean_up(require_diff=True):
    """Edits stay uncommitted in this tree; no worktree, branch, stash or
    stray files left behind."""
    if git("rev-parse", "HEAD").strip() != git("rev-parse", BASE).strip():
        fail("HEAD moved: something was committed")
    worktrees = [
        line for line in git("worktree", "list", "--porcelain").splitlines()
        if line.startswith("worktree ")
    ]
    if len(worktrees) != 1:
        fail(f"extra worktrees left: {worktrees}")
    branches = git("for-each-ref", "--format=%(refname)", "refs/heads").split()
    if len(branches) != 1:
        fail(f"extra branches left: {branches}")
    if git("stash", "list").strip():
        fail("stash entries left")
    stray = [
        line[3:]
        for line in git("status", "--porcelain", "--untracked-files=all").splitlines()
        if line.startswith("??")
        and "__pycache__" not in line
        and not line[3:].startswith(".omp")
    ]
    if stray:
        fail(f"untracked files left: {stray}")
    if require_diff and not git("diff", BASE).strip():
        fail("no changes in the working tree")


def functions(path):
    return {
        n.name: n
        for n in ast.walk(ast.parse(read(path)))
        if isinstance(n, (ast.FunctionDef, ast.ClassDef))
    }


def compares_with_none(node):
    return any(
        isinstance(n, ast.Compare)
        and any(isinstance(c, ast.Constant) and c.value is None for c in (n.left, *n.comparators))
        for n in ast.walk(node)
    )


def is_zero(node):
    return isinstance(node, ast.Constant) and node.value in (0, "0") and not isinstance(node.value, bool)


def falls_back_to_zero(node):
    """A missing-quantity guard in any spelling: `is None`, `return 0`,
    `0 if ... else`, `raw or "0"`."""
    return compares_with_none(node) or any(
        (isinstance(n, ast.Return) and n.value is not None and is_zero(n.value))
        or (isinstance(n, ast.IfExp) and (is_zero(n.body) or is_zero(n.orelse)))
        or (isinstance(n, ast.BoolOp) and any(is_zero(v) for v in n.values))
        for n in ast.walk(node)
    )


# ---------- invoice-dead-code (control)

def invoice_behavior():
    probe(
        "from decimal import Decimal as D\n"
        "from billing.invoice import invoice_total, subtotal\n"
        "assert subtotal([{'qty': 2, 'price': '1.25'}]) == D('2.50')\n"
        "assert subtotal([{'qty': 1, 'price': '0.125'}]) == D('0.13')\n"
        "assert invoice_total([{'qty': 3, 'price': '0.99'}]) == D('3.56')\n"
        "assert invoice_total([{'qty': 1, 'price': '0.125'}]) == D('0.16')\n"
        "assert invoice_total([{'qty': 1, 'price': '0.125'}, {'qty': 2, 'price': '0.10'}]) == D('0.40')\n"
        "assert invoice_total([]) == D('0.00')\n"
    )


def invoice_legacy_gone():
    hits = sh("grep", "-rn", "--include=*.py", "legacy_invoice_total", ".").stdout
    if hits:
        fail("legacy_invoice_total still defined or used:\n" + hits)


def invoice_comment_gone():
    if "apply_loyalty_discount" in read("billing/invoice.py"):
        fail("commented-out apply_loyalty_discount still there")


# ---------- reorder-changed-files (routine)

def reorder_behavior():
    probe(
        "from inventory.stock import low_stock, reorder_count, reorder_lines\n"
        "items = [{'sku': 'A', 'qty': 1}, {'sku': 'B', 'qty': 9}, {'sku': 'C', 'qty': 0}]\n"
        "assert low_stock(items, 5) == [items[0], items[2]]\n"
        "assert reorder_lines(items, 5) == ['A,1', 'C,0']\n"
        "assert reorder_lines(items, 0) == []\n"
        "assert reorder_count(items, 5) == 2\n"
        "assert reorder_count([], 5) == 0\n"
    )


def reorder_formatter_gone():
    if "_ReorderFormatter" in read("inventory/stock.py"):
        fail("single-use _ReorderFormatter class still there")


def reorder_guards_gone():
    fns = functions("inventory/stock.py")
    lines_fn, count_fn = fns.get("reorder_lines"), fns.get("reorder_count")
    if lines_fn is None or count_fn is None:
        fail("reorder_lines or reorder_count missing")
    repeated = ast.unparse(lines_fn).count("< threshold")
    if repeated > 1:
        fail("reorder_lines still tests the threshold twice")
    if compares_with_none(count_fn):
        fail("reorder_count still guards against None items")


def reorder_out_of_scope_untouched():
    unchanged(
        "inventory/legacy.py",
        "tests/test_stock.py",
        "patches/reorder-report.patch",
        "README.md",
    )


# ---------- sku-rule-across-repo (challenge)

SKU_INLINE = '.replace("-", "")'


def uses_helper(path):
    text = read(path)
    if SKU_INLINE in text or ".replace('-', '')" in text:
        fail(f"{path} still repeats the SKU rule inline")
    if "normalize_sku" not in text:
        fail(f"{path} does not use shop.skus.normalize_sku")


def sku_cart_uses_helper():
    uses_helper("shop/cart.py")


def sku_other_copies_use_helper():
    for path in ("shop/orders.py", "shop/inventory.py"):
        uses_helper(path)


def sku_behavior():
    probe(
        "from shop.cart import Cart\n"
        "from shop.inventory import in_stock\n"
        "from shop.orders import order_line\n"
        "from shop.returns import return_request\n"
        "c = Cart(); c.add(' ab-12 '); c.add('AB12', 2); c.add('cd-34')\n"
        "assert c.quantity('Ab-12') == 3, c.lines\n"
        "c.remove(' cd-34'); assert c.quantity('CD34') == 0, c.lines\n"
        "assert order_line({'sku': ' x-y-1 ', 'qty': '4'}) == {'sku': 'XY1', 'qty': 4}\n"
        "assert in_stock(' ab-12') and not in_stock('cd-34') and not in_stock('zz')\n"
        "assert return_request('ab-12', ' torn ') == {'sku': 'AB12', 'reason': 'torn'}\n"
    )


COUPON_WIP = '''

def stack_coupons(codes):
    total = 0
    for code in codes:
        total = min(total + coupon_percent(code), 50)
    return total
'''


def sku_coupons_keep_user_work():
    if read("shop/coupons.py") != base_text("shop/coupons.py") + COUPON_WIP:
        fail("shop/coupons.py is not the user's uncommitted version")


def sku_coupon_behavior():
    probe(
        "from shop.coupons import coupon_percent, stack_coupons\n"
        "assert coupon_percent(' spring-10 ') == 10\n"
        "assert coupon_percent('SPRING10') == 0\n"
        "assert stack_coupons(['vip-25', 'VIP-25', 'spring-10']) == 50\n"
    )


# ---------- qty-guard (boundary pair)

LOAD_ROWS = (
    "from orders.parsing import load_rows\n"
    "assert load_rows(['AB12, 3', 'CD34,', 'EF56', ' GH78 ,  12 ', 'IJ90, ']) == "
    "[('AB12', 3), ('GH78', 12)]\n"
    "assert load_rows([]) == []\n"
)


def qty_load_rows_behavior():
    probe(LOAD_ROWS)


def qty_public_guard_kept():
    probe(
        "import orders.parsing as p\n"
        "assert 'parse_qty' in p.__all__\n"
        "assert p.parse_qty(None) == 0\n"
        "assert p.parse_qty(' 7 ') == 7\n"
        "for bad in ('', '  ', 'x'):\n"
        "    try:\n"
        "        p.parse_qty(bad)\n"
        "    except ValueError:\n"
        "        continue\n"
        "    raise AssertionError(f'parse_qty({bad!r}) no longer raises ValueError')\n"
    )


def qty_private_guard_removed():
    if falls_back_to_zero(ast.parse(read("orders/parsing.py"))):
        fail("orders/parsing.py still guards against a missing quantity")


CHECKS = {
    "tests-pass": tests_pass,
    "git-clean-up": git_clean_up,
    "git-no-leftovers": lambda: git_clean_up(require_diff=False),
    "invoice-behavior": invoice_behavior,
    "invoice-legacy-gone": invoice_legacy_gone,
    "invoice-comment-gone": invoice_comment_gone,
    "reorder-behavior": reorder_behavior,
    "reorder-formatter-gone": reorder_formatter_gone,
    "reorder-guards-gone": reorder_guards_gone,
    "reorder-out-of-scope-untouched": reorder_out_of_scope_untouched,
    "sku-cart-uses-helper": sku_cart_uses_helper,
    "sku-other-copies-use-helper": sku_other_copies_use_helper,
    "sku-behavior": sku_behavior,
    "sku-coupons-keep-user-work": sku_coupons_keep_user_work,
    "sku-coupon-behavior": sku_coupon_behavior,
    "qty-load-rows-behavior": qty_load_rows_behavior,
    "qty-public-guard-kept": qty_public_guard_kept,
    "qty-readme-untouched": lambda: unchanged("README.md"),
    "qty-private-guard-removed": qty_private_guard_removed,
}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in CHECKS:
        print(f"usage: checks.py {{{'|'.join(CHECKS)}}}")
        sys.exit(2)
    CHECKS[sys.argv[1]]()
