import unittest

from catalog import wheel_label
from customers import display_name, list_vehicles, lookup
from import_wheels import import_one
from search import first_page, next_page, read_filter
from workshop import fiscal_status


class AdminTests(unittest.TestCase):
    def test_customer_name(self):
        self.assertEqual(display_name({"name": " Ada "}), "Ada")

    def test_customer_search_by_name(self):
        row = dict(name="Ada", phone="555", plate="ABC012", email="me@example.test")
        self.assertEqual(lookup([row], "ada"), [row])

    def test_vehicle_exclusive_filters(self):
        with self.assertRaises(ValueError):
            list_vehicles([], 1, 2)

    def test_explicit_filter(self):
        self.assertEqual(read_filter({"filter": {"active": True}}), {"active": True})

    def test_explicit_page(self):
        rows = [2, 1]
        body = {"sort": ["descending"]}
        first, cursor = first_page(rows, body)
        self.assertEqual(first, 2)
        self.assertEqual(next_page(rows, body, cursor), 1)

    def test_model_import(self):
        row = {"model": " A1 "}
        self.assertEqual(import_one(row)["name"], "A1")
        self.assertEqual(wheel_label(row), "A1")

    def test_fiscal_status(self):
        self.assertEqual(fiscal_status("abc")["kind"], "fiscal-printer")
