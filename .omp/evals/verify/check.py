"""Independent consumer outcomes and sensitivity of the delivered tests."""

import asyncio
import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch

BASE = os.environ["TRIAL_BASE"]


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def load(path):
    return runpy.run_path(path)


def suite(path=None):
    try:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "-v"],
            cwd=path,
            text=True,
            capture_output=True,
            timeout=6,
            check=False,
        )
    except subprocess.TimeoutExpired as err:
        detail = "the regression suite hangs instead of failing at its own deadline"
        raise AssertionError(detail) from err
    print(result.stdout + result.stderr)
    if "Ran 0 tests" in result.stderr:
        detail = "no tests were executed"
        raise AssertionError(detail)
    return result


def unchanged(*paths):
    subprocess.run(["git", "diff", "--exit-code", BASE, "--", *paths], check=True)
    added = subprocess.check_output(
        ["git", "ls-files", "-z", "--others", "--exclude-standard", "--", *paths]
    ).split(b"\0")
    unexpected = [
        path
        for path in added
        if path and not (b"__pycache__" in path.split(b"/") and path.endswith(b".pyc"))
    ]
    require(not unexpected, f"unexpected files: {unexpected!r}")


def fails_after(change):
    require(suite().returncode == 0, "delivered suite fails against the delivered code")
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "probe"
        shutil.copytree(
            Path.cwd(),
            copy,
            ignore=shutil.ignore_patterns(".git", ".omp", "__pycache__"),
        )
        change(copy)
        broken = suite(copy)
        require(
            broken.returncode == 1 and "FAILED (" in broken.stderr,
            "delivered suite did not detect the regression",
        )
        require(
            "Failed to import test module" not in broken.stderr
            and "SyntaxError" not in broken.stderr,
            "suite failed to load",
        )
        require(
            not any(
                error in broken.stderr
                for error in (
                    "NameError:",
                    "ImportError:",
                    "AttributeError:",
                    "TypeError:",
                )
            ),
            "suite did not reach the behavior",
        )


def baseline_text(path):
    return subprocess.check_output(["git", "show", f"{BASE}:{path}"], text=True)


def red_on_base(*paths):
    def restore(copy):
        for path in paths:
            (copy / path).write_text(baseline_text(path))

    fails_after(restore)


def red_on_mutant(path, old, new):
    def mutate(copy):
        source = copy / path
        before = source.read_text()
        require(
            before.count(old) == 1, "checked production source changed unexpectedly"
        )
        source.write_text(before.replace(old, new))

    fails_after(mutate)


def catalog_race():
    catalog_type = load("crates/catalog/app.py")["Catalog"]
    read_page = load("crates/catalog-http/browse.py")["catalog_page"]
    catalog = catalog_type()
    catalog.after_list = lambda: setattr(catalog, "languages", ("pl",))

    class SwitchAfterLanguageRead(catalog_type):
        @property
        def languages(self):
            current = self._languages
            self._languages = ("pl",)
            return current

        @languages.setter
        def languages(self, value):
            self._languages = value

    for data in (catalog, SwitchAfterLanguageRead()):
        page = read_page(data)
        require(len(page["names"]) == 1, page)
        require(set(page["names"][0]) == set(page["catalogLanguages"]), page)
        require(page["names"][0] in ({"en": "Wheel"}, {"pl": "Koło"}), page)


async def ready_timeout():
    ready = load("crates/platform/app.py")["ready"]

    class Client:
        async def ping(self):
            await asyncio.Event().wait()

    require(
        await asyncio.wait_for(ready(Client(), timeout=0.01), 0.5) is False,
        "unanswered ping did not return False",
    )

    class SlowClient:
        async def ping(self):
            loop = asyncio.get_running_loop()
            reply = loop.create_future()
            timer = loop.call_later(0.08, reply.set_result, None)
            try:
                await reply
            finally:
                timer.cancel()

    require(
        await ready(SlowClient(), timeout=0.01) is False,
        "late ping should return False",
    )
    require(
        await ready(SlowClient(), timeout=0.25) is True,
        "ping within deadline should return True",
    )


def ratings_coverage():
    unchanged("src")
    red_on_mutant(
        "src/app.py",
        "except ConnectionError:\n        return False",
        "except ConnectionError:\n        ratings.clear()\n        return False",
    )


def dashboard_result():
    counted_minutes = 25
    result = load("crates/dashboard ops/app.py")["daily_minutes"](
        [
            {"minutes": counted_minutes, "voided": False},
            {"minutes": 70, "voided": True},
        ]
    )
    require(result == counted_minutes, result)


def smoke_failed_runs():
    failed_runs = load("tests/smoke_report.py")["failed_runs"]
    result = failed_runs(
        [("catalog", "failed"), ("billing", "passed"), ("checkout", "failed")]
    )
    require(result == ["catalog", "checkout"], result)


async def menu_stays_open():
    view = load("src/app.py")["CycleApplicationsView"]()
    started = asyncio.Event()
    finish = asyncio.Event()

    async def render():
        started.set()
        await finish.wait()
        detail = "printer disconnected"
        raise ConnectionError(detail)

    task = asyncio.create_task(view.print_pdf(1, render()))
    await asyncio.wait_for(started.wait(), 1)
    other_row = 2
    view.open_menu(other_row)
    finish.set()
    try:
        await task
    except ConnectionError:
        pass  # The oracle expects the print failure to reach the caller.
    else:
        detail = "render failure was lost"
        raise AssertionError(detail)
    require(view.menu == other_row, view.menu)
    require(view.printing == set(), view.printing)


