import unittest

from cad.run import exit_code


class DrawingReviewTests(unittest.TestCase):
    def test_source_disagreement_blocks_strict_on_its_own(self):
        report = {"regression": {"failed": 0}, "source_review": ["HT18"]}
        self.assertEqual(exit_code(report, False), 0)
        self.assertEqual(exit_code(report, True), 1)
