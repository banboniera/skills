import unittest

from orders.parsing import load_rows


class LoadRowsTest(unittest.TestCase):
    def test_skips_lines_without_quantity(self):
        self.assertEqual(
            load_rows(["AB12, 3", "CD34,", "EF56"]),
            [("AB12", 3)],
        )


if __name__ == "__main__":
    unittest.main()
