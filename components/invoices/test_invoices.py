import unittest

from components.invoices.invoices import invoice_line


class TestInvoiceLine(unittest.TestCase):
    def test_shows_item_quantity_and_total(self):
        self.assertEqual(invoice_line("Green  TEA", 50, 3), "green tea x3: 150")
