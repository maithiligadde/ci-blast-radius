import unittest

from components.email.email_text import email_body


class TestEmailBody(unittest.TestCase):
    def test_includes_the_invoice_line(self):
        self.assertEqual(
            email_body("Asha", "Green TEA", 50, 3),
            "Hello Asha, your order: green tea x3: 150",
        )
