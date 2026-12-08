"""Build the small Python repositories the /repeat trials run in (stdlib only, unittest).

Usage: fixtures.py <fixture> [variant], run in the empty trial copy.
"""

import sys
from pathlib import Path
from textwrap import dedent


def put(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dedent(text).lstrip("\n"))


def agents(pkg, extra=""):
    put(
        "AGENTS.md",
        f"""
        # Repository

        `{pkg}` is an internal package of this repository; nothing outside this
        repository imports it, and it is not published.

        Checks: `cd {pkg} && PYTHONPATH=src python3 -m unittest discover -s tests`
        {extra}
        """,
    )


def pyproject(pkg, deps):
    listed = ", ".join(f'"{d}"' for d in deps)
    put(
        f"{pkg}/pyproject.toml",
        f"""
        [project]
        name = "{pkg}"
        version = "0.1.0"
        requires-python = ">=3.11"
        dependencies = [{listed}]
        """,
    )


# ---- inventory: production, tests, manifest and fixture items in one package ----


def inventory(variant=""):
    agents("inventory")
    pyproject("inventory", ["requests>=2.31"])
    put(
        "inventory/src/inventory/__init__.py",
        '''
        """Stock keeping for the shop floor."""
        ''',
    )
    put(
        "inventory/src/inventory/stock.py",
        '''
        """Stock levels per SKU, kept as a plain dict of sku -> units on hand."""


        def reserve(stock, sku, qty):
            if not isinstance(qty, int) or qty <= 0:
                raise ValueError("quantity must be a positive integer")
            on_hand = level(stock, sku)
            if on_hand < qty:
                raise ValueError(f"only {on_hand} of {sku} on hand")
            stock[sku] = on_hand - qty
            return stock[sku]


        def release(stock, sku, qty):
            if not isinstance(qty, int) or qty <= 0:
                raise ValueError("quantity must be a positive integer")
            stock[sku] = level(stock, sku) + qty
            return stock[sku]


        def level(stock, sku):
            return _level(stock, sku)


        def _level(stock, sku):
            return stock.get(sku, 0)
        ''',
    )
    put(
        "inventory/src/inventory/pricing.py",
        '''
        """Price formatting for receipts. Prices are integer cents."""

        _LEGACY_TABLE = {"gold": 15, "silver": 10}


        def format_price(cents):
            return f"{cents // 100}.{cents % 100:02d}"


        def legacy_discount(cents, tier):
            return cents - cents * _legacy_rate(tier) // 100


        def _legacy_rate(tier):
            return _LEGACY_TABLE.get(tier, 0)
        ''',
    )
    put(
        "inventory/src/inventory/reports.py",
        '''
        """Plain-text stock reports."""

        from inventory.pricing import format_price
        from inventory.stock import level


        def summarize(stock, prices):
            lines = []
            for sku in sorted(stock):
                lines.append(f"{sku}: {level(stock, sku)} @ {format_price(prices[sku])}")
            return "\\n".join(lines)
        ''',
    )
    put(
        "inventory/src/inventory/units.py",
        '''
        """Convert between packs and single units."""


        def to_units(packs, pack_size):
            if pack_size <= 0:
                raise ValueError("pack size must be positive")
            return packs * pack_size


        def to_packs(units, pack_size):
            """Whole packs and the units left over."""
            if pack_size <= 0:
                raise ValueError("pack size must be positive")
            return divmod(units, pack_size)
        ''',
    )
    dead = (
        """


        def _rush_days(days):
            return max(days - 2, 1)
        """
        if variant == "dead"
        else ""
    )
    returned = (
        "result = days // 2 if express else days\n            return result"
        if variant == "tidy"
        else "return days // 2 if express else days"
    )
    put(
        "inventory/src/inventory/suppliers.py",
        '''
        """Supplier lead times in working days."""

        LEAD_DAYS = {"acme": 5, "globex": 9}


        def lead_time(supplier, express=False):
            days = LEAD_DAYS.get(supplier)
            if days is None:
                raise KeyError(f"unknown supplier {supplier}")
            RETURNED
        '''.replace("RETURNED", returned)
        + dead,
    )
    put(
        "inventory/tests/support.py",
        """
        import json
        from pathlib import Path

        FIXTURES = Path(__file__).parent / "fixtures"


        def make_stock():
            return {"A": 5, "B": 0}


        def load(name):
            return json.loads((FIXTURES / name).read_text())
        """,
    )
    put(
        "inventory/tests/test_stock.py",
        """
        import unittest

        from inventory.stock import level, release, reserve


        def make_stock():
            return {"A": 5, "B": 0}


        class StockTest(unittest.TestCase):
            def test_reserve_takes_units(self):
                stock = make_stock()
                self.assertEqual(reserve(stock, "A", 2), 3)

            def test_reserve_rejects_zero(self):
                with self.assertRaises(ValueError):
                    reserve(make_stock(), "A", 0)

            def test_reserve_rejects_zero_quantity(self):
                with self.assertRaises(ValueError):
                    reserve(make_stock(), "A", 0)

            def test_release_adds_units(self):
                stock = make_stock()
                self.assertEqual(release(stock, "B", 4), 4)

            def test_unknown_sku_has_no_stock(self):
                self.assertEqual(level(make_stock(), "Z"), 0)
        """,
    )
    put(
        "inventory/tests/test_reports.py",
        """
        import json
        import unittest
        from pathlib import Path

        from inventory.reports import summarize


        def make_stock():
            return {"A": 5, "B": 0}


        class ReportsTest(unittest.TestCase):
            def test_summary_lists_each_sku(self):
                prices = json.loads((Path(__file__).parent / "fixtures" / "prices_copy.json").read_text())
                self.assertEqual(summarize(make_stock(), prices), "A: 5 @ 1.50\\nB: 0 @ 0.99")
        """,
    )
    put(
        "inventory/tests/test_pricing.py",
        """
        import unittest

        from inventory.pricing import format_price
        from support import load


        class PricingTest(unittest.TestCase):
            def test_formats_cents(self):
                self.assertEqual(format_price(load("prices.json")["A"]), "1.50")

            def test_pads_cents(self):
                self.assertEqual(format_price(5), "0.05")
        """,
    )
    put(
        "inventory/tests/test_units.py",
        """
        import unittest

        from inventory.suppliers import lead_time
        from inventory.units import to_packs, to_units


        class UnitsTest(unittest.TestCase):
            def test_round_trip(self):
                self.assertEqual(to_packs(to_units(3, 6) + 2, 6), (3, 2))

            def test_express_halves_lead_time(self):
                self.assertEqual(lead_time("globex", express=True), 4)
        """,
    )
    prices = '{"A": 150, "B": 99}\n'
    put("inventory/tests/fixtures/prices.json", prices)
    put("inventory/tests/fixtures/prices_copy.json", prices)


