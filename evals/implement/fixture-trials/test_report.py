import unittest

from trial_report import report


class TrialReportTests(unittest.TestCase):
    def test_passes(self):
        self.assertEqual(report()["passed"], 1)
