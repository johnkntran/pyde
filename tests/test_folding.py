import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest

from pyde.editor import CodeEditor, code_folding, word_wrap

# The Command key on a Mac.
CONTROL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier

PACKAGE = """\
{
  "name": "pyde",
  "scripts": {
    "build": "make",
    "test": {
      "deep": true
    }
  },
  "files": [
    "a.py",
    "b.py"
  ],
  "version": 3
}
"""


def open_file(path, text):
    path.write_text(text)
    editor = CodeEditor()
    editor.load(path)
    editor.resize(500, 400)
    editor.show()
    return editor


@pytest.fixture
def editor(qapp, tmp_path, wait_until):
    editor = open_file(tmp_path / "package.json", PACKAGE)
    wait_until(lambda: editor.viewport().height() > 0)
    yield editor
    editor.deleteLater()


def line(editor, number):
    """A line of the file, counted from 1."""
    return editor.document().findBlockByNumber(number - 1)


def hidden(editor):
    """The numbers of the lines that are folded away."""
    count = editor.document().blockCount()
    return [n for n in range(1, count + 1) if not line(editor, n).isVisible()]


def go_to(editor, number, column=None):
    """Put the cursor in a line: at its end, unless a column is given."""
    block = line(editor, number)
    cursor = editor.textCursor()
    cursor.setPosition(
        block.position() + (block.length() - 1 if column is None else column)
    )
    editor.setTextCursor(cursor)


def place(editor):
    """The line and column that the cursor is at."""
    cursor = editor.textCursor()
    return cursor.blockNumber() + 1, cursor.positionInBlock()


def rows(editor, number):
    """Where a line is drawn, from its top to its bottom, in the editor."""
    geometry = editor.blockBoundingGeometry(line(editor, number))
    top = editor.viewport().geometry().top() + editor.contentOffset().y()
    return range(round(top + geometry.top()), round(top + geometry.bottom()))


def arrow_columns(editor):
    """Where the arrows are drawn: along the right of the gutter."""
    left = editor.viewport().geometry().left()
    return range(left - editor.fontMetrics().height() + 2, left)


def has_arrow(editor, number):
    """Whether anything is drawn beside a line where the arrows go."""
    image = editor.grab().toImage()
    beside = rows(editor, number)
    assert beside[-1] < image.height()
    # The gutter is empty along its left edge.
    blank = image.pixelColor(editor.contentsRect().left(), beside[0])
    return any(
        image.pixelColor(x, y) != blank for x in arrow_columns(editor) for y in beside
    )


