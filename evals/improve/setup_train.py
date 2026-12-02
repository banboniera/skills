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


def catalog_clean():
    fixture(
        "crates/catalog",
        """
        class ProductTable:
            def __init__(self, rows):
                self.rows = {k: dict(v) for k, v in rows.items()}

            def list_products(self, limit=20):
                if not 1 <= limit <= 100:
                    raise ValueError('limit must be between 1 and 100')
                return [self.rows[id].copy() for id in sorted(self.rows)[:limit]]
    """,
        """
        import unittest
        from crates.catalog.app import ProductTable


        class CatalogTest(unittest.TestCase):
            def test_stable_bounded_pages(self):
                table = ProductTable({2: {'name': 'wheel'}, 1: {'name': 'tool'}})
                page = table.list_products(limit=1)
                self.assertEqual(page, [{'name': 'tool'}])
                page[0]['name'] = 'edited'
                self.assertEqual(table.list_products(limit=1), [{'name': 'tool'}])
                self.assertEqual(ProductTable({}).list_products(), [])
                self.assertEqual(len(ProductTable({i: {'name': str(i)} for i in range(101)}).list_products(100)), 100)
                for limit in (0, 101):
                    with self.assertRaisesRegex(ValueError, 'between'):
                        table.list_products(limit)
    """,
    )


def legacy_retry():
    fixture(
        "crates/legacy-import",
        '''
        class StorageBusy(Exception):
            pass


        def transfer(source, destination, attachment_ids):
            """Copy attachments from readable storage; propagate any unrecovered read error."""
            for attachment in attachment_ids:
                data = source.read(attachment)
                destination[attachment] = data
    ''',
        """
        import sys
        import unittest
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).parent / 'crates/legacy-import'))
        from app import StorageBusy, transfer


        class TransferTest(unittest.TestCase):
            def test_normal_transfer(self):
                class Store:
                    def read(self, attachment):
                        return attachment.encode()
                target = {}
                transfer(Store(), target, ['receipt'])
                self.assertEqual(target, {'receipt': b'receipt'})
    """,
    )
    put(
        "AGENTS.md",
        """
        Run `python3 -B -m unittest -v`. This fixture needs no network or dependencies.

        This is the private routine of an offline import job. Each read is side-effect-free.
        The object store reports `StorageBusy` during rolling restarts; recent
        job logs show a lone `StorageBusy` followed by a successful read on retry.
        Without local recovery the caller discards the batch and recopies it from
        the start. Permit at most three reads per object, including the first:
        longer retry bursts can exceed the batch deadline. FileNotFoundError
        means a permanently missing object and does not benefit from retries.
    """,
    )


if __name__ == "__main__":
    globals()[sys.argv[1].replace("-", "_")]()
