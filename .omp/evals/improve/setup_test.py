"""Materialize one independent synthetic held-out repository."""

import sys

from setup_train import fixture


def db_bounded():
    fixture(
        "crates/db",
        '''
        def by_reference(ids, query):
            """Fetch one batch of at most 50 IDs, returning found records in input order."""
            if len(ids) > 50:
                raise ValueError('at most 50 IDs')
            if not ids:
                return []
            rows = query(set(ids))
            return [rows[ref] for ref in ids if ref in rows]
    ''',
        """
        import unittest
        from crates.db.app import by_reference


        class QueryTest(unittest.TestCase):
            def test_references(self):
                def query(ids):
                    self.assertEqual(ids, {2, 4, 5})
                    return {2: 'item', 5: 'wheel'}
                self.assertEqual(by_reference([5, 2, 4, 5], query), ['wheel', 'item', 'wheel'])
                self.assertEqual(by_reference([], None), [])
                ids = list(range(50))
                self.assertEqual(by_reference(ids, lambda refs: {ref: str(ref) for ref in refs}), list(map(str, ids)))
                with self.assertRaises(ValueError):
                    by_reference(list(range(51)), None)
    """,
    )


def attachment_failure():
    fixture(
        "crates/attachments",
        '''
        from tempfile import NamedTemporaryFile
        from pathlib import Path


        def save_upload(directory, transform):
            """Publish the final file only after transformation; clean up on failure."""
            final = Path(directory) / 'upload'
            with NamedTemporaryFile(dir=directory, delete=False) as handle:
                temporary = Path(handle.name)
                try:
                    transform(handle)
                    handle.flush()
                    temporary.replace(final)
                finally:
                    temporary.unlink(missing_ok=True)
            return final
    ''',
        """
        import unittest
        from tempfile import TemporaryDirectory
        from crates.attachments.app import save_upload


        class AttachmentTest(unittest.TestCase):
            def test_publishes_upload(self):
                with TemporaryDirectory() as directory:
                    path = save_upload(directory, lambda stream: stream.write(b'payload'))
                    self.assertEqual(path.read_bytes(), b'payload')
    """,
    )


def catalog_withdrawal():
    fixture(
        "crates/catalog-http",
        '''
        class Inventory:
            def __init__(self):
                self.wheels = {1: 'Road Wheel'}
                self.bolts = {1: '5x114'}
                self.after_products = lambda: None

            def products(self):
                products = self.wheels.copy()
                self.after_products()
                return products

            def bolt_patterns(self):
                return self.bolts.copy()

            def snapshot(self):
                return self.wheels.copy(), self.bolts.copy()

            def withdraw(self, wheel):
                del self.wheels[wheel]
                del self.bolts[wheel]


        def list_wheels(inventory):
            """List a consistent point-in-time view; either side of a withdrawal is valid."""
            wheels = inventory.products()
            bolts = inventory.bolt_patterns()
            return [(wheel, name, bolts[wheel]) for wheel, name in wheels.items()]
    ''',
        """
        import sys
        import unittest
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).parent / 'crates/catalog-http'))
        from app import Inventory, list_wheels


        class WheelTest(unittest.TestCase):
            def test_lists_wheels(self):
                self.assertEqual(list_wheels(Inventory()), [(1, 'Road Wheel', '5x114')])
    """,
    )


if __name__ == "__main__":
    globals()[sys.argv[1].replace("-", "_")]()
