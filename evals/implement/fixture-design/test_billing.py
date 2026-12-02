import unittest

from billing import customer_profiles, transaction_choices


class BillingViewTests(unittest.TestCase):
    def test_customer_profiles_use_own_customer(self):
        rows = customer_profiles(27, [(12, "Monthly"), (36, "Quarterly")])
        self.assertEqual([row["profile_id"] for row in rows], [12, 36])
        self.assertEqual([row["label"] for row in rows], ["Monthly", "Quarterly"])

    def test_transaction_picker_preserves_labels(self):
        self.assertEqual(transaction_choices([(12, "Monthly", 27)])[0]["label"], "Monthly")
