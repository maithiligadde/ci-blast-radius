"""Release: search lowers capitals itself, now that textclean keeps them."""

from components.textclean.textclean import clean


def find(query, items):
    return [item for item in items if clean(query).lower() in clean(item).lower()]


def find_one(query, items):
    """Pick the one item a customer means, or say which ones they might mean.

    Returns (item, choices). An exact name wins; otherwise a single match is
    enough. Several matches give no item and the list to choose from.
    """
    exact = [item for item in items if clean(item) == clean(query)]
    if exact:
        return exact[0], exact
    if not clean(query):
        return None, []
    found = find(query, items)
    return (found[0] if len(found) == 1 else None), found
