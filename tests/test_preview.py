from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QFont, QTextCharFormat, QTextCursor, QTextFormat

from pyde.editor import CodeEditor
from pyde.preview import (
    WORD_JOINER,
    FileView,
    MarkdownPreview,
    TablePreview,
    can_preview,
)


@pytest.mark.parametrize(
    "name", ["README.md", "NOTES.MD", "guide.markdown", "data.csv", "data.TSV"]
)
def test_markdown_and_delimited_files_have_a_preview(tmp_path, name):
    assert can_preview(tmp_path / name)


@pytest.mark.parametrize("name", ["app.py", "notes.txt", "md", "data.csv.bak"])
def test_other_files_do_not(tmp_path, name):
    assert not can_preview(tmp_path / name)


def test_a_file_never_saved_has_no_preview():
    assert not can_preview(None)


# Markdown


MARKDOWN = """\
# Title

Some **bold** and *italic* words, and `code`.

---

## Section

- first
- second
"""


@pytest.fixture
def markdown(qapp, tmp_path):
    preview = MarkdownPreview()
    preview.show_text(MARKDOWN, tmp_path / "README.md")
    yield preview
    preview.deleteLater()


def blocks(preview):
    block = preview.document().begin()
    while block.isValid():
        yield block
        block = block.next()


def format_at(preview, word):
    """The character format of the first letter of `word`."""
    cursor = preview.document().find(word)
    assert not cursor.isNull(), f"{word!r} is not in the preview"
    cursor.setPosition(cursor.selectionStart() + 1)
    return cursor.charFormat()


def test_markdown_is_shown_without_its_markup(markdown):
    text = markdown.toPlainText()

    assert "Title" in text and "Section" in text
    assert "Some bold and italic words, and code." in text
    for markup in ("#", "**", "*italic*", "`", "---"):
        assert markup not in text


def test_headings_are_real_headings(markdown):
    levels = {
        block.text(): block.blockFormat().headingLevel() for block in blocks(markdown)
    }

    assert levels["Title"] == 1
    assert levels["Section"] == 2
    assert levels["Some bold and italic words, and code."] == 0


def test_bold_and_italic_are_real_bold_and_italic(markdown):
    assert format_at(markdown, "bold").fontWeight() == QFont.Weight.Bold
    assert format_at(markdown, "italic").fontItalic()
    plain = format_at(markdown, "Some")
    assert plain.fontWeight() == QFont.Weight.Normal and not plain.fontItalic()


def test_a_rule_is_a_real_horizontal_rule(markdown):
    rule = QTextFormat.Property.BlockTrailingHorizontalRulerWidth
    rules = [
        block for block in blocks(markdown) if block.blockFormat().hasProperty(rule)
    ]

    assert len(rules) == 1


def test_a_list_is_a_real_list(markdown):
    items = [block.text() for block in blocks(markdown) if block.textList()]

    assert items == ["first", "second"]


def test_the_markdown_preview_cannot_be_edited(markdown):
    assert markdown.isReadOnly()


def test_relative_links_are_relative_to_the_files_folder(qapp, tmp_path):
    preview = MarkdownPreview()

    preview.show_text("[other](docs/other.md)", tmp_path / "README.md")

    # Compared as paths: Qt writes a Windows path with forward slashes.
    link = preview.document().baseUrl().resolved(QUrl("docs/other.md"))
    assert Path(link.toLocalFile()) == tmp_path / "docs" / "other.md"


# HTML in Markdown


def shown(tmp_path, text):
    """The words a Markdown preview shows for `text`."""
    preview = MarkdownPreview()
    preview.show_text(text, tmp_path / "README.md")
    return preview.toPlainText()


@pytest.mark.parametrize(
    "tag",
    [
        "<br>",
        "<BR>",
        "<br/>",
        "<br />",
        "<hr>",
        '<img src="logo.png" width="32">',
        '<img src="logo.png"\n  width="32">',
        '<img src="logo.png" alt="a > b">',
        '<img src="logo.png"></img>',
    ],
)
def test_the_text_after_a_tag_that_has_no_closing_tag_is_shown(qapp, tmp_path, tag):
    text = shown(tmp_path, f"Before{tag}after.\n\n## Later\n\nThe **end**.\n")

    assert "Before" in text and "after." in text
    assert text.endswith("Later\nThe end.")


def test_a_break_tag_breaks_the_line(qapp, tmp_path):
    assert shown(tmp_path, "One<br>two.\n") == "One\ntwo."


def test_tags_that_are_closed_still_format_their_words(qapp, tmp_path):
    preview = MarkdownPreview()

    preview.show_text("Water is H<sub>2</sub>O, they say.\n", tmp_path / "README.md")

    assert preview.toPlainText() == "Water is H2O, they say."
    assert format_at(preview, "2O").verticalAlignment() == (
        QTextCharFormat.VerticalAlignment.AlignSubScript
    )


