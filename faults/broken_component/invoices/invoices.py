"""A bad change to invoices: it drops the colon before the total."""

from components.pricing.pricing import total
from components.textclean.textclean import clean


def invoice_line(item, price, quantity):
    return f"{clean(item)} x{quantity} {total(price, quantity)}"
