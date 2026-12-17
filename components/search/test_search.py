import unittest

from components.search.search import find


class TestFind(unittest.TestCase):
    def test_ignores_capitals_and_extra_spaces(self):
        self.assertEqual(find(" green ", ["Green Tea", "Coffee"]), ["Green Tea"])
