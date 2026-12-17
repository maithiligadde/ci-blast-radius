"""Writes the email that carries an invoice. Needs invoices."""

from components.invoices.invoices import invoice_line


def email_body(name, item, price, quantity):
    return f"Hello {name}, your order: {invoice_line(item, price, quantity)}"
