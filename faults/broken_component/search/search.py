"""A bad change to search: it stops cleaning the text it compares."""


def find(query, items):
    return [item for item in items if query in item]