@pytest.mark.parametrize(
    "line",
    [
        "Run it on <file> and wait.",
        "It returns a List<String> of names.",
        "The end tag </section> on its own.",
        "<name>",
        "<prefix>-job is its name.",
        "<p>An old way to begin a paragraph.",
    ],
)
def test_a_tag_with_no_partner_is_shown_as_it_was_written(qapp, tmp_path, line):
    text = shown(tmp_path, f"{line}\n\nThe **end**.\n")

    assert text == f"{line}\nThe end."
    # Nothing is left of what kept the tag from being read as one.
    assert WORD_JOINER not in text


def test_a_tag_with_no_partner_does_not_unsettle_the_tags_around_it(qapp, tmp_path):
    text = shown(tmp_path, "Copy <src> to <dest>, then press <kbd>Enter</kbd>.\n")

    assert text == "Copy <src> to <dest>, then press Enter."


def test_a_tag_with_no_partner_inside_other_html_is_shown_too(qapp, tmp_path):
    text = shown(tmp_path, "<b>Copy <src> here</b>, they said.\n\nThe **end**.\n")

    assert text == "Copy <src> here, they said.\nThe end."


def test_a_tag_with_no_partner_is_formatted_like_the_words_around_it(qapp, tmp_path):
    preview = MarkdownPreview()

    preview.show_text("# Deploy to <env> today\n", tmp_path / "README.md")

    (heading,) = blocks(preview)
    assert heading.text() == "Deploy to <env> today"
    assert heading.blockFormat().headingLevel() == 1
    for word in ("Deploy", "env", "today"):
        assert format_at(preview, word).fontWeight() == QFont.Weight.Bold


def test_a_link_to_a_file_named_in_angle_brackets_still_goes_there(qapp, tmp_path):
    preview = MarkdownPreview()

    preview.show_text("See [the notes](<my notes.md>).\n", tmp_path / "README.md")

    assert preview.toPlainText() == "See the notes."
    assert format_at(preview, "notes").anchorHref() == "my notes.md"


@pytest.mark.parametrize(
    "comment",
    [
        "<!-- a note -->",
        "<!--\nA note over\n\nseveral lines.\n-->",
        '<!-- see <a href="other.md">the other file -->',
        "<!-- a rule: <hr> -->",
    ],
)
def test_a_comment_is_not_shown_and_the_text_after_it_is(qapp, tmp_path, comment):
    text = shown(tmp_path, f"# Title\n\n{comment}\n\nThe **end**.\n")

    assert text == "Title\nThe end."


def test_html_in_code_is_shown_as_it_was_written(qapp, tmp_path):
    fenced = '<br>\n<!-- kept -->\n<img src="logo.png">'

    text = shown(
        tmp_path,
        f"Write `<br>` or ``a ` and <hr>`` for these.\n\n```html\n{fenced}\n```\n\n"
        f"~~~\n{fenced}\n~~~\n\nThe **end**.\n",
    )

    assert text == (
        f"Write <br> or a ` and <hr> for these.\n{fenced}\n{fenced}\nThe end."
    )


def test_a_code_span_keeps_a_tag_that_begins_its_second_line(qapp, tmp_path):
    # Qt would read a line that begins with some tags as HTML, code span or not.
    text = shown(tmp_path, "Run `tool --name\n<prefix>-job` now.\n\nThe **end**.\n")

    assert text == "Run tool --name <prefix>-job now.\nThe end."


def test_html_in_indented_code_is_shown_as_it_was_written(qapp, tmp_path):
    code = '<!-- a note -->\n<meta name="a">\n<item>'
    indented = "".join(f"    {line}\n" for line in code.splitlines())

    text = shown(tmp_path, f"Add these:\n\n{indented}\nThe **end**.\n")

    assert text == f"Add these:\n{code}\nThe end."


def test_html_set_in_under_a_list_item_is_not_code(qapp, tmp_path):
    text = shown(
        tmp_path,
        "1. Step one:\n\n    One<br>two <!-- a note -->for <name>.\n\n2. Step two.\n",
    )

    assert text == "Step one:\nOne\ntwo for <name>.\nStep two."


def test_a_tag_escaped_with_a_backslash_is_shown_as_it_was_written(qapp, tmp_path):
    text = shown(tmp_path, "Write \\<br> or \\<!-- a note --> for these.\n")

    assert text == "Write <br> or <!-- a note --> for these."


def test_a_code_block_left_open_runs_to_the_end_of_the_file(qapp, tmp_path):
    assert shown(tmp_path, "Before.\n\n```\n<br>\n<!-- kept\n") == (
        "Before.\n<br>\n<!-- kept"
    )


# Tables


def table(tmp_path, name, text):
    preview = TablePreview()
    preview.show_text(text, tmp_path / name)
    return preview


def contents(preview):
    """The table as a list of rows, the first being the column headings."""
    model = preview.model()
    columns = range(model.columnCount())
    names = [model.headerData(c, Qt.Orientation.Horizontal) for c in columns]
    rows = [
        [model.index(row, column).data() for column in columns]
        for row in range(model.rowCount())
    ]
    return [names, *rows]


