import unittest

from shop.slug import slugify


class SlugTest(unittest.TestCase):
    def test_spaces(self):
        self.assertEqual(slugify("Summer Sale 2026"), "summer-sale-2026")

    def test_max_length(self):
        self.assertEqual(slugify("abc def", max_length=3), "abc")
