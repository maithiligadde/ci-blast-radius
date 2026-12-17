import unittest

from components.textclean.textclean import clean


class TestClean(unittest.TestCase):
    def test_removes_extra_spaces_and_keeps_capitals(self):
        self.assertEqual(clean("  Green   TEA "), "Green TEA")
