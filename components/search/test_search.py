import unittest

from components.search.search import find, find_one

MENU = ["Green Tea", "Masala Chai", "Lemon Tea", "Coffee"]


class TestFind(unittest.TestCase):
    def test_ignores_capitals_and_extra_spaces(self):
        self.assertEqual(find(" green ", ["Green Tea", "Coffee"]), ["Green Tea"])


class TestFindOne(unittest.TestCase):
    def test_part_of_a_name_is_enough_when_only_one_matches(self):
        self.assertEqual(find_one("green", MENU), ("Green Tea", ["Green Tea"]))

    def test_exact_name_wins(self):
        self.assertEqual(find_one("  lemon TEA ", MENU), ("Lemon Tea", ["Lemon Tea"]))

    def test_several_matches_ask_which_one(self):
        self.assertEqual(find_one("tea", MENU), (None, ["Green Tea", "Lemon Tea"]))

    def test_no_match(self):
        self.assertEqual(find_one("red", MENU), (None, []))

    def test_blank_matches_nothing(self):
        self.assertEqual(find_one("   ", MENU), (None, []))
