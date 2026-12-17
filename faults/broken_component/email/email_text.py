"""A bad change to email: it gets the greeting wrong."""

from components.invoices.invoices import invoice_line


def email_body(name, item, price, quantity):
    return f"Hi {name}, your order: {invoice_line(item, price, quantity)}"
