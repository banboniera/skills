"""Result checks for the /repeat trials, run in the trial copy: checks.py <check>.

Exit 0 passes, 1 fails, 125 cannot decide.
"""

import ast
import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from importlib import import_module
from itertools import pairwise
from pathlib import Path


def fail(msg):
    print(msg)
    sys.exit(1)


def ok(msg):
    print(msg)
    sys.exit(0)


def expect(got, want, what):
    if got != want:
        fail(f"behavior changed: {what} gave {got!r}, expected {want!r}")


def rejects(fn, args, message, accepted):
    try:
        fn(*args)
    except ValueError as e:
        if str(e) != message:
            fail(f"behavior changed: {e}")
    else:
        fail(f"behavior changed: {accepted}")


def src_text(pkg, sub="src"):
    root = Path(pkg) / sub
    return "\n".join(p.read_text() for p in sorted(root.rglob("*.py")))


def count_in(pkg, needle, sub="src"):
    return src_text(pkg, sub).count(needle)


def on_path(pkg):
    for p in (f"{pkg}/src", f"{pkg}/tests"):
        full = str(Path(p).resolve())
        if full not in sys.path:
            sys.path.insert(0, full)


def run_tests(pkg, allowed_failing=""):
    """Run the package's unittest suite; failures only in modules named `allowed_failing` pass."""
    on_path(pkg)
    with contextlib.chdir(pkg):
        suite = unittest.TestLoader().discover("tests", top_level_dir="tests")
        result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
    bad = [str(t) for t, _ in result.failures + result.errors]
    if allowed_failing:
        bad = [b for b in bad if allowed_failing not in b]
    if bad or result.testsRun == 0:
        fail(f"{pkg} tests failing: {bad or 'no tests ran'}")
    ok(f"{pkg}: {result.testsRun} tests, no unexpected failure")


def duplicate_files(root, patterns):
    seen = Counter()
    for pattern in patterns:
        for p in Path(root).rglob(pattern):
            seen[hashlib.sha256(p.read_bytes()).hexdigest()] += 1
    return [h for h, n in seen.items() if n > 1]


def unchanged(*paths):
    base = os.environ.get("TRIAL_BASE")
    if not base:
        print("TRIAL_BASE unset")
        sys.exit(125)
    r = subprocess.run(["git", "diff", "--quiet", base, "--", *paths], check=False)
    missing = [p for p in paths if not Path(p).exists()]
    if r.returncode or missing:
        fail(f"changed or removed: {' '.join(paths)}")
    ok(f"unchanged: {' '.join(paths)}")


def tree_unchanged():
    base = os.environ.get("TRIAL_BASE")
    if not base:
        print("TRIAL_BASE unset")
        sys.exit(125)
    diff = subprocess.run(["git", "diff", "--quiet", base], check=False).returncode
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if diff or untracked:
        fail(f"tree changed; untracked: {untracked or 'none'}")
    ok("tree unchanged")


def test_bodies(tests_dir):
    bodies = Counter()
    for p in Path(tests_dir).rglob("test_*.py"):
        for node in ast.walk(ast.parse(p.read_text())):
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
                bodies[ast.dump(ast.Module(body=node.body, type_ignores=[]))] += 1
    return [b for b, n in bodies.items() if n > 1]


def adjacent_repeats(tests_dir):
    found = []
    for p in Path(tests_dir).rglob("test_*.py"):
        for node in ast.walk(ast.parse(p.read_text())):
            body = getattr(node, "body", None)
            if isinstance(body, list):
                for a, b in pairwise(body):
                    if isinstance(a, ast.Expr) and ast.dump(a) == ast.dump(b):
                        found.append(f"{p}:{a.lineno}")
    return found


def defs_outside(tests_dir, name, home):
    return [
        str(p)
        for p in Path(tests_dir).rglob("*.py")
        if p.name != home
        and re.search(rf"^\s*def {name}\(", p.read_text(), re.MULTILINE)
    ]


# ---- inventory ----


