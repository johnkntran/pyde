import pytest

from pyde.place import split_place


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("notes.txt", ("notes.txt", None, None)),
        ("notes.txt:42", ("notes.txt", 42, None)),
        ("notes.txt:42:7", ("notes.txt", 42, 7)),
        ("src/pyde/editor.py:120", ("src/pyde/editor.py", 120, None)),
        # Only a line, for the file that is open already.
        (":42", ("", 42, None)),
        (":42:7", ("", 42, 7)),
        ("", ("", None, None)),
        # Part of the way through being typed.
        (":", ("", None, None)),
        ("notes:", ("notes", None, None)),
        ("notes.txt:42:", ("notes.txt", 42, None)),
        # As a linter writes it, with a colon before what it has to say.
        ("notes.txt:42:7:", ("notes.txt", 42, 7)),
        # A path on Windows has a colon of its own.
        (r"C:\project\notes.txt", (r"C:\project\notes.txt", None, None)),
        (r"C:\project\notes.txt:42", (r"C:\project\notes.txt", 42, None)),
        (r"C:\project\notes.txt:42:7", (r"C:\project\notes.txt", 42, 7)),
        # What follows a colon is a line only if it is a number.
        ("notes.txt:abc", ("notes.txt:abc", None, None)),
        ("a:1:b", ("a:1:b", None, None)),
        ("several words:3", ("several words", 3, None)),
    ],
)
def test_a_place_is_split_into_what_comes_first_and_a_line_and_column(text, expected):
    assert split_place(text) == expected
