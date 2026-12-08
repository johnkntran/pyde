import pytest

from pyde import jsonc


def test_plain_json_parses():
    assert jsonc.loads('{"a": [1, 2], "b": null}') == {"a": [1, 2], "b": None}


def test_line_and_block_comments_are_ignored():
    text = """
    // a line comment
    {
      "a": 1, // a trailing comment
      /* a block
         comment */
      "b": 2
    }
    """

    assert jsonc.loads(text) == {"a": 1, "b": 2}


def test_trailing_commas_are_ignored():
    assert jsonc.loads('{"a": [1, 2,], "b": 3,\n}') == {"a": [1, 2], "b": 3}


def test_comment_markers_and_commas_inside_strings_are_kept():
    text = r'{"url": "http://x/*y*/", "list": "a,]", "quote": "\"// no,}"}'

    assert jsonc.loads(text) == {
        "url": "http://x/*y*/",
        "list": "a,]",
        "quote": '"// no,}',
    }


def test_error_line_numbers_survive_comment_removal():
    text = '{\n  /* two\n     lines */\n  "a": oops\n}'

    with pytest.raises(ValueError, match="line 4"):
        jsonc.loads(text)


def test_with_member_changes_a_value_and_nothing_else():
    text = '{\n\t"wrap": /* now */ false, // why\n\t"more": [1, {"wrap": false}],\n}'

    changed = jsonc.with_member(text, "wrap", True)

    assert changed == text.replace("/* now */ false", "/* now */ true")


def test_with_member_replaces_a_value_of_any_size():
    text = '{"wrap": {"a": [1, 2]}, "b": "wrap"}'

    assert jsonc.with_member(text, "wrap", "on") == '{"wrap": "on", "b": "wrap"}'


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{}", '{"wrap": true}'),
        ('{"a": 1}', '{"a": 1, "wrap": true}'),
        ('{ "a": [1], }', '{ "a": [1], "wrap": true, }'),
        # A comment stays with the member it is about.
        ('{\n  "a": 1 // one\n}\n', '{\n  "a": 1, // one\n  "wrap": true\n}\n'),
        (
            '{\n\t"a": {\n\t\t"b": 2,\n\t},\n}',
            '{\n\t"a": {\n\t\t"b": 2,\n\t},\n\t"wrap": true,\n}',
        ),
        # Nothing but comments, as in a settings file not yet edited.
        (
            '// top\n{\n  // "wrap": false,\n}\n',
            '// top\n{\n  // "wrap": false,\n  "wrap": true\n}\n',
        ),
        ('{\r\n  "a": 1\r\n}\r\n', '{\r\n  "a": 1,\r\n  "wrap": true\r\n}\r\n'),
    ],
)
def test_with_member_adds_a_new_member_last_written_as_the_others_are(text, expected):
    assert jsonc.with_member(text, "wrap", True) == expected


@pytest.mark.parametrize("text", ["", '{"a": ', "[1, 2]", '"wrap"'])
def test_with_member_refuses_text_that_is_not_an_object(text):
    with pytest.raises(ValueError):
        jsonc.with_member(text, "wrap", True)