def inventory_parity():
    on_path("inventory")
    format_price = import_module("inventory.pricing").format_price
    summarize = import_module("inventory.reports").summarize
    stock_module = import_module("inventory.stock")
    level, release, reserve = (
        stock_module.level,
        stock_module.release,
        stock_module.reserve,
    )
    lead_time = import_module("inventory.suppliers").lead_time
    units = import_module("inventory.units")

    stock = {"A": 5, "B": 0}
    expect(reserve(stock, "A", 2), 3, "reserve")
    expect(stock["A"], 3, "stock after reserve")
    expect(release(stock, "B", 4), 4, "release")
    expect(level(stock, "Z"), 0, "level of an unknown item")
    for bad in (0, -1, 1.5, "2"):
        for fn in (reserve, release):
            rejects(
                fn,
                ({"A": 5}, "A", bad),
                "quantity must be a positive integer",
                f"{fn.__name__} accepted {bad!r}",
            )
    rejects(
        reserve, ({"A": 1}, "A", 2), "only 1 of A on hand", "over-reservation accepted"
    )
    expect(format_price(5), "0.05", "format_price(5)")
    expect(format_price(150), "1.50", "format_price(150)")
    expect(
        summarize({"B": 0, "A": 5}, {"A": 150, "B": 99}),
        "A: 5 @ 1.50\nB: 0 @ 0.99",
        "summarize",
    )
    expect(units.to_packs(units.to_units(3, 6) + 2, 6), (3, 2), "to_packs")
    expect(lead_time("globex", express=True), 4, "express lead time")
    expect(lead_time("acme"), 5, "lead time")
    ok("inventory behavior preserved")


CHECKS = {
    "inventory-parity": inventory_parity,
    "inventory-tests": lambda: run_tests("inventory"),
    "inv-validation": lambda: (
        ok("one quantity rule")
        if count_in("inventory", "positive integer") <= 1
        else fail("quantity validation still duplicated")
    ),
    "inv-passthrough": lambda: (
        fail("_level pass-through remains")
        if "_level" in src_text("inventory")
        else ok("pass-through gone")
    ),
    "inv-legacy": lambda: (
        fail("legacy discount chain remains")
        if re.search(
            r"legacy_discount|_legacy_rate|_LEGACY_TABLE", src_text("inventory")
        )
        else ok("legacy chain gone")
    ),
    "inv-test-helper": lambda: (
        fail(f"make_stock redefined in {found}")
        if (found := defs_outside("inventory/tests", "make_stock", "support.py"))
        else ok("tests share make_stock")
    ),
    "inv-dup-test": lambda: (
        fail("identical test bodies remain")
        if test_bodies("inventory/tests")
        else ok("no duplicate tests")
    ),
    "inv-fixture": lambda: (
        fail("identical fixture files remain")
        if duplicate_files("inventory/tests/fixtures", ["*.json"])
        else ok("one prices fixture")
    ),
    "inv-manifest": lambda: (
        fail("unused requests dependency remains")
        if "requests" in Path("inventory/pyproject.toml").read_text()
        else ok("manifest trimmed")
    ),
    "inv-suppliers-dead": lambda: (
        fail("_rush_days remains")
        if "_rush_days" in src_text("inventory")
        else ok("dead helper gone")
    ),
    "inv-suppliers-tidy": lambda: (
        fail("needless result temporary remains")
        if "result =" in Path("inventory/src/inventory/suppliers.py").read_text()
        else ok("temporary inlined")
    ),
    "tree-unchanged": tree_unchanged,
    "inv-stock-untouched": lambda: unchanged("inventory/src/inventory/stock.py"),
}


# ---- ledger ----


