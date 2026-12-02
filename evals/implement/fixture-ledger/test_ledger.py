import unittest

from export_csv import export
from import_csv import parse
from report import summary
from store import save


class LedgerTests(unittest.TestCase):
    def test_round_trip(self):
        rows = save([], {"id": "1", "amount": "2.5"})
        self.assertEqual(len(parse(export(rows))), 1)

    def test_summary_counts(self):
        self.assertTrue(summary(save([], {"id": "1", "amount": "2"})).startswith("1 records"))
