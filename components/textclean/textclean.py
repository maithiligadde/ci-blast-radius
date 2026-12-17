"""Tidies text that people type in."""


def clean(text):
    return " ".join(text.split()).lower()
