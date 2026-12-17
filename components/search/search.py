"""Finds items by name. Needs textclean."""

from components.textclean.textclean import clean


def find(query, items):
    return [item for item in items if clean(query) in clean(item)]