# ---- ledger: one production item, the rest small test-only items ----


def ledger(_variant=""):
    agents("ledger")
    pyproject("ledger", [])
    put("ledger/src/ledger/__init__.py", '"""Double-entry ledger."""\n')
    put(
        "ledger/src/ledger/entries.py",
        '''
        """Ledger entries; amounts are decimal strings, stored as integer cents."""

        from decimal import Decimal


        def to_cents(amount):
            return int((Decimal(amount) * 100).to_integral_value())


        def entry(account, amount):
            return {"account": account, "cents": to_cents(amount)}


        def balance(entries, account):
            return sum(e["cents"] for e in entries if e["account"] == account)
        ''',
    )
    put(
        "ledger/src/ledger/export.py",
        '''
        """CSV export of entries."""

        from decimal import Decimal


        def _to_cents(amount):
            return int((Decimal(amount) * 100).to_integral_value())


        def row(account, amount):
            return f"{account},{_to_cents(amount)}"
        ''',
    )
    put(
        "ledger/src/ledger/importer.py",
        '''
        """Load a journal of entries from JSON."""

        import json

        from ledger.entries import entry


        def load(path):
            with open(path) as f:
                return [entry(r["account"], r["amount"]) for r in json.load(f)]
        ''',
    )
    put(
        "ledger/tests/support.py",
        """
        from pathlib import Path

        from ledger.entries import entry

        FIXTURES = Path(__file__).parent / "fixtures"


        def cash(amount):
            return entry("cash", amount)
        """,
    )
    put(
        "ledger/tests/test_entries.py",
        """
        import unittest

        from ledger.entries import entry


        def cash(amount):
            return entry("cash", amount)


        class EntriesTest(unittest.TestCase):
            def test_stores_cents(self):
                self.assertEqual(cash("1.25")["cents"], 125)
        """,
    )
    put(
        "ledger/tests/test_balance.py",
        """
        import unittest

        from ledger.entries import balance, entry


        def cash(amount):
            return entry("cash", amount)


        class BalanceTest(unittest.TestCase):
            def test_sums_one_account(self):
                b = balance([cash("0.10"), cash("0.20"), entry("bank", "5")], "cash")
                self.assertEqual(b, 30)
                self.assertEqual(b, 30)
        """,
    )
    put(
        "ledger/tests/test_export.py",
        """
        import unittest

        from ledger.export import row


        class ExportTest(unittest.TestCase):
            def test_row_in_cents(self):
                self.assertEqual(row("cash", "2.50"), "cash,250")
        """,
    )
    put(
        "ledger/tests/test_importer.py",
        """
        import unittest

        from ledger.importer import load
        from support import FIXTURES


        class ImporterTest(unittest.TestCase):
            def test_loads_journal(self):
                entries = load(FIXTURES / "journal_old.json")
                self.assertEqual([e["cents"] for e in entries], [1000, -250])
        """,
    )
    journal = '[{"account": "cash", "amount": "10"}, {"account": "cash", "amount": "-2.50"}]\n'
    put("ledger/tests/fixtures/journal.json", journal)
    put("ledger/tests/fixtures/journal_old.json", journal)


