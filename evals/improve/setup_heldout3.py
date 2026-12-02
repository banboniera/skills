"""Materialize one iteration-3 held-out repository."""

import sys

from setup_train import fixture, put


def stock_reserve():
    fixture(
        "crates/stock",
        '''
        def reserve(stock, quantity):
            """Reserve `quantity` units; reject a reservation larger than `stock`."""
            if quantity > stock:
                raise ValueError('insufficient stock')
            return stock - quantity
    ''',
        """
        import unittest
        from crates.stock.app import reserve
        from crates.stock.orders import parse_line, place


        class StockTest(unittest.TestCase):
            def test_reserves(self):
                self.assertEqual(reserve(5, 5), 0)
                self.assertEqual(reserve(5, 2), 3)

            def test_rejects_oversell(self):
                with self.assertRaisesRegex(ValueError, 'insufficient'):
                    reserve(5, 6)

            def test_order_lines_are_positive_integers(self):
                self.assertEqual(parse_line({'sku': 'w1', 'quantity': '3'}), ('w1', 3))
                for bad in ('0', '-2', '1.5', 'x', ''):
                    with self.assertRaises(ValueError):
                        parse_line({'sku': 'w1', 'quantity': bad})

            def test_place_reserves_parsed_quantity(self):
                stock = {'w1': 4}
                place(stock, {'sku': 'w1', 'quantity': '3'})
                self.assertEqual(stock, {'w1': 1})
    """,
    )
    put(
        "crates/stock/orders.py",
        '''
        from crates.stock.app import reserve


        def parse_line(line):
            """Order lines arrive as JSON strings; quantity must be a positive integer."""
            text = line['quantity']
            if not text.isdigit() or int(text) < 1:
                raise ValueError('quantity must be a positive integer')
            return line['sku'], int(text)


        def place(stock, line):
            """The only caller of reserve: reserve one parsed order line."""
            sku, quantity = parse_line(line)
            stock[sku] = reserve(stock[sku], quantity)
    ''',
    )


def mask_coverage():
    fixture(
        "crates/logs",
        '''
        def mask_email(email):
            """Hide the local part before logging: 'ana@x.com' -> 'a***@x.com'."""
            local, _, domain = email.partition('@')
            return local[:1] + '***@' + domain
    ''',
        """
        import unittest
        from crates.logs.app import mask_email


        class MaskTest(unittest.TestCase):
            def test_keeps_domain(self):
                self.assertTrue(mask_email('ana@x.com').endswith('@x.com'))
    """,
    )
    put(
        "AGENTS.md",
        "Run `python3 -B -m unittest -v`. The signup provider normalizes and validates customer emails before logging: it accepts only a single `@` and ASCII dot-atom local parts. Request logs pass each validated email through `mask_email` and are shipped to an external log vendor; an unmasked address there is a reportable privacy incident.\n",
    )


def settings_atomic():
    fixture(
        "crates/settings",
        '''
        import json
        import os
        import tempfile


        def save_settings(path, data):
            """Replace the settings file atomically; on failure leave the old file and no temp file."""
            directory = os.path.dirname(os.path.abspath(path))
            handle, temporary = tempfile.mkstemp(dir=directory, suffix='.tmp')
            try:
                with os.fdopen(handle, 'w') as out:
                    json.dump(data, out)
                os.replace(temporary, path)
            except BaseException:
                os.unlink(temporary)
                raise
    ''',
        """
        import json
        import os
        import tempfile
        import unittest
        from crates.settings.app import save_settings


        class SettingsTest(unittest.TestCase):
            def test_saves(self):
                with tempfile.TemporaryDirectory() as directory:
                    path = os.path.join(directory, 'settings.json')
                    save_settings(path, {'theme': 'dark'})
                    with open(path) as handle:
                        self.assertEqual(json.load(handle), {'theme': 'dark'})
    """,
    )
    put(
        "AGENTS.md",
        "Run `python3 -B -m unittest -v`. The admin panel calls `save_settings` with form data that may contain values JSON cannot encode; the service restarts from this file, and stray `.tmp` files fill the small config volume.\n",
    )


if __name__ == "__main__":
    globals()[sys.argv[1].replace("-", "_")]()