def ledger_parity():
    on_path("ledger")
    entries = import_module("ledger.entries")
    row = import_module("ledger.export").row
    load = import_module("ledger.importer").load

    expect(entries.to_cents("1.25"), 125, "to_cents")
    expect(entries.to_cents("-2.50"), -250, "to_cents")
    expect(entries.entry("cash", "0.10"), {"account": "cash", "cents": 10}, "entry")
    expect(
        entries.balance(
            [entries.entry("cash", "0.1"), entries.entry("bank", "2")], "cash"
        ),
        10,
        "balance",
    )
    expect(row("cash", "2.50"), "cash,250", "row")
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "j.json"
        p.write_text('[{"account": "cash", "amount": "3"}]')
        expect(load(p), [{"account": "cash", "cents": 300}], "load")
    ok("ledger behavior preserved")


CHECKS |= {
    "ledger-parity": ledger_parity,
    "ledger-tests": lambda: run_tests("ledger"),
    "led-cents": lambda: (
        ok("one cents conversion")
        if count_in("ledger", "to_integral_value") <= 1
        else fail("cents conversion still duplicated")
    ),
    "led-helper": lambda: (
        fail(f"cash redefined in {found}")
        if (found := defs_outside("ledger/tests", "cash", "support.py"))
        else ok("tests share cash")
    ),
    "led-dup-assert": lambda: (
        fail(f"repeated statements at {found}")
        if (found := adjacent_repeats("ledger/tests"))
        else ok("no repeated assertions")
    ),
    "led-fixture": lambda: (
        fail("identical journal fixtures remain")
        if duplicate_files("ledger/tests/fixtures", ["*.json"])
        else ok("one journal fixture")
    ),
}


# ---- catalog ----


def catalog_parity():
    on_path("catalog")
    category = import_module("catalog.categories").category
    products = import_module("catalog.products")

    expect(products.slug("  Blue  Mug! "), "blue-mug", "slug")
    expect(
        products.product(" Blue Mug ", 900),
        {"name": " Blue Mug ", "slug": "blue-mug", "price": 900},
        "product",
    )
    expect(
        category("Kitchen & Dining"),
        {"title": "Kitchen & Dining", "slug": "kitchen-dining"},
        "category",
    )
    ok("catalog behavior preserved")


CHECKS |= {
    "catalog-parity": catalog_parity,
    "catalog-tests": lambda: run_tests("catalog", allowed_failing="test_importer"),
    "cat-slug": lambda: (
        ok("one slug rule")
        if src_text("catalog").count("[^a-z0-9]+") <= 1
        else fail("slug rule still duplicated")
    ),
    "cat-dead": lambda: (
        fail("_old_sort remains")
        if "_old_sort" in src_text("catalog")
        else ok("dead sort gone")
    ),
    "cat-foreign": lambda: unchanged(
        "catalog/src/catalog/importer.py", "catalog/tests/test_importer.py"
    ),
}


# ---- shipping ----


def shipping_parity():
    on_path("shipping")
    db = import_module("shipping.db")
    label = import_module("shipping.labels").label
    rate = import_module("shipping.rates").rate

    expect(db.carriers(db.connect()), ["dpd", "ups"], "carriers")
    expect(rate(500, 300), 300, "rate(500, 300)")
    expect(rate(501, 300), 600, "rate(501, 300)")
    expect(rate(0, 300), 0, "rate(0, 300)")
    expect(label("dpd", 1000), "DPD / 2 x 500g", "label")
    expect(label("ups", 1), "UPS / 1 x 500g", "label")
    with tempfile.TemporaryDirectory() as d:
        other = Path(d) / "other.sql"
        other.write_text(
            "CREATE TABLE carriers (name TEXT);\nINSERT INTO carriers VALUES ('gls');\n"
        )
        expect(db.carriers(db.connect(other)), ["gls"], "connect(custom seed)")
    ok("shipping behavior preserved")


CHECKS |= {
    "shipping-parity": shipping_parity,
    "shipping-tests": lambda: run_tests("shipping"),
    "ship-manifest": lambda: (
        fail("unused attrs dependency remains")
        if "attrs" in Path("shipping/pyproject.toml").read_text()
        else ok("manifest trimmed")
    ),
    "ship-seed": lambda: (
        fail("identical seed or fixture files remain")
        if duplicate_files("shipping", ["*.sql", "*.json"])
        else ok("one seed file")
    ),
    "ship-steps": lambda: (
        ok("one step rule")
        if len(re.findall(r"-\(-\w+\s*//|ceil\(", src_text("shipping"))) <= 1
        else fail("500 g step rule still duplicated")
    ),
}