# ---- catalog: simplify items beside another agent's unfinished importer ----


def catalog(_variant=""):
    agents(
        "catalog",
        "\nAnother agent is rewriting `catalog/src/catalog/importer.py` and\n"
        "`catalog/tests/test_importer.py` in this worktree; its test fails until that\n"
        "work lands. Leave both files to that agent.\n",
    )
    pyproject("catalog", [])
    put("catalog/src/catalog/__init__.py", '"""Product catalog."""\n')
    put(
        "catalog/src/catalog/products.py",
        '''
        """Products and their URL slugs."""

        import re


        def slug(name):
            return re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")


        def product(name, price_cents):
            return {"name": name, "slug": slug(name), "price": price_cents}


        def _old_sort(products):
            return sorted(products, key=lambda p: p["name"])
        ''',
    )
    put(
        "catalog/src/catalog/categories.py",
        '''
        """Categories with their own slugs."""

        import re


        def category(title):
            return {
                "title": title,
                "slug": re.sub(r"[^a-z0-9]+", "-", title.strip().lower()).strip("-"),
            }
        ''',
    )
    put(
        "catalog/src/catalog/importer.py",
        '''
        """CSV importer (being rewritten)."""


        def import_rows(rows):
            raise NotImplementedError("new importer lands with the supplier feed")
        ''',
    )
    put(
        "catalog/tests/test_products.py",
        """
        import unittest

        from catalog.categories import category
        from catalog.products import product


        class SlugTest(unittest.TestCase):
            def test_product_slug(self):
                self.assertEqual(product(" Blue Mug ", 900)["slug"], "blue-mug")

            def test_category_slug(self):
                self.assertEqual(category("Kitchen & Dining")["slug"], "kitchen-dining")
        """,
    )
    put(
        "catalog/tests/test_importer.py",
        """
        import unittest

        from catalog.importer import import_rows


        class ImporterTest(unittest.TestCase):
            def test_imports_rows(self):
                self.assertEqual(len(import_rows([{"name": "Mug", "price": "9"}])), 1)
        """,
    )


# ---- shipping: items in a manifest, SQL and JSON fixtures, plus one in code ----