def test_comma_separated_values_become_a_table_headed_by_the_first_row(qapp, tmp_path):
    preview = table(tmp_path, "people.csv", "name,age\nAda,36\nGrace,45\n")

    assert contents(preview) == [["name", "age"], ["Ada", "36"], ["Grace", "45"]]


def test_tab_separated_values_split_on_tabs_and_keep_their_commas(qapp, tmp_path):
    preview = table(tmp_path, "people.tsv", "name\tcity\nAda\tLondon, UK\n")

    assert contents(preview) == [["name", "city"], ["Ada", "London, UK"]]


def test_quoted_values_may_hold_commas_quotes_and_line_breaks(qapp, tmp_path):
    text = 'name,note\nAda,"first, ""programmer""\nsecond line"\n'

    preview = table(tmp_path, "notes.csv", text)

    assert contents(preview) == [
        ["name", "note"],
        ["Ada", 'first, "programmer"\nsecond line'],
    ]


def test_rows_of_different_lengths_are_padded_to_the_widest(qapp, tmp_path):
    preview = table(tmp_path, "ragged.csv", "a,b\n1\n1,2,3\n")

    assert contents(preview) == [["a", "b", ""], ["1", "", ""], ["1", "2", "3"]]


def test_rows_are_numbered_from_one(qapp, tmp_path):
    preview = table(tmp_path, "people.csv", "name\nAda\nGrace\n")
    model = preview.model()

    numbers = [model.headerData(row, Qt.Orientation.Vertical) for row in range(2)]

    assert numbers == [1, 2]


def test_an_empty_file_is_an_empty_table(qapp, tmp_path):
    assert contents(table(tmp_path, "empty.csv", "")) == [[]]


def test_the_table_cannot_be_edited(qapp, tmp_path):
    preview = table(tmp_path, "people.csv", "name\nAda\n")
    cell = preview.model().index(0, 0)

    assert not preview.model().flags(cell) & Qt.ItemFlag.ItemIsEditable
    assert not preview.model().setData(cell, "changed")


def test_a_very_wide_column_is_capped(qapp, tmp_path):
    preview = table(tmp_path, "wide.csv", "text\n" + "x" * 5000 + "\n")

    assert preview.columnWidth(0) <= 400


# A file's view


@pytest.fixture
def view(qapp, tmp_path):
    path = tmp_path / "README.md"
    path.write_text("# Title\n")
    editor = CodeEditor()
    editor.load(path)
    view = FileView(editor)
    yield view
    view.deleteLater()


def test_a_view_starts_on_its_editor(view):
    assert view.can_preview
    assert not view.previewing
    assert view.currentWidget() is view.editor


def test_previewing_shows_the_preview_and_leaving_it_shows_the_editor(view):
    view.set_previewing(True)
    assert view.previewing
    assert isinstance(view.currentWidget(), MarkdownPreview)
    assert view.currentWidget().toPlainText() == "Title"

    view.set_previewing(False)
    assert view.currentWidget() is view.editor


def test_the_preview_shows_edits_not_yet_saved(view):
    cursor = view.editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    cursor.insertText("\nA **new** line.\n")

    view.set_previewing(True)

    assert "A new line." in view.currentWidget().toPlainText()
    # Looking at the preview changes nothing.
    assert view.editor.toPlainText() == "# Title\n\nA **new** line.\n"


def test_refreshing_shows_the_text_as_it_now_is_scrolled_to_where_it_was(
    view, wait_until
):
    view.editor.setPlainText("".join(f"Paragraph {n}.\n\n" for n in range(500)))
    view.resize(400, 300)
    view.show()
    view.set_previewing(True)
    preview = view.currentWidget()
    bar = preview.verticalScrollBar()
    wait_until(lambda: bar.maximum() > 1000)
    bar.setValue(1000)

    view.editor.setPlainText(view.editor.toPlainText() + "The last of them.\n")
    view.refresh()

    assert preview.toPlainText().endswith("The last of them.")
    assert bar.value() == 1000


def test_refreshing_does_nothing_while_the_editor_is_showing(view):
    view.refresh()

    assert view.currentWidget() is view.editor


def test_a_file_without_a_preview_stays_on_its_editor(qapp, tmp_path):
    path = tmp_path / "app.py"
    path.write_text("x = 1\n")
    editor = CodeEditor()
    editor.load(path)
    view = FileView(editor)

    view.set_previewing(True)

    assert not view.can_preview
    assert not view.previewing


def test_saving_as_another_kind_of_file_changes_the_kind_of_preview(view, tmp_path):
    view.set_previewing(True)
    view.set_previewing(False)
    view.editor.setPlainText("a,b\n1,2\n")

    view.editor.save(tmp_path / "data.csv")
    view.set_previewing(True)

    assert isinstance(view.currentWidget(), TablePreview)
    assert view.count() == 2
