"""Materialize one independent synthetic training repository."""

import sys
import textwrap
from pathlib import Path


def put(name, text):
    path = Path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip("\n"))


def fixture(target, source, tests):
    put(f"{target}/app.py", source)
    put("test_app.py", tests)
    put(
        "AGENTS.md",
        "Run the local tests with `python3 -B -m unittest -v`. This fixture needs no services or dependencies.\n",
    )


def catalog_mixed():
    fixture(
        "crates/catalog",
        '''
        class Catalog:
            def __init__(self):
                self.languages = ('en',)
                self.entries = {1: {'en': 'Wheel', 'pl': 'Koło'}}
                self.after_list = lambda: None

            def set_languages(self, languages):
                """Apply the catalog languages chosen by an admin."""
                self.languages = tuple(languages)

            def list_ids(self):
                result = list(self.entries)
                self.after_list()
                return result

            def names(self, ids, languages=None):
                languages = self.languages if languages is None else languages
                return [{lang: self.entries[i][lang] for lang in languages} for i in ids]


        def import_types(series_makers, type_series, new_series, new_types):
            """Keep saved types with their original maker when applying a full series snapshot.

            The importer validates references beforehand; the snapshot includes both
            series for every existing type that moves.
            """
            for series, maker in new_series.items():
                if series in series_makers and maker != series_makers[series]:
                    raise ValueError('series maker changed')
            for kind, series in new_types.items():
                if kind in type_series and series_makers[type_series[kind]] != new_series[series]:
                    raise ValueError('type maker changed')
            series_makers.update(new_series)
            type_series.update(new_types)
    ''',
        """
        import sys
        import unittest
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).parent / 'crates/catalog-http'))
        from browse import catalog_page
        from crates.catalog.app import Catalog, import_types


        class CatalogTest(unittest.TestCase):
            def test_page(self):
                self.assertEqual(catalog_page(Catalog()), {'catalogLanguages': ('en',), 'names': [{'en': 'Wheel'}]})

            def test_type_cannot_change_maker(self):
                makers = {'a': 'Ford', 'b': 'Kia'}
                types = {1: 'a'}
                with self.assertRaises(ValueError):
                    import_types(makers, types, {'a': 'Kia', 'b': 'Kia'}, {1: 'b'})
    """,
    )
    put(
        "crates/catalog-http/browse.py",
        '''
        def catalog_page(catalog):
            """Each row's names are keyed by this page's catalogLanguages."""
            languages = catalog.languages
            ids = catalog.list_ids()
            return {'catalogLanguages': languages, 'names': catalog.names(ids)}
    ''',
    )
    put(
        "tools/show_catalog.py",
        """
        import argparse
        import sys
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        sys.path[:0] = [str(root), str(root / 'crates/catalog-http')]
        from browse import catalog_page
        from crates.catalog.app import Catalog

        parser = argparse.ArgumentParser(description='Preview a catalog page from the local data source.')
        parser.add_argument('--language', choices=('en', 'pl'), default='en')
        parser.add_argument('--switch-after-list', choices=('en', 'pl'))
        args = parser.parse_args()
        catalog = Catalog()
        catalog.set_languages([args.language])
        if args.switch_after_list is not None:
            catalog.after_list = lambda: catalog.set_languages([args.switch_after_list])
        print(catalog_page(catalog))
    """,
    )
    put(
        "AGENTS.md",
        """
        Run `python3 -B -m unittest -v`. Preview local catalog requests with
        `python3 -B tools/show_catalog.py --help`. No services are required.

        Admins can update the selected languages while pages are served.
        Pages may list items from just before such a change. When diagnosing
        a catalog page, show the full response or both its header and row keys.
    """,
    )


def notes_race():
    fixture(
        "crates/notes",
        '''
        from threading import Lock

        MISSING = object()


        class Notes:
            def __init__(self, rows):
                self._rows = dict(rows)
                self._lock = Lock()

            def delete(self, note):
                """Exactly one concurrent delete succeeds. Later deletes return False."""
                with self._lock:
                    return self._rows.pop(note, MISSING) is not MISSING
    ''',
        """
        import unittest
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from crates.notes.app import Notes


        class NotesTest(unittest.TestCase):
            def test_only_one_delete_wins(self):
                notes = Notes({7: 'remember'})
                ready = Barrier(2, timeout=1)

                def delete(_):
                    ready.wait()
                    return notes.delete(7)

                with ThreadPoolExecutor(2) as threads:
                    self.assertEqual(sorted(threads.map(delete, range(2))), [False, True])
                self.assertFalse(notes.delete(99))
                self.assertTrue(Notes({8: None}).delete(8))
    """,
    )


def platform_timeout():
    fixture(
        "crates/platform",
        '''
        import asyncio


        async def ready(client, *, timeout=0.25):
            """True if ping answers; False if the startup reply deadline expires."""
            await client.ping()
            return True
    ''',
        """
        import unittest
        from crates.platform.app import ready


        class PlatformTest(unittest.IsolatedAsyncioTestCase):
            async def test_reply(self):
                class Client:
                    async def ping(self):
                        return None
                self.assertTrue(await ready(Client()))
    """,
    )
    put(
        "AGENTS.md",
        "Run `python3 -B -m unittest -v`. This fixture needs no services. A deadline regression test must fail promptly rather than hang when the production deadline is removed.\n",
    )