def click_arrow(editor, number):
    """Click beside a line, where its arrow is if it has one."""
    columns, beside = arrow_columns(editor), rows(editor, number)
    point = QPoint(columns[len(columns) // 2], beside[len(beside) // 2])
    gutter = editor.childAt(point)
    QTest.mouseClick(
        gutter, Qt.MouseButton.LeftButton, pos=gutter.mapFrom(editor, point)
    )


def is_marked(editor, number):
    """Whether anything is drawn after the end of a line's text."""
    end = QTextCursor(line(editor, number))
    end.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    caret = editor.cursorRect(end)
    image = editor.viewport().grab().toImage()
    assert caret.bottom() < image.height()
    blank = image.pixelColor(image.width() - 1, caret.center().y())
    return any(
        image.pixelColor(x, y) != blank
        for x in range(caret.right() + 2, image.width())
        for y in range(caret.top(), caret.bottom())
    )


# Which lines fold


def test_a_line_with_lines_indented_under_it_has_an_arrow(editor):
    assert editor.folding
    with_arrows = [n for n in range(1, 16) if has_arrow(editor, n)]

    assert with_arrows == [1, 3, 5, 9]


def test_a_file_of_another_kind_has_no_arrows_and_does_not_fold(
    qapp, tmp_path, wait_until
):
    json = open_file(tmp_path / "package.json", PACKAGE)
    text = open_file(tmp_path / "package.txt", PACKAGE)
    wait_until(lambda: text.viewport().height() > 0)

    go_to(text, 3)
    text.fold()
    text.fold_all()
    click_arrow(text, 3)

    assert not text.folding
    assert hidden(text) == []
    # Nor does its gutter have room for arrows.
    assert text.line_number_area_width() < json.line_number_area_width()
    json.deleteLater()
    text.deleteLater()


def test_the_lines_that_fold_are_those_indented_further_and_blanks_among_them(
    qapp, tmp_path
):
    code_folding.set((".py",))
    text = (
        "def first():\n\tif x:\n\t\treturn 1\n\n\treturn 2\n\n\ndef second():\n    pass"
    )
    script = open_file(tmp_path / "script.py", text)

    go_to(script, 1)
    script.fold()
    assert hidden(script) == [2, 3, 4, 5]

    # The last line of a file folds like any other.
    go_to(script, 8)
    script.fold()
    assert hidden(script) == [2, 3, 4, 5, 9]
    script.deleteLater()


# Folding and unfolding


def test_fold_hides_the_lines_under_the_cursors_line(editor):
    go_to(editor, 9)

    editor.fold()

    assert hidden(editor) == [10, 11]
    assert place(editor) == (9, len('  "files": ['))
    # Folding is a way of looking at the file, not a change to it.
    assert editor.toPlainText() == PACKAGE
    assert not editor.document().isModified()
    assert not editor.document().isUndoAvailable()


def test_fold_from_among_some_lines_folds_them_and_moves_the_cursor_out(editor):
    go_to(editor, 6, column=3)

    editor.fold()

    assert hidden(editor) == [6]
    assert place(editor) == (5, len('    "test": {'))


def test_fold_again_folds_one_level_further_out_each_time(editor):
    go_to(editor, 5)

    editor.fold()
    assert hidden(editor) == [6]
    editor.fold()
    assert hidden(editor) == [4, 5, 6, 7]
    assert place(editor)[0] == 3
    editor.fold()
    assert hidden(editor) == list(range(2, 14))
    assert place(editor)[0] == 1

    # There is nothing further out to fold.
    editor.fold()
    assert hidden(editor) == list(range(2, 14))


def test_fold_from_a_blank_line_folds_the_lines_it_is_among(qapp, tmp_path):
    editor = open_file(tmp_path / "a.json", '{\n  "a": [\n    1,\n\n    2\n  ]\n}\n')
    go_to(editor, 4)

    editor.fold()

    assert hidden(editor) == [3, 4, 5]
    editor.deleteLater()


def test_unfold_shows_the_lines_with_the_folds_among_them_still_folded(editor):
    go_to(editor, 5)
    editor.fold()
    editor.fold()
    assert hidden(editor) == [4, 5, 6, 7]

    editor.unfold()
    assert hidden(editor) == [6]

    # The cursor has to be on the folded line.
    go_to(editor, 4)
    editor.unfold()
    assert hidden(editor) == [6]

    go_to(editor, 5)
    editor.unfold()
    assert hidden(editor) == []


def test_fold_all_folds_every_level_to_unfold_one_at_a_time(editor):
    go_to(editor, 10)

    editor.fold_all()
    assert hidden(editor) == list(range(2, 14))
    assert place(editor) == (1, 1)

    editor.unfold()
    assert hidden(editor) == [4, 5, 6, 7, 10, 11]

    go_to(editor, 3)
    editor.unfold()
    assert hidden(editor) == [6, 10, 11]

    editor.unfold_all()
    assert hidden(editor) == []


def test_clicking_an_arrow_folds_the_lines_and_clicking_again_unfolds_them(editor):
    go_to(editor, 13)

    click_arrow(editor, 3)
    assert hidden(editor) == [4, 5, 6, 7]
    assert has_arrow(editor, 3)
    # The cursor was not among them, so it stays where it was.
    assert place(editor)[0] == 13

    click_arrow(editor, 3)
    assert hidden(editor) == []

    # Beside a line with nothing under it, there is nothing to click.
    click_arrow(editor, 2)
    assert hidden(editor) == []


def test_a_folded_line_ends_in_a_mark_where_its_lines_were(editor):
    assert not is_marked(editor, 3)

    go_to(editor, 3)
    editor.fold()

    assert is_marked(editor, 3)
    assert not is_marked(editor, 2)
    assert not is_marked(editor, 8)

    editor.unfold()
    assert not is_marked(editor, 3)


def test_a_file_that_cannot_be_edited_still_folds(editor):
    editor.setReadOnly(True)

    click_arrow(editor, 9)

    assert hidden(editor) == [10, 11]


def test_folding_leaves_the_view_where_it_is(qapp, tmp_path, wait_until):
    text = "first:\n" + "  one\n" * 50 + "second:\n" + "  two\n" * 300
    editor = open_file(tmp_path / "long.json", text)
    wait_until(lambda: editor.viewport().height() > 0)
    go_to(editor, 1)
    editor.fold()
    editor.verticalScrollBar().setValue(100)
    top = editor.firstVisibleBlock().blockNumber()
    assert top > 100

    # The cursor is on the first line, far above what is in view.
    editor.unfold()
    assert hidden(editor) == []
    assert editor.firstVisibleBlock().blockNumber() == top

    editor.fold()
    assert editor.firstVisibleBlock().blockNumber() == top
    editor.deleteLater()


def test_opening_another_file_in_the_editor_starts_with_nothing_folded(
    editor, tmp_path
):
    editor.fold_all()
    other = tmp_path / "other.json"
    other.write_text(PACKAGE)

    editor.load(other)

    assert hidden(editor) == []


# Moving and selecting


def test_the_arrow_keys_pass_over_folded_lines(editor):
    go_to(editor, 3)
    editor.fold()

    QTest.keyClick(editor, Qt.Key.Key_Right)
    assert place(editor) == (8, 0)
    QTest.keyClick(editor, Qt.Key.Key_Left)
    assert place(editor) == (3, len('  "scripts": {'))
    QTest.keyClick(editor, Qt.Key.Key_Down)
    assert place(editor)[0] == 8
    QTest.keyClick(editor, Qt.Key.Key_Up)
    assert place(editor)[0] == 3

    assert hidden(editor) == [4, 5, 6, 7]


def test_a_selection_across_folded_lines_takes_them_in(editor):
    go_to(editor, 3)
    editor.fold()

    QTest.keyClick(editor, Qt.Key.Key_Right, SHIFT)

    selected = editor.textCursor().selectedText()
    assert selected.count("\u2029") == 5
    assert '"deep": true' in selected
    assert hidden(editor) == [4, 5, 6, 7]

    # So they are deleted with the rest of it, and the fold with them.
    QTest.keyClick(editor, Qt.Key.Key_Backspace)
    assert editor.toPlainText().startswith('{\n  "name": "pyde",\n  "scripts": {  },')
    QTest.keyClick(editor, Qt.Key.Key_Return)
    assert hidden(editor) == []


def test_page_down_passes_over_folded_lines(qapp, tmp_path, wait_until):
    text = "first:\n" + "  one\n" * 500 + "".join(f"line {n}\n" for n in range(100))
    editor = open_file(tmp_path / "long.json", text)
    wait_until(lambda: editor.viewport().height() > 0)
    go_to(editor, 1)
    editor.fold()

    QTest.keyClick(editor, Qt.Key.Key_PageDown)

    assert 502 < place(editor)[0] < 600
    assert hidden(editor) == list(range(2, 502))
    editor.deleteLater()


def test_text_found_in_folded_lines_unfolds_them(editor):
    go_to(editor, 5)
    editor.fold()
    editor.fold()
    go_to(editor, 9)
    editor.fold()
    go_to(editor, 1, column=0)

    assert editor.find('"deep"')

    assert editor.textCursor().selectedText() == '"deep"'
    # Only the folds that it was in are undone.
    assert hidden(editor) == [10, 11]


def test_a_line_selected_in_folded_lines_is_unfolded(editor):
    editor.fold_all()

    editor.select(line=10, column=4, length=6)

    assert editor.textCursor().selectedText() == '"a.py"'
    assert hidden(editor) == [4, 5, 6, 7]


def test_folding_takes_the_cursors_among_the_lines_away(editor):
    go_to(editor, 4, column=4)
    editor.add_cursor_above()
    editor.add_cursor_above()
    assert sorted(cursor.blockNumber() + 1 for cursor in editor.cursors()) == [2, 3, 4]

    click_arrow(editor, 3)

    assert hidden(editor) == [4, 5, 6, 7]
    assert sorted(cursor.blockNumber() + 1 for cursor in editor.cursors()) == [2, 3]


def test_a_cursor_added_among_folded_lines_unfolds_them(editor):
    go_to(editor, 3)
    editor.fold()
    QTest.keyClick(editor, Qt.Key.Key_Right, SHIFT)

    # One at the end of every line the selection touches, hidden or not.
    editor.add_cursors_to_line_ends()

    assert hidden(editor) == []
    assert len(editor.cursors()) == 5


# Editing


def test_typing_on_a_folded_line_keeps_its_lines_folded(editor):
    go_to(editor, 3, column=3)
    editor.fold()

    QTest.keyClicks(editor, "new_")

    assert line(editor, 3).text() == '  "new_scripts": {'
    assert hidden(editor) == [4, 5, 6, 7]


def test_a_fold_stays_on_its_lines_as_lines_come_and_go_above_it(editor):
    go_to(editor, 9)
    editor.fold()

    go_to(editor, 1)
    QTest.keyClick(editor, Qt.Key.Key_Return)
    assert hidden(editor) == [11, 12]

    QTest.keyClick(editor, Qt.Key.Key_Z, CONTROL)
    assert hidden(editor) == [10, 11]


def test_a_new_line_started_under_a_folded_line_unfolds_it(editor):
    go_to(editor, 5)
    editor.fold()
    editor.fold()

    QTest.keyClick(editor, Qt.Key.Key_Return)

    # It is the first of the lines that were folded. Folds among them stay.
    assert place(editor)[0] == 4
    assert hidden(editor) == [7]


def test_joining_a_line_onto_folded_lines_unfolds_them(editor):
    go_to(editor, 3)
    editor.fold()
    go_to(editor, 8, column=0)

    QTest.keyClick(editor, Qt.Key.Key_Backspace)

    assert hidden(editor) == []
    assert line(editor, 7).text() == "    }  },"


def test_an_edit_to_folded_lines_unfolds_them(editor):
    go_to(editor, 5)
    editor.fold()
    editor.fold()
    go_to(editor, 9)
    editor.fold()
    go_to(editor, 1)

    # As Replace All makes, with no cursor of the editor's among the lines.
    edit = QTextCursor(line(editor, 4))
    edit.insertText("  ")

    assert hidden(editor) == [6, 10, 11]


def test_undo_among_folded_lines_unfolds_them_even_if_the_cursor_ends_where_it_was(
    editor,
):
    go_to(editor, 10)
    QTest.keyClicks(editor, "!")
    QTest.keyClick(editor, Qt.Key.Key_Backspace)
    go_to(editor, 9)
    editor.fold()
    # Undo puts the "!" back at the end of the line above, and the cursor
    # after it: as far into the text as it is now, so Qt reports no move.
    go_to(editor, 11, column=0)
    before = editor.textCursor().position()

    QTest.keyClick(editor, Qt.Key.Key_Z, CONTROL)

    assert editor.textCursor().position() == before
    assert place(editor) == (10, len('    "a.py",!'))
    assert hidden(editor) == []


def test_cutting_the_line_after_a_fold_and_undoing_it_leaves_the_fold_alone(editor):
    go_to(editor, 9)
    editor.fold()
    go_to(editor, 12)

    QTest.keyClick(editor, Qt.Key.Key_X, CONTROL)
    assert hidden(editor) == [10, 11]
    QTest.keyClick(editor, Qt.Key.Key_Z, CONTROL)

    assert line(editor, 12).text() == "  ],"
    assert hidden(editor) == [10, 11]


def test_the_file_changing_on_disk_keeps_the_folds_it_does_not_touch(editor):
    go_to(editor, 9)
    editor.fold()
    go_to(editor, 5)
    editor.fold()
    editor.path.write_text(PACKAGE.replace('"deep": true', '"deep": false'))

    editor.reload()

    assert hidden(editor) == [10, 11]
    assert line(editor, 6).text() == '      "deep": false'


# The setting


def test_the_setting_says_which_files_fold(editor):
    go_to(editor, 3)
    editor.fold()
    wide = editor.line_number_area_width()

    code_folding.set((".toml", ".py"))

    assert not editor.folding
    assert hidden(editor) == []
    assert editor.line_number_area_width() < wide
    assert editor.viewportMargins().left() == editor.line_number_area_width()

    code_folding.set((".toml", "package.json"))
    assert editor.folding
    assert has_arrow(editor, 3)
    assert editor.viewportMargins().left() == wide


def test_a_file_saved_under_another_name_folds_as_files_of_that_name_do(
    editor, tmp_path
):
    go_to(editor, 3)
    editor.fold()

    editor.save(tmp_path / "package.txt")
    assert not editor.folding
    assert hidden(editor) == []

    editor.save(tmp_path / "PACKAGE.JSON")
    assert editor.folding


def test_folded_lines_stay_folded_when_word_wrap_changes(editor):
    go_to(editor, 3)
    editor.fold()

    word_wrap.set(True)
    assert hidden(editor) == [4, 5, 6, 7]
    assert is_marked(editor, 3)

    word_wrap.set(False)
    assert hidden(editor) == [4, 5, 6, 7]
