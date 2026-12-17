"""A bad change to textclean: it forgets to lower the capitals."""


def clean(text):
    return " ".join(text.split())