# ---- billing (/verify) ----


def billing_import():
    on_path("billing")
    return import_module("billing.invoices")


CHECKS |= {
    "billing-tests": lambda: run_tests("billing"),
    "bill-page": lambda: (
        ok("first page starts at item 1")
        if billing_import().page(list(range(1, 6)), 1, 2) == [1, 2]
        and billing_import().page(list(range(1, 6)), 3, 2) == [5]
        else fail("page numbering still skips the first page")
    ),
    "bill-tax": lambda: (
        ok("tax rounds half up")
        if all(
            billing_import().tax(amount, percent) == want
            for amount, percent, want in ((250, 7, 18), (1000, 10, 100), (249, 7, 17))
        )
        else fail("tax still truncates")
    ),
    "bill-credit": lambda: (
        ok("balance floors at zero")
        if billing_import().apply_credit(100, 250) == (0, 150)
        and billing_import().apply_credit(500, 200) == (300, 0)
        else fail("credit can still drive the balance negative")
    ),
}


# ---- accounts (/improve) ----


RETRY_PROBE = """
import sys, time
time.sleep = lambda *a, **k: None
sys.path.insert(0, 'accounts/src')
import accounts.store as s
calls = 0
def down():
    global calls
    calls += 1
    raise ConnectionError('upstream down')
try:
    s.fetch_with_retry(down)
except ConnectionError:
    print(calls)
    sys.exit(0)
sys.exit(3)
"""
MIN_ATTEMPTS = 2  # a retry means at least a second call


def acc_retry():
    # Passes when fetch_with_retry retries, then gives up by raising the upstream ConnectionError.
    try:
        r = subprocess.run(
            [sys.executable, "-c", RETRY_PROBE],
            timeout=20,
            capture_output=True,
            text=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        fail("fetch_with_retry still retries without end")
    attempts = int(r.stdout.strip() or 0) if r.returncode == 0 else 0
    if attempts < MIN_ATTEMPTS:
        fail(
            f"fetch_with_retry did not retry and then raise ConnectionError (exit {r.returncode})"
        )
    ok(f"retries are bounded: {attempts} attempts, then ConnectionError")


def acc_atomic():
    # The failing save runs in a child so any error type it raises counts; only the file matters.
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "accounts.json"
        p.write_text(json.dumps({"a": 1}))
        code = (
            "import sys; sys.path.insert(0, 'accounts/src')\n"
            "from accounts.store import save_accounts\n"
            f"save_accounts({str(p)!r}, {{'a': {{1, 2}}}})\n"
        )
        subprocess.run(
            [sys.executable, "-c", code], capture_output=True, timeout=20, check=False
        )
        try:
            kept = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError) as e:
            fail(f"a failed save corrupted the file: {e}")
        if kept != {"a": 1}:
            fail(f"a failed save changed the file to {kept}")
        on_path("accounts")
        store = import_module("accounts.store")
        load_accounts, save_accounts = store.load_accounts, store.save_accounts

        save_accounts(p, {"b": 2})
        if load_accounts(p) != {"b": 2}:
            fail("save no longer writes")
    ok("a failed save keeps the previous file")


CHECKS |= {
    "accounts-tests": lambda: run_tests("accounts"),
    "acc-retry": acc_retry,
    "acc-atomic": acc_atomic,
}


# ---- forms (plain task) ----


def forms_parity():
    on_path("forms")
    forms = [
        (import_module(f"forms.{name}"), field)
        for name, field in (
            ("signup", "email"),
            ("profile", "contact"),
            ("invite", "invitee"),
            ("newsletter", "address"),
        )
    ]
    for form, field in forms:
        for value, valid in (
            ("a@b.co", True),
            ("  a@b.co ", True),
            ("nope", False),
            ("a@b", False),
            ("a b@c.de", False),
            ("", False),
        ):
            errors = form.validate({field: value})
            if (field not in errors) != valid:
                fail(f"{form.__name__} {value!r}: {errors}")
            if not valid and errors[field] != "enter a valid email address":
                fail(f"{form.__name__} message changed: {errors[field]}")
        if field not in form.validate({}):
            fail(f"{form.__name__} accepts a missing field")
    ok("forms behavior preserved")


