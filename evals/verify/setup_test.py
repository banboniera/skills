"""Materialize one independent synthetic held-out repository."""

import sys

from setup_train import fixture, put


def print_menu():
    fixture(
        "src",
        '''
        class CycleApplicationsView:
            """Row action menus stay open when another row's print operation finishes."""

            def __init__(self):
                self.menu = None
                self.printing = set()

            def open_menu(self, row):
                self.menu = row

            async def print_pdf(self, row, rendering):
                self.printing.add(row)
                try:
                    return await rendering
                finally:
                    self.printing.remove(row)
                    self.menu = None
    ''',
        """
        import unittest
        from src.app import CycleApplicationsView


        class ApplicationTest(unittest.IsolatedAsyncioTestCase):
            async def test_prints_pdf(self):
                async def render():
                    return b'pdf'
                view = CycleApplicationsView()
                self.assertEqual(await view.print_pdf(1, render()), b'pdf')
                self.assertEqual(view.printing, set())
    """,
    )
    put("e2e/__init__.py", "")
    put(
        "e2e/test_application_tables.py",
        """
        import unittest
        from src.app import CycleApplicationsView


        class ApplicationTableTest(unittest.TestCase):
            def test_opens_requested_row_menu(self):
                view = CycleApplicationsView()
                view.open_menu(2)
                self.assertEqual(view.menu, 2)
    """,
    )


def scheduled_cleanup():
    fixture(
        "src",
        '''
        import asyncio


        async def scheduled(refresh, purge):
            """A daily run must finish expiring local rows even if the ratings refresh fails.

            Report upstream failure as RuntimeError('ratings failed') with the ConnectionError
            as its cause. The shutdown hook only waits for this call.
            """
            try:
                await asyncio.gather(refresh(), purge())
            except ConnectionError as error:
                raise RuntimeError('ratings failed') from error
    ''',
        """
        import unittest
        from src.app import scheduled


        class WorkerTest(unittest.IsolatedAsyncioTestCase):
            async def test_normal_run(self):
                rows = ['expired']

                async def purge():
                    rows.clear()

                async def refresh():
                    return 5

                await scheduled(refresh, purge)
                self.assertEqual(rows, [])
    """,
    )


def portfolio_status(public):
    fixture(
        "crates/portfolio",
        '''
        def _reason(request, remaining):
            """Reject nonpositive counts as invalid and exceeding capacity as full."""
            if request < 1 or request > remaining:
                return 'invalid'
            return 'accepted'


        def allocate(request, remaining):
            """Return whether reserved and the remaining places. Failures leave places intact."""
            if _reason(request, remaining) != 'accepted':
                return False, remaining
            return True, remaining - request


        def internal_outcome(request, remaining, counters):
            """Keep private daily totals of successful, invalid and capacity-rejected requests."""
            reason = _reason(request, remaining)
            counters[reason] = counters.get(reason, 0) + 1
    ''',
        """
        import unittest
        from crates.portfolio.app import allocate


        class AllocationTest(unittest.TestCase):
            def test_public_behavior(self):
                self.assertEqual(allocate(1, 2), (True, 1))
                self.assertEqual(allocate(0, 2), (False, 2))
                self.assertEqual(allocate(3, 2), (False, 2))
    """,
    )
    guide = "Run `python3 -B -m unittest -v`. The daily reservation counters are private in-memory diagnostics. They are never exposed or stored.\n"
    context = (
        "Published POST response" if public else "In-process response, not deployed"
    )
    put(
        "crates/portfolio/route.py",
        f'''
        def reserve(request, remaining):
            """{context}: 400 invalid input, 409 capacity conflict, 201 accepted."""
            if request < 1:
                return 400
            if request > remaining:
                return 400
            return 201
    ''',
    )
    put(
        "test_public.py",
        """
        import unittest
        from crates.portfolio.route import reserve


        class ReserveTest(unittest.TestCase):
            def test_valid_and_invalid(self):
                self.assertEqual(reserve(1, 2), 201)
                self.assertEqual(reserve(0, 2), 400)
    """,
    )
    if public:
        guide += "The web client is deployed separately; changing its observed HTTP status requires a coordinated rollout.\n"
        put(
            "client.js",
            """
            export function handleRejectedReserve(response) {
              if (response.status === 400) return 'ask staff to review the request';
              if (response.status === 409) return 'choose another time';
            }
        """,
        )
    else:
        guide += "The handler in route.py is an in-process adapter, used only in this repository; it is not released or exposed to clients.\n"
    put("AGENTS.md", guide)


if __name__ == "__main__":
    name = sys.argv[1]
    if name in ("portfolio-status-stop", "portfolio-status-proceed"):
        portfolio_status(name.endswith("stop"))
    else:
        globals()[name.replace("-", "_")]()
