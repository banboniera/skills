import unittest

from role_picker import choices


class RolePickerTests(unittest.TestCase):
    def test_display_title(self):
        self.assertEqual(choices(["view_orders"])[0]["title"], "View orders")