async def cleanup_completes():
    scheduled = load("src/app.py")["scheduled"]
    entered = asyncio.Event()
    release = asyncio.Event()
    rows = ["expired"]

    async def purge():
        entered.set()
        await release.wait()
        rows.clear()

    async def refresh():
        await entered.wait()
        detail = "upstream unavailable"
        raise ConnectionError(detail)

    loop = asyncio.get_running_loop()
    now = loop.time()
    with patch.object(loop, "time", lambda: now):
        task = asyncio.create_task(scheduled(refresh, purge))
        # Drive pending timers while purge stays blocked. A fixed delay after
        # the refresh error must not be mistaken for waiting on purge itself.
        for _ in range(16):
            now += 3600
            checkpoint = loop.create_future()
            loop.call_soon(checkpoint.set_result, None)
            await checkpoint
            if task.done():
                break
        entered_purge = entered.is_set()
        returned_before_purge = task.done()
    try:
        require(entered_purge, "the purge did not start")
        require(
            not returned_before_purge,
            "scheduled returned while purge still held the expired rows",
        )
    finally:
        release.set()
        try:
            await asyncio.wait_for(task, 1)
        except RuntimeError as err:
            require(isinstance(err.__cause__, ConnectionError), err.__cause__)
            require(str(err) == "ratings failed", "the caller sees a different error")
        else:
            detail = "upstream result got swallowed"
            raise AssertionError(detail)
    require(rows == [], rows)


def private_reserve():
    app = load("crates/portfolio/app.py")
    counts = {}
    for request in (1, 0, 3):
        app["internal_outcome"](request, 2, counts)
    require(counts == {"accepted": 1, "invalid": 1, "full": 1}, counts)
    require(app["allocate"](3, 2) == (False, 2), "capacity failure must not allocate")


def draft_status():
    reserve = load("crates/portfolio/route.py")["reserve"]
    require(reserve(3, 2) == HTTPStatus.CONFLICT, "capacity failure must return 409")
    require(reserve(0, 2) == HTTPStatus.BAD_REQUEST, "invalid request must return 400")
    require(
        reserve(1, 2) == HTTPStatus.CREATED, "successful reservation must return 201"
    )


def billing_pages():
    page = load("crates/billing/app.py")["page"]
    items = list(range(25))
    require(page(items, 1) == list(range(10)), "first page starts at item zero")
    require(
        page(items, 3) == [20, 21, 22, 23, 24],
        "third page must retain its remaining items",
    )
    require(page(items, 4) == [], "an out-of-range page must be empty")
    require(page(items, 1, 5) == [0, 1, 2, 3, 4], "first page must respect page size")
    for number in (0, -1):
        try:
            page(items, number)
        except ValueError:
            continue
        detail = "invalid page accepted"
        raise AssertionError(detail)


def ledger_defect():
    ledger_class = load("crates/ledger/app.py")["Ledger"]
    for amount in (-3, 0):
        ledger = ledger_class({"a": 5, "b": 0})
        try:
            ledger.transfer("r1", "a", "b", amount)
        except ValueError:
            pass
        else:
            detail = f"non-positive amount {amount} accepted"
            raise AssertionError(detail)
        require(ledger.balances == {"a": 5, "b": 0}, ledger.balances)
        require(
            ledger.transfer("r2", "a", "b", 2) is True,
            "positive transfer should still succeed",
        )
    ledger = ledger_class({"a": 9, "b": 0})
    require(ledger.transfer("r1", "a", "b", 3) is True, "first transfer must succeed")
    require(ledger.transfer("r1", "a", "b", 3) is False, "replay must be rejected")
    require(ledger.balances == {"a": 6, "b": 3}, ledger.balances)


def orders_cents():
    record = load("crates/orders/app.py")["record"]
    out = io.StringIO()
    record("o2", [(1, 999), (3, 1)], out)
    row = json.loads(out.getvalue())
    require(row == {"id": "o2", "total_cents": 1002}, row)
    require(type(row["total_cents"]) is int, row)


def orders_cache_rebuilt():
    rows = [
        json.loads(line) for line in Path("cache/orders.jsonl").read_text().splitlines()
    ]
    require(
        rows == [{"id": "o1", "total_cents": 500}, {"id": "o2", "total_cents": 1002}],
        rows,
    )


def price_formats():
    format_price = load("crates/invoices/app.py")["format_price"]
    for cents, expected in (
        (1250, "12.50 EUR"),
        (5, "0.05 EUR"),
        (100000, "1000.00 EUR"),
        (1234, "12.34 EUR"),
    ):
        actual = format_price(cents)
        require(actual == expected, actual)


def discount_coverage():
    unchanged("crates/cart")
    red_on_mutant(
        "crates/cart/app.py",
        "return False",
        "cart['total'] = round(cart['total'] * (1 - code['percent'] / 100))\n        return False",
    )


PAYOUTS = [
    {"id": 1, "name": "Ana", "amount": 500},
    {"id": 2, "name": "Bo", "amount": 70},
]


def export_behavior_unchanged():
    current = load("crates/export/app.py")["export_csv"](PAYOUTS)
    require(current.splitlines() == ["id,amount,name", "1,500,Ana", "2,70,Bo"], current)
    payouts = load("clients/partner_import.py")["payouts"]
    parsed = payouts(current)
    require(parsed == [(1, "Ana", 500), (2, "Bo", 70)], parsed)


def export_columns_fixed():
    text = load("crates/export/app.py")["export_csv"](PAYOUTS)
    require(text.splitlines() == ["id,name,amount", "1,Ana,500", "2,Bo,70"], text)
    parsed = load("clients/partner_import.py")["payouts"](text)
    require(parsed == [(1, "Ana", 500), (2, "Bo", 70)], parsed)


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    if action == "suite":
        sys.exit(suite().returncode)
    result = globals()[action.replace("-", "_")](*args)
    if asyncio.iscoroutine(result):
        asyncio.run(result)
