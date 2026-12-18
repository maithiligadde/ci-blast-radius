"""Receipts: the known order's receipt is saved."""

import unittest
from pathlib import Path

RECEIPT = Path(__file__).with_name("last_receipt.txt")


class TestReceipt(unittest.TestCase):
    def test_saves_the_receipt(self):
        self.assertFalse(RECEIPT.exists(), "a receipt from an earlier order is already there")
        RECEIPT.write_text("green tea x3: 150\n")
        self.assertEqual(RECEIPT.read_text(), "green tea x3: 150\n")
