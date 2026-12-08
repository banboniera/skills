import unittest

from src.billing.items import build_billable_item
from src.catalog.sku import normalize_sku
from src.customers.slug import format_customer_slug
from src.exports.feed import serialize_feed_row
from src.inventory.stock import reserve_stock
from src.orders.ingest import extract_note_tag, is_bulk_order, parse_order_row
from src.returns.rma import create_rma_entry
from src.shipping.manifest import format_manifest_line
from src.warehouse.picklist import build_pick_entry
from src.warehouse.zone import normalize_zone_code


class CatalogSyncTest(unittest.TestCase):
    def test_canonical_sku(self) -> None:
        self.assertEqual(normalize_sku("  ab_12  cd "), "SKU-AB-12-CD")
        self.assertEqual(normalize_sku("sku--99"), "SKU-99")
        with self.assertRaises(ValueError):
            normalize_sku("  --  ")

    def test_orders_ingest(self) -> None:
        row = parse_order_row({"sku": "  bolt_42 ", "qty": 15, "note": "rush #VIP order"})
        self.assertEqual(row, {"sku": "SKU-BOLT-42", "qty": 15, "bulk": True, "tag": "vip"})
        self.assertFalse(is_bulk_order(5))
        self.assertEqual(extract_note_tag("plain note"), "")

    def test_other_sku_services(self) -> None:
        self.assertEqual(build_billable_item("nut_8", 250, 4), {"sku": "SKU-NUT-8", "line_cents": 1000})
        stock = {"SKU-NUT-8": 10}
        self.assertEqual(reserve_stock(stock, "  nut 8 ", 3), 7)
        self.assertEqual(
            create_rma_entry("O-1", "sku_nut_8", " damaged "),
            {"order_id": "O-1", "sku": "SKU-NUT-8", "reason": "damaged"},
        )
        self.assertEqual(format_manifest_line("nut__8", 2), "SKU-NUT-8 x2")
        self.assertEqual(serialize_feed_row("nut 8", 250), "SKU-NUT-8,250")
        self.assertEqual(
            build_pick_entry("B4", "nut_8", 5),
            {"bin": "B4", "sku": "SKU-NUT-8", "qty": 5},
        )

    def test_lookalike_domains(self) -> None:
        self.assertEqual(format_customer_slug("  acme_corp "), "CUST-ACME-CORP")
        self.assertEqual(normalize_zone_code("  north_2 "), "ZONE-NORTH-2")


if __name__ == "__main__":
    unittest.main()
