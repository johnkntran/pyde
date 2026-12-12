"""A place in a file, written the way compilers and linters write one: the
file, then a line to go to, and after that perhaps a column, as in
`notes.txt:42` and `notes.txt:42:7`."""

import re

# What comes before may itself have colons in it, as a path on Windows has
# after its drive letter, so the line and column are taken from the end.
_PLACE = re.compile(r"(?P<name>.*?)(?::(?P<line>\d+)(?::(?P<column>\d+))?)?:?")


def split_place(text: str) -> tuple[str, int | None, int | None]:
    """What is written before a line and column, and the two of them, each
    counted from 1. Either is None if it is not given.

    A colon at the very end, with nothing after it yet, is left out too:
    that is someone part of the way through typing a place.
    """
    name, line, column = _PLACE.fullmatch(text).groups()
    return name, line and int(line), column and int(column)
