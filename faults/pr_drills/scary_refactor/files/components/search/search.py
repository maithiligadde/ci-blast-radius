"""Finds items by name, ignoring spaces and capitals. Needs textclean.

Customers type names loosely ("  green TEA"), so every comparison is made on
cleaned text.
"""

from components.textclean.textclean import clean


def _matches(wanted, item):
    """True if the cleaned query appears anywhere in the item's cleaned name."""
    return wanted in clean(item)


def find(query, items):
    """Every item whose name contains the query, in the order given."""
    wanted = clean(query)
    return [item for item in items if _matches(wanted, item)]


def find_one(query, items):
    """Pick the one item a customer means, or say which ones they might mean.

    Returns (item, choices). An exact name wins; otherwise a single match is
    enough. Several matches give no item and the list to choose from.
    """
    wanted = clean(query)
    exact = [item for item in items if clean(item) == wanted]
    if exact:
        return exact[0], exact
    if not wanted:
        return None, []
    found = find(query, items)
    if len(found) == 1:
        return found[0], found
    return None, found
