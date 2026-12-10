"""JSON with comments and trailing commas, as hand-edited config files use."""

import json
import re
from typing import Any

# Each pattern also matches whole strings, so that comment markers and commas
# inside a string are skipped over rather than treated as syntax.
_STRING = r'"(?:\\.|[^"\\])*"'
_COMMENT = re.compile(rf"{_STRING}|//[^\n]*|/\*.*?\*/", re.DOTALL)
_TRAILING_COMMA = re.compile(rf"{_STRING}|,(?=\s*[}}\]])")
# Everything a file is made of but the space between: a string, a comment, a
# bracket, colon, or comma, or a bare word such as a number or `true`.
_TOKEN = re.compile(
    rf'{_STRING}|//[^\n]*|/\*.*?\*/|[{{}}\[\]:,]|[^\s{{}}\[\]:,"/]+', re.DOTALL
)


def loads(text: str) -> Any:
    """Parse JSON that may contain // and /* */ comments and trailing commas.

    Raises ValueError if what remains is not valid JSON.
    """

    def blank(match: re.Match[str]) -> str:
        token = match.group()
        if token.startswith('"'):
            return token
        # Keep line breaks so that line numbers in error messages stay right.
        return re.sub(r"[^\n]", " ", token)

    text = _COMMENT.sub(blank, text)
    text = _TRAILING_COMMA.sub(blank, text)
    return json.loads(text)


def with_member(text: str, name: str, value: Any) -> str:
    """The text of an object, with one of its members given a new value.

    The rest of the text is left exactly as it was, comments included. A
    member the object already has keeps its place, and a new one goes last.

    Raises ValueError if the text is not an object in valid JSON.
    """
    if not isinstance(loads(text), dict):
        raise ValueError("expected an object")
    # Where the value of each of the object's members starts and ends.
    values: dict[str, tuple[int, int]] = {}
    depth = 0
    # The member whose value is being passed over, and where that started.
    key = start = None
    previous = None
    for token in _TOKEN.finditer(text):
        kind = token.group()
        if kind.startswith(("//", "/*")):
            continue
        if kind in ("{", "["):
            depth += 1
        elif kind in ("}", "]"):
            depth -= 1
        if key is not None and start is None:
            start = token.start()
        elif depth == 1 and kind == ":":
            key, start = json.loads(previous.group()), None
        elif key is not None and (depth == 0 or (depth == 1 and kind == ",")):
            values[key] = (start, previous.end())
            key = None
        if depth == 0:
            break
        previous = token
    # The object closes at `token`, and `previous` is the last thing in it
    # that is not a comment: its opening brace, if it has no members.

    new = json.dumps(value)
    if name in values:
        start, end = values[name]
        return text[:start] + new + text[end:]

    empty = previous.group() == "{"
    # Whether the members are written with a comma after each, even the last.
    trailing = previous.group() == ","
    member = f"{json.dumps(name)}: {new}" + ("," if trailing else "")
    # The comma that the member before it now needs.
    comma = "" if empty or trailing else ","
    last, close = previous.end(), token.start()
    line_start = text.rfind("\n", 0, close) + 1
    if line_start <= last or text[line_start:close].strip():
        # The object ends on the line its last member is on, so the new one
        # follows on that line too.
        space = "" if empty else " "
        return text[:last] + comma + space + member + text[last:]
    # The closing brace has a line to itself, so the new member gets the line
    # above it, indented as far as the last one is.
    indent = re.match(r"[ \t]*", text[text.rfind("\n", 0, last) + 1 :]).group()
    if empty:
        indent += "  "
    newline = "\r\n" if "\r\n" in text else "\n"
    above, below = text[last:line_start], text[line_start:]
    return text[:last] + comma + above + indent + member + newline + below
