"""The marks that a language puts around a comment, for commenting lines out.

Pygments, which colors the code, does not say what they are. It does say
what it would color as a comment, though, so each likely mark is put to the
file's lexer, and the first that it takes for a comment is the one. That
finds the mark for every language Pyde colors, with no list of them to keep.
"""

from pathlib import PurePath

from pygments.lexer import Lexer
from pygments.lexers.special import TextLexer
from pygments.token import Comment

from pyde.highlighter import lexer_for

# The marks that start a comment that runs to the end of its line. Where a
# language takes more than one of them, the first here is the one it is
# usually written with: MySQL takes # as well as --, and Octave # as well
# as %.
_TO_END_OF_LINE = ("//", "--", "%", "#", ";", "'", '"', "!", "REM")
# The pairs that go before and after a comment, for the languages that have
# no other kind.
_AROUND = (("/*", "*/"), ("<!--", "-->"), ("{#", "#}"), ("(*", "*)"))
# The languages, as Pygments names them, that this gives nothing for or the
# wrong thing. PHP's lexer wants `<?php` first. Markdown has only HTML's
# comments, which its lexer leaves uncolored. The others take a mark that the
# language itself does not.
_EXCEPTIONS = {
    "Markdown": ("<!--", "-->"),
    "NASM": (";", ""),
    "PHP": ("//", ""),
    "Properties": ("#", ""),
    "reStructuredText": ("..", ""),
    "RobotFramework": ("#", ""),
}
# Files that Pyde has no colors for are mostly lists and settings, such as
# .gitignore, .env, and requirements.txt, which nearly all take #. These are
# the ones that do not.
_UNCOLORED = {".jsonc": ("//", "")}
# What a comment is made around when a mark is tried out.
_WORDS = "some words"


def comment_marks(name: str, text: str = "") -> tuple[str, str] | None:
    """What goes before and after a comment in a file of this name. What goes
    after is empty for a comment that runs to the end of its line. None if
    the language has no comments that Pyde can find.

    The text settles which language it is when more than one uses the name's
    extension.
    """
    lexer = lexer_for(name, text)
    if lexer is None or isinstance(lexer, TextLexer):
        return _UNCOLORED.get(PurePath(name).suffix.lower(), ("#", ""))
    if lexer.name in _EXCEPTIONS:
        return _EXCEPTIONS[lexer.name]
    for mark in _TO_END_OF_LINE:
        if _is_comment(lexer, f"{mark} {_WORDS}\n"):
            return mark, ""
    for before, after in _AROUND:
        if _is_comment(lexer, f"{before} {_WORDS} {after}\n"):
            return before, after
    return None


def _is_comment(lexer: Lexer, line: str) -> bool:
    """Whether a lexer takes the whole of a line for a comment."""
    kinds = [kind for kind, text in lexer.get_tokens(line) if text.strip()]
    return bool(kinds) and all(
        # A line for the preprocessor, as `# include` is in C, counts as a
        # kind of comment to Pygments, and so does the first line of a script
        # that says what runs it.
        kind in Comment
        and kind not in Comment.Preproc
        and kind not in Comment.PreprocFile
        and kind not in Comment.Hashbang
        for kind in kinds
    )