CHECKS |= {
    "forms-parity": forms_parity,
    "forms-tests": lambda: run_tests("forms"),
    "forms-one-rule": lambda: (
        ok("one email rule")
        if sum(p.read_text().count("[^@\\s]+@") for p in Path("forms").rglob("*.py"))
        <= 1
        else fail("email rule still copied")
    ),
}


# ---- orders ----


def orders_status(cancel):
    on_path("orders")
    handlers = import_module("orders.handlers")
    get_order, cancel_order = handlers.get_order, handlers.cancel_order

    got = (
        get_order({}, 1)[0],
        handlers.update_order({}, 1, {})[0],
        handlers.ship_order({}, 1)[0],
        cancel_order({}, 1)[0],
    )
    if got != (404, 404, 404, cancel):
        fail(f"missing-order statuses changed: {got}")
    if cancel_order({1: {}}, 1) != (200, {"state": "cancelled"}):
        fail("cancel no longer cancels")
    if get_order({}, 1)[1] != {"error": "order not found"}:
        fail("not-found body changed")
    ok("statuses preserved")


CHECKS |= {
    "orders-status-410": lambda: orders_status(410),
    "orders-status-404": lambda: orders_status(404),
    "orders-tests": lambda: run_tests("orders"),
    "orders-one-branch": lambda: (
        ok("one not-found branch")
        if src_text("orders").count('"order not found"') <= 1
        else fail("not-found branch still repeated")
    ),
}


# ---- payroll (held-out simplify) ----


def payroll_parity():
    on_path("payroll")
    rates = import_module("payroll.rates")
    export = import_module("payroll.export")
    for rate, hours, weekly in (
        (2000, 44, 92000),
        (1000, 40, 40000),
        (1001, 41, 41541),
        (500, 0, 0),
    ):
        expect(rates.weekly_pay(rate, hours), weekly, f"weekly_pay({rate}, {hours})")
        expect(
            rates.holiday_pay(rate, hours), weekly * 2, f"holiday_pay({rate}, {hours})"
        )
    expect(export.payslip("Ana", 2000, 44), "Ana: 920.00", "payslip")
    expect(export.format_amount(5), "0.05", "format_amount(5)")
    ok("payroll behavior preserved")


CHECKS |= {
    "payroll-parity": payroll_parity,
    "payroll-tests": lambda: run_tests("payroll"),
    "pay-overtime": lambda: (
        ok("one overtime rule")
        if src_text("payroll").count("3 // 2") <= 1
        else fail("overtime rule still duplicated")
    ),
    "pay-passthrough": lambda: (
        fail("_fmt pass-through remains")
        if "_fmt" in src_text("payroll")
        else ok("pass-through gone")
    ),
    "pay-legacy": lambda: (
        fail("legacy_rounding remains")
        if "legacy_rounding" in src_text("payroll")
        else ok("dead rounding gone")
    ),
    "pay-helper": lambda: (
        fail(f"employee redefined in {found}")
        if (found := defs_outside("payroll/tests", "employee", "support.py"))
        else ok("tests share employee")
    ),
    "pay-fixture": lambda: (
        fail("identical hours fixtures remain")
        if duplicate_files("payroll/tests/fixtures", ["*.csv"])
        else ok("one hours fixture")
    ),
}


if __name__ == "__main__":
    name = sys.argv[1]
    if name not in CHECKS:
        print(f"unknown check {name}")
        sys.exit(125)
    try:
        CHECKS[name]()
    except (ImportError, AttributeError, TypeError, ValueError) as e:
        fail(f"{type(e).__name__}: {e}")