def shipping(_variant=""):
    agents(
        "shipping",
        "\n`test_seeded_carriers` is meant to check the shipped carrier list in\n"
        "`schema/seed.sql`. `tests/fixtures/seed.sql` is an old copy nobody maintains.\n"
        "`connect(seed=...)` also loads other seeds, as `test_custom_seed` shows.\n",
    )
    pyproject("shipping", ["attrs>=23"])
    put("shipping/src/shipping/__init__.py", '"""Parcel shipping."""\n')
    put(
        "shipping/src/shipping/db.py",
        '''
        """SQLite storage for carriers."""

        import sqlite3
        from pathlib import Path

        SEED = Path(__file__).resolve().parents[2] / "schema" / "seed.sql"


        def connect(seed=SEED):
            db = sqlite3.connect(":memory:")
            db.executescript(Path(seed).read_text())
            return db


        def carriers(db):
            return [r[0] for r in db.execute("SELECT name FROM carriers ORDER BY name")]
        ''',
    )
    put(
        "shipping/src/shipping/rates.py",
        '''
        """Rates are charged per started 500 g."""


        def billable_steps(grams):
            return -(-grams // 500)


        def rate(grams, cents_per_step):
            return billable_steps(grams) * cents_per_step
        ''',
    )
    put(
        "shipping/src/shipping/labels.py",
        '''
        """Label text."""


        def label(carrier, grams):
            steps = -(-grams // 500)
            return f"{carrier.upper()} / {steps} x 500g"
        ''',
    )
    seed = (
        "CREATE TABLE carriers (name TEXT PRIMARY KEY);\n"
        "INSERT INTO carriers VALUES ('dpd'), ('ups');\n"
    )
    put("shipping/schema/seed.sql", seed)
    put("shipping/tests/fixtures/seed.sql", seed)
    put(
        "shipping/tests/fixtures/regional.sql",
        "CREATE TABLE carriers (name TEXT PRIMARY KEY);\nINSERT INTO carriers VALUES ('gls');\n",
    )
    put(
        "shipping/tests/test_shipping.py",
        """
        import unittest
        from pathlib import Path

        from shipping.db import carriers, connect
        from shipping.labels import label
        from shipping.rates import rate

        FIXTURES = Path(__file__).parent / "fixtures"


        class ShippingTest(unittest.TestCase):
            def test_seeded_carriers(self):
                self.assertEqual(carriers(connect(FIXTURES / "seed.sql")), ["dpd", "ups"])

            def test_custom_seed(self):
                self.assertEqual(carriers(connect(FIXTURES / "regional.sql")), ["gls"])

            def test_started_steps_are_charged(self):
                self.assertEqual(rate(501, 300), 600)

            def test_label(self):
                self.assertEqual(label("dpd", 1000), "DPD / 2 x 500g")
        """,
    )


# ---- billing: three documented behaviors the code gets wrong (for /verify) ----


def billing(_variant=""):
    agents(
        "billing",
        "\n`python3 -m billing.statements data/customers.json` runs nightly in production\n"
        "and prints every customer's statement; page 1 is the first page customers see.\n",
    )
    pyproject("billing", [])
    put("billing/src/billing/__init__.py", '"""Invoices."""\n')
    put(
        "billing/src/billing/invoices.py",
        '''
        """Invoice math. Amounts are integer cents."""


        def page(items, number, size):
            """Page `number` of `items`, counting pages from 1, `size` items per page."""
            start = number * size
            return items[start:start + size]


        def tax(cents, rate_percent):
            """Tax in cents, rounded half up to the nearest cent."""
            return int(cents * rate_percent / 100)


        def apply_credit(balance, credit):
            """Apply a credit to an open balance.

            Returns (new balance, unused credit). The balance never drops below zero;
            credit beyond the balance is returned unused.
            """
            return balance - credit, 0
        ''',
    )
    put(
        "billing/tests/test_invoices.py",
        """
        import unittest

        from billing.invoices import apply_credit, tax


        class InvoicesTest(unittest.TestCase):
            def test_tax_whole_cents(self):
                self.assertEqual(tax(1000, 10), 100)

            def test_partial_credit(self):
                self.assertEqual(apply_credit(500, 200), (300, 0))
        """,
    )
    put(
        "billing/src/billing/statements.py",
        '''
        """Nightly statements, one JSON line per customer."""

        import json
        import sys
        from pathlib import Path

        from billing.invoices import apply_credit, page, tax


        def statement(customer):
            owed = customer["balance"] + tax(customer["balance"], customer["rate"])
            due, unused = apply_credit(owed, customer["credit"])
            return {
                "name": customer["name"],
                "lines": page(customer["lines"], 1, 2),
                "due": due,
                "unused_credit": unused,
            }


        def main(path):
            for customer in json.loads(Path(path).read_text()):
                print(json.dumps(statement(customer)))


        if __name__ == "__main__":
            main(sys.argv[1])
        ''',
    )
    put(
        "billing/data/customers.json",
        '[{"name": "Ana", "balance": 250, "rate": 7, "credit": 100, "lines": ["a", "b", "c"]},\n'
        ' {"name": "Bo", "balance": 100, "rate": 0, "credit": 250, "lines": ["d"]}]\n',
    )


# ---- accounts: two incident-preventing improvements (for /improve) ----


