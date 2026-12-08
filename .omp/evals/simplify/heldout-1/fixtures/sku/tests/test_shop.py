import unittest

from shop.cart import Cart
from shop.coupons import coupon_percent
from shop.inventory import in_stock
from shop.orders import order_line
from shop.returns import return_request


class ShopTest(unittest.TestCase):
    def test_cart_merges_spellings(self):
        cart = Cart()
        cart.add("ab-12 ")
        cart.add("AB12", 2)
        self.assertEqual(cart.quantity(" Ab-12"), 3)

    def test_order_and_stock_agree(self):
        line = order_line({"sku": " cd-34", "qty": "2"})
        self.assertEqual(line, {"sku": "CD34", "qty": 2})
        self.assertFalse(in_stock(line["sku"]))
        self.assertTrue(in_stock("ab-12"))

    def test_return(self):
        self.assertEqual(return_request("ab-12", " torn ")["sku"], "AB12")

    def test_coupon_keeps_dashes(self):
        self.assertEqual(coupon_percent(" spring-10 "), 10)
        self.assertEqual(coupon_percent("SPRING10"), 0)


if __name__ == "__main__":
    unittest.main()