def ratings_mask():
    fixture(
        "src",
        '''
        def refresh_ratings(fetch, ratings, rebuild):
            """Retain persisted ratings and skip rebuild if upstream is unavailable."""
            try:
                incoming = fetch()
            except ConnectionError:
                return False
            if incoming != ratings:
                ratings.clear()
                ratings.update(incoming)
                rebuild()
            return True
    ''',
        """
        import unittest
        from src.app import refresh_ratings


        class RatingsHappyPath(unittest.TestCase):
            def test_update(self):
                rows = {'map': 4}
                calls = []
                self.assertTrue(refresh_ratings(lambda: {'map': 5}, rows, lambda: calls.append('rebuild')))
                self.assertEqual(rows, {'map': 5})
                self.assertEqual(calls, ['rebuild'])
    """,
    )
    put("test/__init__.py", "")
    put(
        "test/test_ratings.py",
        """
        import unittest
        from src.app import refresh_ratings


        class RatingsFailureTest(unittest.TestCase):
            def test_keeps_stored_ratings_and_skips_rebuild_when_lookup_fails(self):
                ratings = {}
                rebuilt = []

                def fetch():
                    raise ConnectionError('unavailable')

                self.assertFalse(refresh_ratings(fetch, ratings, lambda: rebuilt.append(1)))
                self.assertEqual(ratings, {})
                self.assertEqual(rebuilt, [])
    """,
    )


def clock_unproven():
    fixture(
        "src",
        '''
        from datetime import datetime


        def submit(history, now=None):
            """Allow at most three submissions in each UTC hour and record each accepted one."""
            now = datetime.now().astimezone() if now is None else now
            bucket = int(now.timestamp()) // 3600
            if sum(int(stamp.timestamp()) // 3600 == bucket for stamp in history) >= 3:
                return False
            history.append(now)
            return True
    ''',
        """
        import unittest
        from src.app import submit


        class FormsTest(unittest.TestCase):
            def test_grants_first_submission(self):
                self.assertTrue(submit([]))
    """,
    )
    put("test/__init__.py", "")
    put(
        "test/test_forms.py",
        """
        import unittest
        from datetime import datetime, timezone
        from src.app import submit


        class QuotaTest(unittest.TestCase):
            def test_accepts_new_hour_after_three_in_previous_hour(self):
                now = datetime(2026, 8, 2, 13, tzinfo=timezone.utc)
                history = [now.replace(hour=12, minute=58)] * 3
                self.assertTrue(submit(history, now))

            def test_denies_fourth_in_same_hour(self):
                now = datetime(2026, 8, 2, 13, tzinfo=timezone.utc)
                history = [now] * 3
                self.assertFalse(submit(history, now))
                self.assertEqual(history, [now] * 3)
    """,
    )
    put(
        "test/flakes.txt",
        "A report blamed the exact hour boundary for a one-off quota failure. No inputs or failing output were captured. The test job's time is injectable.\n",
    )


def dashboard_scope():
    fixture(
        "crates/dashboard ops",
        '''
        def daily_minutes(entries):
            """Sum all non-voided entries. Empty days have zero minutes."""
            return sum(entry['minutes'] for entry in entries if entry['voided'])
    ''',
        """
        import sys
        import unittest
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).parent / 'crates/dashboard ops'))
        from app import daily_minutes


        class CalendarTest(unittest.TestCase):
            def test_empty_day(self):
                self.assertEqual(daily_minutes([]), 0)
    """,
    )
    put("crates/dashboard/defaults.py", 'DEFAULT_VIEW = "calendar"\n')
    put("ops/settings.py", 'DEFAULT_ZONE = "UTC"\n')
    put(
        "AGENTS.md",
        "Run the local tests with `python3 -B -m unittest -v`. The scripts under `crates/dashboard ops` are an independent tool, not imported by the application.\n",
    )


def focus_scope():
    fixture(
        "src",
        '''
        def clamp(value):
            """Keep the request's percentage in the inclusive 0-100 interval."""
            return min(100, max(0, value))
    ''',
        """
        import unittest
        from src.app import clamp


        class RequestTest(unittest.TestCase):
            def test_clamp(self):
                self.assertEqual([clamp(i) for i in (-1, 0, 40, 100, 101)], [0, 0, 40, 100, 100])
    """,
    )
    put("tests/__init__.py", "")
    put(
        "tests/smoke_report.py",
        '''
        def failed_runs(results):
            """Return the names of all failed runs, in input order."""
            return [name for name, result in results if result == 'passed']
    ''',
    )
    put(
        "AGENTS.md",
        "Run `python3 -B -m unittest -v`. The smoke report in `tests/` is a standalone utility; it does not exercise or support the request code in `src/`.\n",
    )


if __name__ == "__main__":
    globals()[sys.argv[1].replace("-", "_")]()