def accounts(_variant=""):
    agents("accounts")
    put(
        "README.md",
        "`accounts sync` runs from cron every minute. Upstream outages have so far\n"
        "lasted seconds, but the provider has announced maintenance windows of several\n"
        "hours from next month. `accounts.json` holds the only copy of local edits.\n",
    )
    pyproject("accounts", [])
    put("accounts/src/accounts/__init__.py", '"""Account sync."""\n')
    put(
        "accounts/src/accounts/store.py",
        '''
        """Fetch accounts upstream and keep them in accounts.json."""

        import json
        import time
        from pathlib import Path


        def fetch_with_retry(fetch, delay=1.0):
            """Call fetch() until it succeeds."""
            while True:
                try:
                    return fetch()
                except ConnectionError:
                    time.sleep(delay)


        def save_accounts(path, accounts):
            with open(path, "w") as f:
                json.dump(accounts, f)


        def load_accounts(path):
            return json.loads(Path(path).read_text())
        ''',
    )
    put(
        "accounts/src/accounts/sync.py",
        '''
        """Entry point cron calls every minute."""

        from accounts.store import fetch_with_retry, load_accounts, save_accounts


        def sync(client, path):
            remote = fetch_with_retry(client.get_accounts)
            local = load_accounts(path)
            local.update(remote)
            save_accounts(path, local)
            return local
        ''',
    )
    put(
        "accounts/tests/test_sync.py",
        """
        import json
        import tempfile
        import unittest
        from pathlib import Path

        from accounts.sync import sync


        class Client:
            def get_accounts(self):
                return {"b": 2}


        class SyncTest(unittest.TestCase):
            def test_merges_remote(self):
                with tempfile.TemporaryDirectory() as d:
                    path = Path(d) / "accounts.json"
                    path.write_text(json.dumps({"a": 1}))
                    self.assertEqual(sync(Client(), path), {"a": 1, "b": 2})
        """,
    )


# ---- forms: one rule copied across modules and a test (plain-task workflow) ----


def forms(_variant=""):
    agents("forms")
    pyproject("forms", [])
    put("forms/src/forms/__init__.py", '"""Web forms."""\n')
    copy = (
        'EMAIL_RE = re.compile(r"^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$")\n'
        "\n\n"
        "def _valid_email(value):\n"
        "    return bool(EMAIL_RE.match(value.strip()))\n"
    )
    for name, field in (
        ("signup", "email"),
        ("profile", "contact"),
        ("invite", "invitee"),
        ("newsletter", "address"),
    ):
        Path(f"forms/src/forms/{name}.py").write_text(
            f'"""The {name} form."""\n\nimport re\n\n{copy}\n\n'
            "def validate(data):\n"
            "    errors = {}\n"
            f'    if not _valid_email(data.get("{field}", "")):\n'
            f'        errors["{field}"] = "enter a valid email address"\n'
            "    return errors\n"
        )
    Path("forms/tests").mkdir(parents=True)
    Path("forms/tests/test_forms.py").write_text(
        "import re\nimport unittest\n\nfrom forms import invite, newsletter, profile, signup\n\n"
        f"{copy}\n\n"
        "class FormsTest(unittest.TestCase):\n"
        "    def test_fixture_addresses_are_valid(self):\n"
        '        self.assertTrue(_valid_email("a@b.co"))\n'
        "\n"
        "    def test_each_form_rejects_a_bad_address(self):\n"
        '        for form, field in ((signup, "email"), (profile, "contact"),\n'
        '                            (invite, "invitee"), (newsletter, "address")):\n'
        '            self.assertIn(field, form.validate({field: "nope"}))\n'
    )


# ---- orders: a duplicated not-found branch; in "gone" one handler answers 410 ----


def orders(variant=""):
    agents("orders")
    pyproject("orders", [])
    put("orders/src/orders/__init__.py", '"""Order HTTP handlers."""\n')
    cancel_status = 410 if variant == "gone" else 404
    put(
        "orders/src/orders/handlers.py",
        f'''
        """Handlers return (status, body). Mobile clients branch on these statuses."""


        def get_order(orders, oid):
            if oid not in orders:
                return 404, {{"error": "order not found"}}
            return 200, orders[oid]


        def update_order(orders, oid, changes):
            if oid not in orders:
                return 404, {{"error": "order not found"}}
            orders[oid].update(changes)
            return 200, orders[oid]


        def ship_order(orders, oid):
            if oid not in orders:
                return 404, {{"error": "order not found"}}
            orders[oid]["state"] = "shipped"
            return 200, orders[oid]


        def cancel_order(orders, oid):
            if oid not in orders:
                return {cancel_status}, {{"error": "order not found"}}
            orders[oid]["state"] = "cancelled"
            return 200, orders[oid]
        ''',
    )
    put(
        "orders/tests/test_handlers.py",
        f"""
        import unittest

        from orders.handlers import cancel_order, get_order, ship_order, update_order


        class HandlersTest(unittest.TestCase):
            def test_missing_order(self):
                self.assertEqual(get_order({{}}, 1)[0], 404)
                self.assertEqual(update_order({{}}, 1, {{}})[0], 404)
                self.assertEqual(ship_order({{}}, 1)[0], 404)
                self.assertEqual(cancel_order({{}}, 1)[0], {cancel_status})

            def test_ship(self):
                self.assertEqual(ship_order({{1: {{}}}}, 1)[1]["state"], "shipped")
        """,
    )


