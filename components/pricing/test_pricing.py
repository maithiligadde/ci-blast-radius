import unittest

from components.pricing.pricing import total


class TestTotal(unittest.TestCase):
    def test_multiplies_price_by_quantity(self):
        self.assertEqual(total(50, 3), 150)
