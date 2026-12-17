"""Release: search lowers capitals itself, now that textclean keeps them."""

from components.textclean.textclean import clean


def find(query, items):
    return [item for item in items if clean(query).lower() in clean(item).lower()]