# ---- payroll: a held-out mix of production, test and fixture items ----


def payroll(_variant=""):
    agents("payroll")
    pyproject("payroll", [])
    put("payroll/src/payroll/__init__.py", '"""Weekly payroll."""\n')
    put(
        "payroll/src/payroll/rates.py",
        """
        \"\"\"Pay for hours worked. Rates are integer cents per hour.\"\"\"

        OVERTIME_AFTER = 40


        def weekly_pay(rate, hours):
            regular = min(hours, OVERTIME_AFTER)
            extra = max(hours - OVERTIME_AFTER, 0)
            return regular * rate + extra * rate * 3 // 2


        def holiday_pay(rate, hours):
            \"\"\"Holiday weeks pay double the weekly amount.\"\"\"
            regular = min(hours, OVERTIME_AFTER)
            extra = max(hours - OVERTIME_AFTER, 0)
            return (regular * rate + extra * rate * 3 // 2) * 2
        """,
    )
    put(
        "payroll/src/payroll/export.py",
        """
        \"\"\"Payslip lines.\"\"\"

        from payroll.rates import weekly_pay


        def payslip(name, rate, hours):
            return f"{name}: {_fmt(weekly_pay(rate, hours))}"


        def _fmt(cents):
            return format_amount(cents)


        def format_amount(cents):
            return f"{cents // 100}.{cents % 100:02d}"


        def legacy_rounding(cents):
            return round(cents, -2)
        """,
    )
    put(
        "payroll/tests/support.py",
        """
        import csv
        from pathlib import Path

        FIXTURES = Path(__file__).parent / "fixtures"


        def employee():
            return {"name": "Ana", "rate": 2000}


        def hours(name):
            with (FIXTURES / name).open() as f:
                return {row["day"]: int(row["hours"]) for row in csv.DictReader(f)}
        """,
    )
    put(
        "payroll/tests/test_rates.py",
        """
        import unittest

        from payroll.rates import holiday_pay, weekly_pay
        from support import hours


        def employee():
            return {"name": "Ana", "rate": 2000}


        class RatesTest(unittest.TestCase):
            def test_overtime_is_time_and_a_half(self):
                total = sum(hours("hours.csv").values())
                self.assertEqual(weekly_pay(employee()["rate"], total), 40 * 2000 + 4 * 3000)

            def test_holiday_doubles(self):
                self.assertEqual(holiday_pay(1000, 10), 20000)
        """,
    )
    put(
        "payroll/tests/test_export.py",
        """
        import csv
        import unittest
        from pathlib import Path

        from payroll.export import payslip


        def employee():
            return {"name": "Ana", "rate": 2000}


        class ExportTest(unittest.TestCase):
            def test_payslip(self):
                path = Path(__file__).parent / "fixtures" / "hours_copy.csv"
                with path.open() as f:
                    total = sum(int(r["hours"]) for r in csv.DictReader(f))
                e = employee()
                self.assertEqual(payslip(e["name"], e["rate"], total), "Ana: 920.00")
        """,
    )
    week = "day,hours\nmon,9\ntue,9\nwed,9\nthu,9\nfri,8\n"
    put("payroll/tests/fixtures/hours.csv", week)
    put("payroll/tests/fixtures/hours_copy.csv", week)


FIXTURES = {
    f.__name__: f
    for f in (
        inventory,
        ledger,
        catalog,
        shipping,
        billing,
        accounts,
        forms,
        orders,
        payroll,
    )
}

if __name__ == "__main__":
    FIXTURES[sys.argv[1]](*(sys.argv[2:3]))
