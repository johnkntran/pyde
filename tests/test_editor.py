import faulthandler

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QInputMethodEvent, QPalette, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from pyde.editor import CodeEditor, word_wrap

KEEP_ANCHOR = QTextCursor.MoveMode.KeepAnchor
NO_MODIFIER = Qt.KeyboardModifier.NoModifier
# The Command key on a Mac.
CONTROL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
ALT = Qt.KeyboardModifier.AltModifier


@pytest.fixture
def editor(qapp):
    editor = CodeEditor()
    yield editor
    editor.deleteLater()


def put_cursor(editor, position, anchor=None):
    """Place the cursor, selecting from `anchor` to `position` if given."""
    cursor = editor.textCursor()
    cursor.setPosition(position if anchor is None else anchor)
    if anchor is not None:
        cursor.setPosition(position, KEEP_ANCHOR)
    editor.setTextCursor(cursor)


def press(editor, key, modifier=NO_MODIFIER):
    QTest.keyClick(editor, key, modifier)


def cursors(editor):
    """Where each cursor is, from the top of the file down: its position, or
    with a selection, where that runs from and to."""
    return [
        (cursor.anchor(), cursor.position())
        if cursor.hasSelection()
        else cursor.position()
        for cursor in sorted(editor.cursors(), key=QTextCursor.selectionStart)
    ]


def place_cursors(editor, *positions):
    """Put a cursor at each position. The last is the one Qt knows of."""
    first, *rest = positions
    editor.clear_extra_cursors()
    put_cursor(editor, first)
    for position in rest:
        click(editor, position, ALT)


def click(editor, position, modifier=NO_MODIFIER):
    """Click where a position in the text is drawn."""
    cursor = QTextCursor(editor.document())
    cursor.setPosition(position)
    spot = editor.cursorRect(cursor).center()
    QTest.mouseClick(editor.viewport(), Qt.MouseButton.LeftButton, modifier, spot)


def clipboard():
    return QGuiApplication.clipboard().text()


def rows(editor, line):
    """How many rows of the editor a line of the file, counted from 1, takes."""
    block = editor.document().findBlockByNumber(line - 1)
    # Qt lays a line out when it is first asked how big the line is.
    editor.blockBoundingRect(block)
    return block.layout().lineCount()


def test_a_new_editor_is_untitled_and_unmodified(editor):
    assert editor.title == "Untitled"
    assert editor.path is None
    assert not editor.document().isModified()


def test_loading_a_file_shows_its_text(editor, tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("first\nsecond\n")

    editor.load(path)

    assert editor.toPlainText() == "first\nsecond\n"
    assert editor.title == "notes.txt"
    assert not editor.document().isModified()


def test_saving_writes_the_text_and_clears_the_modified_flag(editor, tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("first\n")
    editor.load(path)

    editor.appendPlainText("second")
    assert editor.document().isModified()
    editor.save()

    assert path.read_text() == "first\n\nsecond"
    assert not editor.document().isModified()


def test_saving_to_a_new_path_adopts_it(editor, tmp_path):
    editor.setPlainText("text")

    editor.save(tmp_path / "new.txt")

    assert (tmp_path / "new.txt").read_text() == "text"
    assert editor.title == "new.txt"


def test_windows_line_endings_survive_a_save(editor, tmp_path):
    path = tmp_path / "windows.txt"
    path.write_bytes(b"one\r\ntwo\r\n")
    editor.load(path)
    assert editor.toPlainText() == "one\ntwo\n"

    editor.appendPlainText("three")
    editor.save()

    assert path.read_bytes() == b"one\r\ntwo\r\n\r\nthree"


def test_loading_a_file_that_is_not_text_is_an_error(editor, tmp_path):
    path = tmp_path / "image.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe")

    with pytest.raises(UnicodeDecodeError):
        editor.load(path)


def test_tab_inserts_spaces_up_to_the_next_stop(editor):
    editor.setPlainText("ab")
    put_cursor(editor, 2)

    press(editor, Qt.Key.Key_Tab)

    assert editor.toPlainText() == "ab  "


def test_tab_inserts_a_tab_in_a_file_indented_with_tabs(editor, tmp_path):
    path = tmp_path / "Makefile"
    path.write_text("build:\n\techo hi\n")
    editor.load(path)
    put_cursor(editor, 0)

    press(editor, Qt.Key.Key_Tab)

    assert editor.toPlainText() == "\tbuild:\n\techo hi\n"


def typed_by_tab(editor):
    """What the Tab key types at the start of a new last line."""
    before = editor.toPlainText()
    put_cursor(editor, editor.document().characterCount() - 1)
    press(editor, Qt.Key.Key_Tab)
    typed = editor.toPlainText()[len(before) :]
    editor.undo()
    return typed


@pytest.mark.parametrize(
    ("text", "indent"),
    [
        ("a:\n  b:\n    c: 1\n", "  "),
        ("def f():\n    if x:\n        return 1\n", "    "),
        ("begin\n   one\n      two\nend\n", "   "),
        ("build:\n\techo hi\n", "\t"),
        # With no line indented, there is nothing to go by.
        ("one\ntwo\n", "    "),
        ("", "    "),
        # One line that starts with a tab does not make a file one of tabs.
        ("def f():\n  a = 1\n  if a:\n    b = 2\n\treturn\n", "  "),
        # Nor do a few lines of spaces make a file of tabs one of spaces.
        ("a:\n\tb\n\tc\n\td\nx:\n  y\n", "\t"),
        # A line carried on under an open bracket is further in than any
        # block would be, and the stars down a comment are one space in.
        ("x = call(one,\n         two)\nif x:\n  y = 1\n/**\n * words\n */\n", "  "),
        # Lines carried on are often indented twice over, so of 2 and 4 as
        # common as each other, it is 2.
        ("a(\n    b,\n)\nif c:\n  d\n", "  "),
        # The commonest step wins, however deep the lines are.
        ("a\n    b\n        c\n    d\n        e\n          f\n", "    "),
    ],
)
def test_tab_indents_by_as_much_as_the_file_does(editor, tmp_path, text, indent):
    path = tmp_path / "file.txt"
    path.write_text(text)

    editor.load(path)

    assert typed_by_tab(editor) == indent


def test_tab_goes_to_the_next_stop_of_the_files_own_width(editor, tmp_path):
    path = tmp_path / "compose.yml"
    path.write_text("services:\n  app:\n    image: x\n")
    editor.load(path)
    put_cursor(editor, len("services:\n  app"))

    press(editor, Qt.Key.Key_Tab)

    # From column 5 to column 6, the next that 2 goes into.
    assert editor.toPlainText() == "services:\n  app :\n    image: x\n"


def test_selected_lines_are_indented_and_outdented_by_the_files_own_width(
    editor, tmp_path
):
    path = tmp_path / "compose.yml"
    path.write_text("services:\n  app:\n    image: x\n")
    editor.load(path)
    editor.selectAll()

    press(editor, Qt.Key.Key_Tab)
    assert editor.toPlainText() == "  services:\n    app:\n      image: x\n"

    press(editor, Qt.Key.Key_Backtab, SHIFT)
    press(editor, Qt.Key.Key_Backtab, SHIFT)
    assert editor.toPlainText() == "services:\napp:\n  image: x\n"


def test_outdenting_in_a_file_of_tabs_takes_off_a_tab_or_the_spaces_it_shows_as(
    editor, tmp_path
):
    path = tmp_path / "Makefile"
    path.write_text("build:\n\t\techo hi\n      echo spaces\n")
    editor.load(path)
    editor.selectAll()

    press(editor, Qt.Key.Key_Backtab, SHIFT)

    assert editor.toPlainText() == "build:\n\techo hi\n  echo spaces\n"


def test_a_file_reindented_on_disk_is_indented_that_way_from_then_on(editor, tmp_path):
    path = tmp_path / "app.py"
    path.write_text("def f():\n    if x:\n        return 1\n")
    editor.load(path)
    assert typed_by_tab(editor) == "    "

    path.write_text("def f():\n  if x:\n    return 1\n")
    editor.reload()

    assert typed_by_tab(editor) == "  "


def test_a_new_file_is_indented_by_4_until_it_is_saved_with_lines_that_say(
    editor, tmp_path
):
    assert typed_by_tab(editor) == "    "
    editor.setPlainText("services:\n  app:\n    image: x\n")
    assert typed_by_tab(editor) == "    "

    editor.save(tmp_path / "compose.yml")

    assert typed_by_tab(editor) == "  "


def test_saving_a_file_with_no_indented_lines_left_keeps_its_indentation(
    editor, tmp_path
):
    path = tmp_path / "compose.yml"
    path.write_text("services:\n  app:\n    image: x\n")
    editor.load(path)

    editor.setPlainText("services:\n")
    editor.save()

    assert typed_by_tab(editor) == "  "


def load(editor, tmp_path, name, text):
    """Show a file of this name, which says what language it is in."""
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    editor.load(path)


def select_lines(editor, first, last):
    """Select from part of the way into one line to part of the way into
    another, counted from 1."""
    document = editor.document()
    start = document.findBlockByNumber(first - 1).position() + 1
    end = document.findBlockByNumber(last - 1).position() + 1
    put_cursor(editor, end, anchor=start)


def test_toggling_comments_out_the_line_the_cursor_is_on_and_back(editor, tmp_path):
    load(editor, tmp_path, "app.py", "x = 1\ny = 2\n")
    put_cursor(editor, len("x = 1\ny"))

    assert editor.toggle_line_comment()
    assert editor.toPlainText() == "x = 1\n# y = 2\n"
    # The cursor is where it was in the code.
    assert editor.textCursor().position() == len("x = 1\n# y")

    assert editor.toggle_line_comment()
    assert editor.toPlainText() == "x = 1\ny = 2\n"
    assert editor.textCursor().position() == len("x = 1\ny")


def test_every_line_a_selection_touches_is_commented_out_as_one_undo_step(
    editor, tmp_path
):
    load(editor, tmp_path, "app.js", "a();\nb();\nc();\nd();\n")
    select_lines(editor, 1, 3)

    editor.toggle_line_comment()
    assert editor.toPlainText() == "// a();\n// b();\n// c();\nd();\n"

    editor.undo()
    assert editor.toPlainText() == "a();\nb();\nc();\nd();\n"


def test_the_marks_line_up_at_the_least_indentation_and_blank_lines_are_skipped(
    editor, tmp_path
):
    code = "def f():\n    if x:\n        return 1\n\n    return 2\n"
    load(editor, tmp_path, "app.py", code)
    select_lines(editor, 2, 5)

    editor.toggle_line_comment()
    assert editor.toPlainText() == (
        "def f():\n    # if x:\n    #     return 1\n\n    # return 2\n"
    )

    editor.toggle_line_comment()
    assert editor.toPlainText() == code


def test_lines_indented_with_tabs_are_commented_after_the_tabs_they_share(
    editor, tmp_path
):
    load(editor, tmp_path, "Makefile", "all:\n\techo one\n\t\techo two\n")
    select_lines(editor, 2, 3)

    editor.toggle_line_comment()

    assert editor.toPlainText() == "all:\n\t# echo one\n\t# \techo two\n"


def test_lines_of_which_only_some_are_comments_are_all_commented_out(editor, tmp_path):
    load(editor, tmp_path, "app.py", "# a\nb\n")
    editor.selectAll()

    editor.toggle_line_comment()
    assert editor.toPlainText() == "# # a\n# b\n"

    editor.toggle_line_comment()
    assert editor.toPlainText() == "# a\nb\n"


def test_uncommenting_takes_off_the_mark_and_one_space_after_it_if_there_is_one(
    editor, tmp_path
):
    load(editor, tmp_path, "app.py", "#a\n#  b\n    # c\n")
    editor.selectAll()

    editor.toggle_line_comment()

    assert editor.toPlainText() == "a\n b\n    c\n"


@pytest.mark.parametrize(
    ("name", "code", "commented"),
    [
        (
            "index.html",
            "<p>one</p>\n  <p>two</p>\n",
            "<!-- <p>one</p> -->\n<!--   <p>two</p> -->\n",
        ),
        ("style.css", "a { color: red; }\n", "/* a { color: red; } */\n"),
        ("README.md", "Some words.\n", "<!-- Some words. -->\n"),
        # A character that Qt counts as two comes before the closing mark.
        (
            "index.html",
            "<p>\N{SLIGHTLY SMILING FACE}</p>\n",
            "<!-- <p>\N{SLIGHTLY SMILING FACE}</p> -->\n",
        ),
    ],
)
def test_a_language_with_a_mark_to_close_a_comment_gets_both_on_each_line(
    editor, tmp_path, name, code, commented
):
    load(editor, tmp_path, name, code)
    editor.selectAll()

    editor.toggle_line_comment()
    assert editor.toPlainText() == commented

    editor.toggle_line_comment()
    assert editor.toPlainText() == code


def test_comments_with_nothing_in_them_are_uncommented_to_nothing(editor, tmp_path):
    load(editor, tmp_path, "index.html", "<!-- -->\n<!---->\n  <!--  -->\n")
    editor.selectAll()

    editor.toggle_line_comment()

    assert editor.toPlainText() == "\n\n  \n"


@pytest.mark.parametrize(
    ("name", "commented"),
    [("app.py", "x\n# \n"), ("index.html", "x\n<!--  -->\n")],
)
def test_a_blank_line_on_its_own_is_commented_out_ready_to_type_in(
    editor, tmp_path, name, commented
):
    load(editor, tmp_path, name, "x\n\n")
    put_cursor(editor, len("x\n"))

    editor.toggle_line_comment()
    assert editor.toPlainText() == commented

    editor.toggle_line_comment()
    assert editor.toPlainText() == "x\n\n"


def test_with_several_cursors_it_is_the_lines_of_each(editor, tmp_path):
    load(editor, tmp_path, "app.py", "one\ntwo\nthree\n")
    place_cursors(editor, 1, len("one\ntwo\nth"))

    editor.toggle_line_comment()
    assert editor.toPlainText() == "# one\ntwo\n# three\n"

    editor.undo()
    assert editor.toPlainText() == "one\ntwo\nthree\n"


def test_a_file_never_saved_is_commented_with_the_commonest_mark(editor):
    editor.setPlainText("words")

    assert editor.toggle_line_comment()

    assert editor.toPlainText() == "# words"


def test_a_language_with_no_comments_is_left_alone(editor, tmp_path):
    load(editor, tmp_path, "changes.diff", "+added\n-removed\n")

    assert not editor.toggle_line_comment()

    assert editor.toPlainText() == "+added\n-removed\n"


def test_a_file_that_is_not_to_be_edited_is_left_alone(editor, tmp_path):
    load(editor, tmp_path, "app.py", "x = 1\n")
    editor.setReadOnly(True)

    assert editor.toggle_line_comment()

    assert editor.toPlainText() == "x = 1\n"


def test_return_keeps_the_indentation_of_the_current_line(editor):
    editor.setPlainText("    indented")
    put_cursor(editor, len("    indented"))

    press(editor, Qt.Key.Key_Return)
    QTest.keyClicks(editor, "next")

    assert editor.toPlainText() == "    indented\n    next"


def test_return_inside_the_indentation_copies_only_what_is_before_the_cursor(editor):
    editor.setPlainText("        deep")
    put_cursor(editor, 4)

    press(editor, Qt.Key.Key_Return)

    assert editor.toPlainText() == "    \n        deep"


def test_tab_indents_every_selected_line_as_one_undo_step(editor):
    editor.setPlainText("one\n\ntwo\nthree")
    put_cursor(editor, len("one\n\ntw"), anchor=1)

    press(editor, Qt.Key.Key_Tab)
    # The blank line stays blank, and the line the selection never reached
    # is untouched.
    assert editor.toPlainText() == "    one\n\n    two\nthree"

    editor.undo()
    assert editor.toPlainText() == "one\n\ntwo\nthree"


def test_a_selection_ending_at_the_start_of_a_line_leaves_that_line_alone(editor):
    editor.setPlainText("one\ntwo\nthree")
    put_cursor(editor, len("one\ntwo\n"), anchor=0)

    press(editor, Qt.Key.Key_Tab)

    assert editor.toPlainText() == "    one\n    two\nthree"


def test_shift_tab_outdents_the_selected_lines(editor):
    editor.setPlainText("        deep\n  shallow\nflush\n\ttabbed")
    editor.selectAll()

    press(editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)

    assert editor.toPlainText() == "    deep\nshallow\nflush\ntabbed"


def test_shift_tab_without_a_selection_outdents_the_current_line(editor):
    editor.setPlainText("    one\n    two")
    put_cursor(editor, len("    one\n    t"))

    press(editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)

    assert editor.toPlainText() == "    one\ntwo"


def test_reloading_shows_a_change_to_the_file_and_keeps_the_place(
    editor, tmp_path, wait_until
):
    # Qt counts the first line's emoji as two characters, and Python as one.
    lines = ["\N{SLIGHTLY SMILING FACE}", *(f"line {number}" for number in range(500))]
    path = tmp_path / "notes.txt"
    path.write_text("\n".join(lines), encoding="utf-8")
    editor.load(path)
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    editor.verticalScrollBar().setValue(300)
    put_cursor(editor, editor.document().findBlockByNumber(310).position() + 2)

    before = "\n".join(lines)
    lines[305:307] = ["changed"]
    path.write_text("\n".join(lines), encoding="utf-8")
    editor.reload()

    assert editor.toPlainText() == "\n".join(lines)
    assert not editor.document().isModified()
    assert editor.firstVisibleBlock().blockNumber() == 300
    # The cursor is in the line it was in, which is now one line further up.
    assert editor.textCursor().block().text() == "line 309"
    assert editor.textCursor().positionInBlock() == 2

    press(editor, Qt.Key.Key_Z, CONTROL)
    assert editor.toPlainText() == before


def test_reloading_changes_in_several_places_leaves_a_cursor_between_them(
    editor, tmp_path
):
    lines = [f"line {number}" for number in range(100)]
    path = tmp_path / "notes.txt"
    path.write_text("\n".join(lines))
    editor.load(path)
    put_cursor(editor, editor.document().findBlockByNumber(50).position() + 3)

    before = "\n".join(lines)
    lines[2:3] = ["two", "more", "lines"]
    del lines[90]
    lines.append("")
    path.write_text("\n".join(lines))
    editor.reload()

    assert editor.toPlainText() == "\n".join(lines)
    assert editor.textCursor().block().text() == "line 50"
    assert editor.textCursor().positionInBlock() == 3

    # However many places changed, it is one step to undo.
    press(editor, Qt.Key.Key_Z, CONTROL)
    assert editor.toPlainText() == before


def test_reloading_a_change_within_a_line_leaves_a_cursor_elsewhere_in_it(
    editor, tmp_path
):
    path = tmp_path / "settings.json"
    path.write_text('{\n  "word_wrap": false,\n}\n')
    editor.load(path)
    put_cursor(editor, len('{\n  "word'))

    path.write_text('{\n  "word_wrap": true,\n}\n')
    editor.reload()

    assert editor.toPlainText() == '{\n  "word_wrap": true,\n}\n'
    assert editor.textCursor().position() == len('{\n  "word')


def test_reloading_a_file_with_every_line_tidied_leaves_a_cursor_in_its_line(
    editor, tmp_path
):
    untidy = "".join(f"def f{n}(a,b):\n    return a+b\n\n" for n in range(100))
    tidy = "".join(f"def f{n}(a, b):\n    return a + b\n\n" for n in range(100))
    path = tmp_path / "app.py"
    path.write_text(untidy + "\n\n")
    editor.load(path)
    line = editor.document().findBlockByNumber(150)
    assert line.text() == "def f50(a,b):"
    put_cursor(editor, line.position() + len("def f50"))

    # No line is as it was, and there are fewer of them.
    path.write_text(tidy.rstrip("\n") + "\n")
    editor.reload()

    assert editor.toPlainText() == tidy.rstrip("\n") + "\n"
    assert editor.textCursor().block().text() == "def f50(a, b):"
    assert editor.textCursor().positionInBlock() == len("def f50")


def test_reloading_lines_added_above_the_view_keeps_its_top_line_there(
    editor, tmp_path, wait_until
):
    lines = [f"line {number}" for number in range(500)]
    path = tmp_path / "notes.txt"
    path.write_text("\n".join(lines))
    editor.load(path)
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    editor.verticalScrollBar().setValue(300)
    assert editor.firstVisibleBlock().text() == "line 300"

    # One change below the view as well, which is to make no difference.
    del lines[400]
    lines[10:10] = ["added"] * 7
    del lines[100:103]
    path.write_text("\n".join(lines))
    editor.reload()

    assert editor.toPlainText() == "\n".join(lines)
    assert editor.firstVisibleBlock().text() == "line 300"


def test_reloading_a_file_with_too_many_lines_changed_to_compare_still_shows_it(
    editor, tmp_path, monkeypatch
):
    monkeypatch.setattr("pyde.editor.MAX_LINES_COMPARED", 3)
    lines = [f"line {number}" for number in range(20)]
    path = tmp_path / "notes.txt"
    path.write_text("\n".join(lines))
    editor.load(path)

    lines[2] = "changed"
    lines[15:15] = ["added"]
    path.write_text("\n".join(lines))
    editor.reload()

    assert editor.toPlainText() == "\n".join(lines)


def test_reloading_notes_that_the_line_endings_have_changed(editor, tmp_path):
    path = tmp_path / "windows.txt"
    path.write_bytes(b"one\r\ntwo\r\n")
    editor.load(path)

    path.write_bytes(b"one\ntwo\nthree\n")
    editor.reload()
    editor.save()

    assert path.read_bytes() == b"one\ntwo\nthree\n"


def test_reloading_a_file_that_has_gone_is_an_error_and_keeps_the_text(
    editor, tmp_path, patiently
):
    path = tmp_path / "notes.txt"
    path.write_text("text")
    editor.load(path)
    patiently(path.unlink)

    with pytest.raises(FileNotFoundError):
        editor.reload()

    assert editor.toPlainText() == "text"


def changes_to_file(editor):
    """A list that gains an item each time an editor says its file changed."""
    changes = []
    editor.file_changed.connect(lambda: changes.append("changed"))
    return changes


def test_an_editor_says_when_something_else_changes_its_file(
    editor, tmp_path, wait_until
):
    path = tmp_path / "notes.txt"
    path.write_text("first")
    editor.load(path)
    changes = changes_to_file(editor)
    assert not editor.changed_on_disk()

    path.write_text("second")

    assert editor.changed_on_disk()
    wait_until(lambda: changes)
    # What to do about it is left to whoever is told.
    assert editor.toPlainText() == "first"


def test_saving_is_not_a_change_made_by_something_else(editor, tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("first")
    editor.load(path)
    changes = changes_to_file(editor)

    editor.appendPlainText("more")
    editor.save()

    assert not editor.changed_on_disk()
    # Time for the save to be noticed.
    QTest.qWait(700)
    assert not changes


def test_a_file_saved_under_a_new_name_is_the_one_watched(editor, tmp_path, wait_until):
    old, new = tmp_path / "old.txt", tmp_path / "new.txt"
    old.write_text("text")
    editor.load(old)
    editor.save(new)
    changes = changes_to_file(editor)

    old.write_text("changed")
    QTest.qWait(700)
    assert not changes
    assert not editor.changed_on_disk()

    new.write_text("changed")
    wait_until(lambda: changes)
    assert editor.changed_on_disk()


def test_a_file_never_saved_or_since_deleted_has_not_changed_on_disk(
    editor, tmp_path, patiently
):
    assert not editor.changed_on_disk()
    path = tmp_path / "notes.txt"
    editor.save(path)
    assert not editor.changed_on_disk()

    patiently(path.unlink)

    assert not editor.changed_on_disk()


def test_a_save_that_fails_leaves_the_editor_with_the_file_it_had(
    editor, tmp_path, wait_until
):
    path = tmp_path / "notes.txt"
    path.write_text("first")
    editor.load(path)

    with pytest.raises(FileNotFoundError):
        editor.save(tmp_path / "no-such-folder" / "notes.txt")

    assert editor.path == path
    changes = changes_to_file(editor)
    path.write_text("second")
    wait_until(lambda: changes)


def test_going_to_a_line_puts_the_cursor_at_its_start_or_at_a_column_of_it(editor):
    editor.setPlainText("one\ntwo\nthree")

    editor.go_to(2)
    assert editor.textCursor().position() == len("one\n")
    assert editor.place() == (2, 1)

    editor.go_to(3, 4)
    assert editor.textCursor().position() == len("one\ntwo\nthr")
    assert editor.place() == (3, 4)
    assert not editor.textCursor().hasSelection()


@pytest.mark.parametrize(
    ("line", "column", "place"),
    [(0, 1, (1, 1)), (99, 1, (3, 1)), (2, 99, (2, 4)), (2, 0, (2, 1))],
)
def test_going_to_a_place_that_is_not_there_goes_to_the_nearest_that_is(
    editor, line, column, place
):
    editor.setPlainText("one\ntwo\nthree")

    editor.go_to(line, column)

    assert editor.place() == place


def test_columns_count_characters_even_those_qt_counts_as_two(editor):
    editor.setPlainText("\N{SLIGHTLY SMILING FACE}\N{SLIGHTLY SMILING FACE}abc")

    editor.go_to(1, 4)

    # Qt has the cursor five along, past two faces of two units each.
    assert editor.textCursor().positionInBlock() == 5
    assert editor.place() == (1, 4)


def test_going_to_a_line_scrolls_to_it_and_unfolds_what_hides_it(
    editor, tmp_path, wait_until
):
    path = tmp_path / "data.json"
    path.write_text(
        "{\n" + "".join(f'  "k{n}": [\n    {n}\n  ],\n' for n in range(200)) + "}"
    )
    editor.load(path)
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    editor.fold_all()
    assert not editor.document().findBlockByNumber(301).isVisible()

    editor.go_to(302)

    line = editor.document().findBlockByNumber(301)
    assert line.isVisible()
    assert editor.textCursor().block() == line
    assert editor.cursorRect().intersects(editor.viewport().rect())


def test_the_line_number_gutter_widens_for_longer_files(editor):
    editor.setPlainText("\n".join(["line"] * 99))
    narrow = editor.line_number_area_width()
    assert editor.viewportMargins().left() == narrow

    editor.setPlainText("\n".join(["line"] * 10_000))

    assert editor.line_number_area_width() > narrow
    assert editor.viewportMargins().left() == editor.line_number_area_width()


def test_long_lines_run_off_the_edge_unless_word_wrap_is_on(editor, wait_until):
    editor.setPlainText("word " * 100)
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    assert rows(editor, 1) == 1
    assert editor.horizontalScrollBar().maximum() > 0

    word_wrap.set(True)
    assert rows(editor, 1) > 1
    assert editor.horizontalScrollBar().maximum() == 0

    word_wrap.set(False)
    assert rows(editor, 1) == 1


def test_an_editor_opened_while_word_wrap_is_on_wraps_as_well(qapp):
    word_wrap.set(True)

    editor = CodeEditor()

    assert editor.lineWrapMode() == QPlainTextEdit.LineWrapMode.WidgetWidth
    editor.deleteLater()


def test_a_wrapped_line_is_numbered_beside_its_first_row_only(editor, wait_until):
    word_wrap.set(True)
    editor.setPlainText("word " * 30 + "\nlast")
    editor.resize(400, 400)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    first, last = editor.document().firstBlock(), editor.document().lastBlock()
    line = editor.blockBoundingGeometry(first).translated(editor.contentOffset())
    row_height = line.height() / rows(editor, 1)
    assert rows(editor, 1) > 2
    assert last.blockNumber() == 1
    # Both lines are in view, however wide this system's font makes the first.
    assert line.bottom() + row_height <= editor.viewport().height()

    image = editor.grab().toImage()
    view = editor.viewport().geometry()
    gutter = range(editor.contentsRect().left(), view.left())
    blank = image.pixelColor(gutter[0], view.top())

    def numbered(top, bottom):
        """Whether anything is drawn in the gutter between two heights."""
        return any(
            image.pixelColor(x, view.top() + y) != blank
            for x in gutter
            for y in range(round(top), round(bottom))
        )

    assert numbered(line.top(), line.top() + row_height)
    assert not numbered(line.top() + row_height, line.bottom())
    assert numbered(line.bottom(), line.bottom() + row_height)


def test_turning_word_wrap_on_or_off_leaves_the_view_where_it_is(editor, wait_until):
    lines = [f"{number} " + "word " * 60 for number in range(1, 501)]
    editor.setPlainText("\n".join(lines))
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    # The cursor is left at the start of the file, far above what is in view.
    editor.verticalScrollBar().setValue(300)
    assert editor.firstVisibleBlock().blockNumber() == 300

    word_wrap.set(True)
    assert editor.firstVisibleBlock().blockNumber() == 300

    word_wrap.set(False)
    assert editor.firstVisibleBlock().blockNumber() == 300


def test_a_file_is_colored_by_its_type_without_counting_as_an_edit(
    editor, tmp_path, color_at, wait_until
):
    path = tmp_path / "script.py"
    path.write_text("return 1\n")

    editor.load(path)

    wait_until(lambda: color_at(editor.document(), 0, 0) == "#008000")
    assert not editor.document().isModified()
    assert not editor.document().isUndoAvailable()


def test_a_file_of_unknown_type_is_left_uncolored(
    editor, tmp_path, color_at, wait_until
):
    path = tmp_path / "script.unknownext"
    path.write_text("return 1\n")

    editor.load(path)
    QTest.qWait(50)

    assert color_at(editor.document(), 0, 0) is None


def test_saving_under_a_new_name_recolors_for_the_new_type(
    editor, tmp_path, color_at, wait_until
):
    editor.setPlainText("return 1\n")

    editor.save(tmp_path / "script.py")
    wait_until(lambda: color_at(editor.document(), 0, 0) == "#008000")

    editor.save(tmp_path / "script.unknownext")
    wait_until(lambda: color_at(editor.document(), 0, 0) is None)

    # Swapping the colors in and out is not an edit.
    assert not editor.document().isModified()
    assert not editor.document().isUndoAvailable()


# Selecting part of a line


def test_select_picks_out_part_of_a_line(editor):
    editor.setPlainText("first\nsecond needle\nthird")

    editor.select(2, 7, 6)

    assert editor.textCursor().selectedText() == "needle"
    assert editor.textCursor().blockNumber() == 1


def test_select_counts_characters_however_qt_stores_them(editor):
    # Qt holds each of these faces as two units, and counts in units.
    editor.setPlainText("😀😀 needle 😀")

    editor.select(1, 3, 8)

    assert editor.textCursor().selectedText() == "needle 😀"


def test_select_settles_for_the_nearest_place_when_the_text_has_changed(editor):
    editor.setPlainText("one\ntwo")

    # A line past the end is taken as the last one.
    editor.select(9, 0, 3)
    assert editor.textCursor().selectedText() == "two"

    # A selection that runs past the end of its line stops there.
    editor.select(1, 2, 50)
    assert editor.textCursor().selectedText() == "e"

    editor.select(1, 40, 5)
    assert not editor.textCursor().hasSelection()
    assert editor.textCursor().position() == 3


def test_select_scrolls_to_the_line(editor, wait_until):
    editor.setPlainText("\n".join(f"line {number}" for number in range(1, 501)))
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)

    editor.select(400, 0, 4)

    # The line is brought to the middle, where there is context either side.
    height = editor.viewport().height()
    assert abs(editor.cursorRect().center().y() - height / 2) < height / 4
    assert editor.textCursor().blockNumber() == 399


# Editing keys


def test_a_read_only_file_is_not_changed_by_the_editing_keys(editor):
    editor.setPlainText("one\ntwo")
    editor.setReadOnly(True)
    put_cursor(editor, 1)

    press(editor, Qt.Key.Key_Return)
    press(editor, Qt.Key.Key_Tab)
    press(editor, Qt.Key.Key_X, CONTROL)
    editor.move_lines_down()

    assert editor.toPlainText() == "one\ntwo"


# The ends of a line


@pytest.fixture
def no_command_key(monkeypatch):
    """A keyboard like the ones Windows has."""
    monkeypatch.setattr("sys.platform", "win32")


def test_alt_and_an_arrow_go_to_the_ends_of_the_line(editor, no_command_key):
    editor.setPlainText("one two\nthree four")
    put_cursor(editor, len("one two\nthree"))

    press(editor, Qt.Key.Key_Left, ALT)
    assert cursors(editor) == [len("one two\n")]

    press(editor, Qt.Key.Key_Right, ALT)
    assert cursors(editor) == [len("one two\nthree four")]

    # An arrow on the numeric keypad is as good.
    press(editor, Qt.Key.Key_Left, ALT | Qt.KeyboardModifier.KeypadModifier)
    assert cursors(editor) == [len("one two\n")]


def test_alt_shift_and_an_arrow_select_to_the_ends_of_the_line(editor, no_command_key):
    editor.setPlainText("one two\nthree four")
    middle = len("one two\nthree")
    put_cursor(editor, middle)

    press(editor, Qt.Key.Key_Left, ALT | SHIFT)
    assert cursors(editor) == [(middle, len("one two\n"))]

    # The selection still starts where the cursor first was.
    press(editor, Qt.Key.Key_Right, ALT | SHIFT)
    assert cursors(editor) == [(middle, len("one two\nthree four"))]


def test_alt_and_an_arrow_take_each_cursor_to_the_end_of_its_own_line(
    editor, no_command_key
):
    editor.setPlainText("one two\nthree four")
    place_cursors(editor, 1, len("one two\nth"))

    press(editor, Qt.Key.Key_Right, ALT)
    assert cursors(editor) == [len("one two"), len("one two\nthree four")]

    press(editor, Qt.Key.Key_Left, ALT | SHIFT)
    QTest.keyClicks(editor, "x")
    assert editor.toPlainText() == "x\nx"

    # Cursors in one line end up in the same place, so become one.
    editor.setPlainText("one two")
    place_cursors(editor, 1, 5)
    press(editor, Qt.Key.Key_Left, ALT)
    assert cursors(editor) == [0]


def test_alt_and_an_arrow_go_to_the_ends_of_a_row_of_a_wrapped_line(
    editor, no_command_key, wait_until
):
    word_wrap.set(True)
    editor.setPlainText("word " * 200)
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: rows(editor, 1) > 2)
    row = editor.document().firstBlock().layout().lineAt(1)
    put_cursor(editor, row.textStart() + 2)

    press(editor, Qt.Key.Key_Left, ALT)
    assert cursors(editor) == [row.textStart()]

    # The space that a row breaks at belongs to it, and the cursor stops
    # before that.
    press(editor, Qt.Key.Key_Right, ALT)
    assert cursors(editor) == [row.textStart() + row.textLength() - 1]


def test_other_modifiers_with_alt_and_an_arrow_are_left_to_qt(editor, no_command_key):
    editor.setPlainText("one two three")
    put_cursor(editor, len("one two"))

    # With Control too it is the key that some keyboards call AltGr, which
    # is for typing characters.
    press(editor, Qt.Key.Key_Left, ALT | CONTROL)
    press(editor, Qt.Key.Key_Right, ALT | CONTROL | SHIFT)

    assert cursors(editor) == [len("one two")]


def test_alt_and_an_arrow_are_left_to_qt_on_a_mac_and_in_a_read_only_file(
    editor, monkeypatch
):
    editor.setPlainText("one two three")
    put_cursor(editor, len("one two three"))

    # A Mac moves by a word.
    monkeypatch.setattr("sys.platform", "darwin")
    press(editor, Qt.Key.Key_Left, ALT)
    assert cursors(editor) != [0]

    # Nothing shows where the cursor is in a file that is not to be edited.
    monkeypatch.setattr("sys.platform", "win32")
    editor.setReadOnly(True)
    put_cursor(editor, len("one two three"))
    press(editor, Qt.Key.Key_Left, ALT)
    assert cursors(editor) == [len("one two three")]


# Moving lines


def test_a_line_moves_up_and_down_with_its_cursor(editor):
    editor.setPlainText("one\ntwo\nthree")
    put_cursor(editor, len("one\ntw"))

    editor.move_lines_up()
    assert editor.toPlainText() == "two\none\nthree"
    assert cursors(editor) == [len("tw")]

    editor.move_lines_down()
    editor.move_lines_down()
    assert editor.toPlainText() == "one\nthree\ntwo"
    assert cursors(editor) == [len("one\nthree\ntw")]


def test_a_line_at_the_edge_of_the_file_stays_there(editor):
    editor.setPlainText("one\ntwo")

    put_cursor(editor, 0)
    editor.move_lines_up()
    put_cursor(editor, len("one\ntwo"))
    editor.move_lines_down()

    assert editor.toPlainText() == "one\ntwo"
    assert not editor.document().isUndoAvailable()


def test_every_line_a_selection_touches_moves_and_stays_selected(editor):
    editor.setPlainText("one\ntwo\nthree\nfour")
    put_cursor(editor, len("one\ntwo\nth"), anchor=len("one\nt"))

    editor.move_lines_up()
    assert editor.toPlainText() == "two\nthree\none\nfour"
    assert editor.textCursor().selectedText() == "wo\u2029th"

    editor.move_lines_down()
    editor.move_lines_down()
    assert editor.toPlainText() == "one\nfour\ntwo\nthree"
    assert editor.textCursor().selectedText() == "wo\u2029th"


def test_a_selection_of_whole_lines_moves_only_those_lines(editor):
    # Selected the way shift and the down arrow do it, the selection ends at
    # the start of the line after.
    editor.setPlainText("one\ntwo\nthree\nfour")
    put_cursor(editor, len("one\ntwo\n"), anchor=0)

    editor.move_lines_down()

    assert editor.toPlainText() == "three\none\ntwo\nfour"
    assert editor.textCursor().selectedText() == "one\u2029two\u2029"

    editor.move_lines_down()
    assert editor.toPlainText() == "three\nfour\none\ntwo"


def test_moving_a_line_is_one_undo_step_that_puts_the_cursor_back(editor):
    editor.setPlainText("one\ntwo\nthree")
    for position in (len("one\n"), len("one\ntwo")):
        put_cursor(editor, position)

        editor.move_lines_down()
        assert editor.toPlainText() == "one\nthree\ntwo"
        editor.undo()

        assert editor.toPlainText() == "one\ntwo\nthree"
        assert cursors(editor) == [position]
        assert not editor.document().isUndoAvailable()

        editor.move_lines_up()
        assert editor.toPlainText() == "two\none\nthree"
        editor.undo()

        assert editor.toPlainText() == "one\ntwo\nthree"
        assert cursors(editor) == [position]


def test_lines_with_cursors_move_together_or_apart(editor):
    editor.setPlainText("a\nb\nc\nd\ne\nf")
    # Two lines next to each other, and one on its own.
    place_cursors(editor, len("a\n"), len("a\nb\n"), len("a\nb\nc\nd\ne"))

    editor.move_lines_up()
    assert editor.toPlainText() == "b\nc\na\ne\nd\nf"
    assert cursors(editor) == [0, len("b\n"), len("b\nc\na\ne")]

    # The lines at the top have nowhere to go, and the other still moves.
    editor.move_lines_up()
    assert editor.toPlainText() == "b\nc\ne\na\nd\nf"
    assert cursors(editor) == [0, len("b\n"), len("b\nc\ne")]

    editor.undo()
    editor.undo()
    assert editor.toPlainText() == "a\nb\nc\nd\ne\nf"


# Cutting a line


def test_cut_with_nothing_selected_cuts_the_line(editor):
    editor.setPlainText("one\ntwo words\nthree")
    put_cursor(editor, len("one\ntwo w"))

    press(editor, Qt.Key.Key_X, CONTROL)

    assert editor.toPlainText() == "one\nthree"
    assert clipboard() == "two words\n"
    # The cursor is as far along the line that took its place.
    assert cursors(editor) == [len("one\nthree")]

    editor.undo()
    assert editor.toPlainText() == "one\ntwo words\nthree"
    assert cursors(editor) == [len("one\ntwo w")]


def test_cutting_the_last_line_leaves_no_empty_line_behind(editor):
    editor.setPlainText("one\ntwo")
    put_cursor(editor, len("one\nt"))

    press(editor, Qt.Key.Key_X, CONTROL)
    assert editor.toPlainText() == "one"
    assert clipboard() == "two\n"
    assert cursors(editor) == [1]

    press(editor, Qt.Key.Key_X, CONTROL)
    assert editor.toPlainText() == ""
    assert clipboard() == "one\n"


def test_cut_with_a_selection_cuts_only_the_selection(editor):
    editor.setPlainText("one two")
    put_cursor(editor, len("one"), anchor=0)

    press(editor, Qt.Key.Key_X, CONTROL)

    assert editor.toPlainText() == " two"
    assert clipboard() == "one"


def test_cut_at_several_cursors_cuts_each_of_their_lines(editor):
    editor.setPlainText("a\nb\nc\nd")
    place_cursors(editor, 0, len("a\nb\n"))

    press(editor, Qt.Key.Key_X, CONTROL)

    assert editor.toPlainText() == "b\nd"
    assert clipboard() == "a\nc\n"
    assert cursors(editor) == [0, len("b\n")]

    press(editor, Qt.Key.Key_Z, CONTROL)
    assert editor.toPlainText() == "a\nb\nc\nd"
    assert len(cursors(editor)) == 2

    press(editor, Qt.Key.Key_Z, CONTROL | SHIFT)
    assert editor.toPlainText() == "b\nd"
    assert cursors(editor) == [0, len("b\n")]


# Multiple cursors


def test_alt_click_adds_a_cursor_and_a_plain_click_leaves_only_one(editor):
    editor.setPlainText("one\ntwo\nthree")
    put_cursor(editor, 1)

    click(editor, len("one\ntw"), ALT)
    click(editor, len("one\ntwo\nthr"), ALT)
    assert cursors(editor) == [1, len("one\ntw"), len("one\ntwo\nthr")]
    # The latest is the one that blinks.
    assert editor.textCursor().position() == len("one\ntwo\nthr")

    click(editor, len("one\nt"))
    assert cursors(editor) == [len("one\nt")]


def test_what_is_typed_goes_in_at_every_cursor(editor):
    editor.setPlainText("one\ntwo\nthree")
    place_cursors(editor, 0, len("one\n"), len("one\ntwo\n"))

    QTest.keyClicks(editor, "x.")
    assert editor.toPlainText() == "x.one\nx.two\nx.three"
    assert cursors(editor) == [2, len("x.one\nx."), len("x.one\nx.two\nx.")]

    press(editor, Qt.Key.Key_Backspace)
    press(editor, Qt.Key.Key_Delete)
    assert editor.toPlainText() == "xne\nxwo\nxhree"


def test_the_keys_that_move_and_select_do_so_at_every_cursor(editor):
    editor.setPlainText("one\ntwo")
    place_cursors(editor, 0, len("one\n"))

    press(editor, Qt.Key.Key_Right)
    press(editor, Qt.Key.Key_Right, SHIFT)
    assert cursors(editor) == [(1, 2), (len("one\nt"), len("one\ntw"))]

    QTest.keyClicks(editor, "-")
    assert editor.toPlainText() == "o-e\nt-o"


def test_return_and_tab_keep_to_the_indentation_at_every_cursor(editor):
    editor.setPlainText("  one\n    two")
    place_cursors(editor, len("  one"), len("  one\n    two"))

    press(editor, Qt.Key.Key_Return)
    QTest.keyClicks(editor, "x")
    press(editor, Qt.Key.Key_Tab)

    assert editor.toPlainText() == "  one\n  x \n    two\n    x   "


def test_tab_indents_a_line_once_however_many_cursors_select_in_it(editor):
    editor.setPlainText("one two\nthree\nfour")
    place_cursors(editor, 0, len("one "), len("one two\nth"))
    press(editor, Qt.Key.Key_Right, SHIFT)

    press(editor, Qt.Key.Key_Tab)
    assert editor.toPlainText() == "    one two\n    three\nfour"

    press(editor, Qt.Key.Key_Backtab, SHIFT)
    assert editor.toPlainText() == "one two\nthree\nfour"


def test_a_key_at_several_cursors_is_one_undo_step_that_keeps_them(editor):
    editor.setPlainText("one\ntwo\nthree")
    place_cursors(editor, 3, len("one\ntwo"), len("one\ntwo\nthree"))

    QTest.keyClicks(editor, "s")
    press(editor, Qt.Key.Key_Backspace)
    press(editor, Qt.Key.Key_Backspace)
    assert editor.toPlainText() == "on\ntw\nthre"

    press(editor, Qt.Key.Key_Z, CONTROL)
    assert editor.toPlainText() == "one\ntwo\nthree"
    assert cursors(editor) == [3, len("one\ntwo"), len("one\ntwo\nthree")]
    assert editor.textCursor().position() == len("one\ntwo\nthree")

    press(editor, Qt.Key.Key_Z, CONTROL)
    assert editor.toPlainText() == "ones\ntwos\nthrees"

    press(editor, Qt.Key.Key_Z, CONTROL | SHIFT)
    assert editor.toPlainText() == "one\ntwo\nthree"
    assert cursors(editor) == [3, len("one\ntwo"), len("one\ntwo\nthree")]


def test_undoing_a_change_made_elsewhere_leaves_the_cursors_and_the_view(
    editor, wait_until
):
    lines = [f"line {number}" for number in range(1, 501)]
    editor.setPlainText("\n".join(lines))
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    put_cursor(editor, editor.document().findBlockByNumber(400).position())
    QTest.keyClicks(editor, "x")
    scroll_bar = editor.verticalScrollBar()
    scroll_bar.setValue(0)
    place_cursors(editor, len("line 1\nline 2\n"), len("line 1\nline 2\nline 3\n"))

    press(editor, Qt.Key.Key_Z, CONTROL)

    assert editor.toPlainText() == "\n".join(lines)
    assert cursors(editor) == [
        len("line 1\nline 2\n"),
        len("line 1\nline 2\nline 3\n"),
    ]
    assert scroll_bar.value() == 0


def test_undo_from_the_menu_keeps_the_cursors_too(editor):
    editor.setPlainText("one\ntwo")
    place_cursors(editor, 3, len("one\ntwo"))
    QTest.keyClicks(editor, "s")

    editor.undo()

    assert editor.toPlainText() == "one\ntwo"
    assert cursors(editor) == [3, len("one\ntwo")]


def test_cursors_that_meet_become_one(editor):
    editor.setPlainText("abc")
    place_cursors(editor, 1, 2)

    press(editor, Qt.Key.Key_Left)
    assert cursors(editor) == [0, 1]

    press(editor, Qt.Key.Key_Left)
    assert cursors(editor) == [0]

    QTest.keyClicks(editor, "x")
    assert editor.toPlainText() == "xabc"


def test_selections_that_overlap_become_one(editor):
    editor.setPlainText("abcdef")
    place_cursors(editor, 1, 2)

    for _ in range(2):
        press(editor, Qt.Key.Key_Right, SHIFT)
    assert cursors(editor) == [(1, 4)]

    # Ones that only touch stay apart.
    place_cursors(editor, 1, 2)
    press(editor, Qt.Key.Key_Right, SHIFT)
    assert cursors(editor) == [(1, 2), (2, 3)]


def test_escape_leaves_the_latest_cursor(editor):
    editor.setPlainText("one\ntwo\nthree")
    place_cursors(editor, 0, len("one\n"), len("one\ntwo\n"))

    press(editor, Qt.Key.Key_Escape)

    assert cursors(editor) == [len("one\ntwo\n")]
    QTest.keyClicks(editor, "x")
    assert editor.toPlainText() == "one\ntwo\nxthree"


def test_select_all_leaves_one_cursor(editor):
    editor.setPlainText("one\ntwo\nthree")
    place_cursors(editor, 0, len("one\n"))

    press(editor, Qt.Key.Key_A, CONTROL)

    assert cursors(editor) == [(0, len("one\ntwo\nthree"))]


def test_the_page_keys_move_every_cursor_and_the_view_by_a_page(editor, wait_until):
    editor.setPlainText("\n".join(["line"] * 500))
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    place_cursors(editor, 0, len("line\n"))

    press(editor, Qt.Key.Key_PageDown)

    # Both are a page further down, still a line apart, and so is the view.
    first, second = sorted(cursor.blockNumber() for cursor in editor.cursors())
    assert first > 5
    assert second == first + 1
    assert 5 < editor.verticalScrollBar().value() <= first


def test_showing_a_place_in_the_file_leaves_one_cursor(editor, tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("one\ntwo\nthree")
    editor.load(path)

    place_cursors(editor, 0, len("one\n"))
    editor.select(3, 0, 5)
    assert cursors(editor) == [(len("one\ntwo\n"), len("one\ntwo\nthree"))]

    place_cursors(editor, 0, len("one\n"))
    editor.load(path)
    assert cursors(editor) == [0]


def test_every_cursor_is_drawn(editor):
    editor.setPlainText("one\ntwo")
    editor.resize(300, 200)
    # At the end of a line, where no letter is drawn. Qt draws its own cursor
    # only in a widget with keyboard focus, which this one has not.
    put_cursor(editor, len("one"))
    first = editor.textCursor()

    def color_at_the_first_cursor():
        image = editor.viewport().grab().toImage()
        return image.pixelColor(editor.cursorRect(first).center())

    palette = editor.palette()
    assert color_at_the_first_cursor() == palette.color(QPalette.ColorRole.Base)

    # The new cursor is now Qt's own, and the first is an extra one.
    editor.add_cursor_below()
    assert color_at_the_first_cursor() == palette.color(QPalette.ColorRole.Text)

    press(editor, Qt.Key.Key_Escape)
    assert color_at_the_first_cursor() == palette.color(QPalette.ColorRole.Base)


def test_the_view_stays_put_while_typing_at_cursors_far_apart(editor, wait_until):
    lines = [f"line {number}" for number in range(1, 501)]
    lines[5] = lines[400] = "needle"
    editor.setPlainText("\n".join(lines))
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    # A cursor far down the file, and the latest near the top, in view with
    # the file scrolled to its start.
    put_cursor(editor, editor.document().findBlockByNumber(400).position())
    editor.select_next_occurrence()
    editor.select_next_occurrence()
    assert editor.textCursor().blockNumber() == 5
    scroll_bar = editor.verticalScrollBar()
    scroll_bar.setValue(0)

    QTest.keyClicks(editor, "found")
    assert scroll_bar.value() == 0
    assert editor.toPlainText().count("found") == 2

    press(editor, Qt.Key.Key_Z, CONTROL)
    assert scroll_bar.value() == 0
    assert editor.toPlainText().count("foun") == 2


def test_a_key_that_does_nothing_leaves_the_view_where_it_is(editor, wait_until):
    editor.setPlainText("\n".join(["line"] * 500))
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    place_cursors(editor, 0, len("line\n"))
    # Scrolled away from the cursors, to add another further down.
    scroll_bar = editor.verticalScrollBar()
    scroll_bar.setValue(300)

    press(editor, Qt.Key.Key_Alt, ALT)
    assert scroll_bar.value() == 300

    click(editor, editor.document().findBlockByNumber(305).position(), ALT)
    assert sorted(cursor.blockNumber() for cursor in editor.cursors()) == [0, 1, 305]
    assert scroll_bar.value() == 300


# Qt is not told that lines have changed until an undo step ends. Part of the
# way through one, it crashed if it had to scroll to a cursor that a key had
# left further along its line than the line used to reach.


def scrolled_editor(editor, wait_until, text, top):
    """Show some text in an editor too short for it."""
    editor.setPlainText(text)
    editor.resize(400, 300)
    editor.show()
    wait_until(lambda: editor.viewport().height() > 0)
    editor.verticalScrollBar().setValue(top)
    assert editor.firstVisibleBlock().blockNumber() == top


def test_typing_at_two_cursors_in_a_line_that_is_out_of_view(editor, wait_until):
    lines = ["abc", *(f"line {number}" for number in range(2, 101))]
    scrolled_editor(editor, wait_until, "\n".join(lines), top=0)
    place_cursors(editor, 0, 2)
    editor.verticalScrollBar().setValue(50)

    QTest.keyClicks(editor, "x")

    assert editor.toPlainText().startswith("xabxc\nline 2\n")
    assert cursors(editor) == [1, 4]
    # The latest cursor is brought back into view.
    assert editor.firstVisibleBlock().blockNumber() == 0


def test_backspace_from_the_start_of_the_top_line_in_view(editor, wait_until):
    lines = [f"line {number}" for number in range(1, 101)]
    scrolled_editor(editor, wait_until, "\n".join(lines), top=0)
    put_cursor(editor, editor.document().findBlockByNumber(41).position())
    editor.add_cursor_above()
    assert sorted(cursor.blockNumber() for cursor in editor.cursors()) == [40, 41]
    # The latest cursor, on the upper of the two lines, is on the top line.
    editor.verticalScrollBar().setValue(40)
    assert editor.firstVisibleBlock() == editor.textCursor().block()

    press(editor, Qt.Key.Key_Backspace)

    joined = editor.document().findBlockByNumber(39)
    assert joined.text() == "line 40line 41line 42"
    assert [cursor.block() for cursor in editor.cursors()] == [joined, joined]
    assert editor.firstVisibleBlock() == joined

    press(editor, Qt.Key.Key_Z, CONTROL)
    assert editor.toPlainText() == "\n".join(lines)


def test_typing_over_a_selection_that_starts_above_the_view(editor, wait_until):
    lines = ["ab", *(f"line {number}" for number in range(2, 101))]
    scrolled_editor(editor, wait_until, "\n".join(lines), top=0)
    # From the end of the first line into the fifth, and a cursor in the
    # seventh.
    put_cursor(editor, len("ab"))
    click(editor, editor.document().findBlockByNumber(4).position() + 2, SHIFT)
    click(editor, editor.document().findBlockByNumber(6).position(), ALT)
    assert len(editor.cursors()) == 2
    editor.verticalScrollBar().setValue(2)

    QTest.keyClicks(editor, "x")

    assert editor.toPlainText().startswith("abxne 5\nline 6\nxline 7\n")
    press(editor, Qt.Key.Key_Z, CONTROL)
    assert editor.toPlainText() == "\n".join(lines)


def test_a_cursor_deleting_the_lines_that_the_view_was_past(editor, wait_until, capfd):
    lines = [f"line {number}" for number in range(1, 301)]
    scrolled_editor(editor, wait_until, "\n".join(lines), top=0)
    start = [editor.document().findBlockByNumber(n).position() for n in range(300)]
    # Lines 100 to 239 selected, and a cursor in line 255, with the view
    # scrolled to line 251: further down than there will be lines left.
    put_cursor(editor, start[239], anchor=start[99])
    editor.verticalScrollBar().setValue(250)
    click(editor, start[254], ALT)
    assert len(editor.cursors()) == 2

    # Qt took so long over scrolling back there that it never finished. If it
    # does again, this says where it is and stops the tests, as nothing can
    # interrupt it.
    with capfd.disabled():
        faulthandler.dump_traceback_later(60, exit=True)
        try:
            press(editor, Qt.Key.Key_Backspace)
        finally:
            faulthandler.cancel_dump_traceback_later()

    assert editor.document().blockCount() == 159
    assert editor.toPlainText().startswith("line 1\n")
    assert "line 99\nline 240\n" in editor.toPlainText()
    assert editor.textCursor().block().text() == "line 254line 255"
    # The latest cursor is in view.
    top = editor.firstVisibleBlock().blockNumber()
    assert top <= editor.textCursor().blockNumber() < top + 20


def test_composing_text_at_two_cursors_in_a_line_that_is_out_of_view(
    editor, wait_until
):
    lines = ["abc", *(f"line {number}" for number in range(2, 101))]
    scrolled_editor(editor, wait_until, "\n".join(lines), top=0)
    place_cursors(editor, 0, 2)
    editor.verticalScrollBar().setValue(50)
    composed = QInputMethodEvent()
    composed.setCommitString("é")

    QApplication.sendEvent(editor, composed)

    assert editor.toPlainText().startswith("éabéc\nline 2\n")
    assert cursors(editor) == [1, 4]
    assert editor.firstVisibleBlock().blockNumber() == 0


def test_text_composed_from_several_keys_goes_in_at_every_cursor(editor):
    editor.setPlainText("caf\ncaf")
    place_cursors(editor, 3, len("caf\ncaf"))
    composed = QInputMethodEvent()
    composed.setCommitString("é")

    QApplication.sendEvent(editor, composed)

    assert editor.toPlainText() == "café\ncafé"
    editor.undo()
    assert editor.toPlainText() == "caf\ncaf"


# Adding cursors above and below


def test_a_cursor_is_added_on_the_line_below_or_above(editor):
    # The lines are alike, so that a cursor is as many letters along each
    # whatever the widths of the letters.
    editor.setPlainText("word\nword\nword\nword")
    put_cursor(editor, len("word\nwo"))

    editor.add_cursor_below()
    editor.add_cursor_below()
    assert cursors(editor) == [
        len("word\nwo"),
        len("word\nword\nwo"),
        len("word\nword\nword\nwo"),
    ]
    # The newest is the one kept in view.
    assert editor.textCursor().blockNumber() == 3

    editor.add_cursor_above()
    assert len(cursors(editor)) == 4
    assert editor.textCursor().position() == len("wo")


def test_no_cursor_is_added_past_the_edge_of_the_file(editor):
    editor.setPlainText("word\nword")
    put_cursor(editor, 1)

    editor.add_cursor_above()
    assert cursors(editor) == [1]

    editor.add_cursor_below()
    editor.add_cursor_below()
    assert cursors(editor) == [1, len("word\nw")]


def test_added_cursors_keep_their_place_along_the_line_past_a_short_one(editor):
    editor.setPlainText("a long line\n\na long line")
    put_cursor(editor, len("a long"))

    editor.add_cursor_below()
    editor.add_cursor_below()

    assert cursors(editor) == [
        len("a long"),
        len("a long line\n"),
        len("a long line\n\na long"),
    ]


# Selecting the next occurrence


def test_select_next_occurrence_starts_with_the_word_at_the_cursor(editor):
    editor.setPlainText("first second")
    put_cursor(editor, len("first sec"))

    editor.select_next_occurrence()
    assert editor.textCursor().selectedText() == "second"

    # At the end of a word counts as at it. Between words there is nothing
    # to select.
    put_cursor(editor, len("first"))
    editor.select_next_occurrence()
    assert editor.textCursor().selectedText() == "first"

    editor.setPlainText("one  two")
    put_cursor(editor, len("one "))
    editor.select_next_occurrence()
    assert cursors(editor) == [len("one ")]


def test_each_further_press_selects_the_next_occurrence_and_goes_round(editor):
    editor.setPlainText("cat dog cat bird cat")
    put_cursor(editor, len("cat dog c"))

    editor.select_next_occurrence()
    assert cursors(editor) == [(8, 11)]

    editor.select_next_occurrence()
    assert cursors(editor) == [(8, 11), (17, 20)]
    assert editor.textCursor().selectionStart() == 17

    # From the last one it carries on from the top of the file.
    editor.select_next_occurrence()
    assert cursors(editor) == [(0, 3), (8, 11), (17, 20)]

    # With every occurrence selected, there is nothing to add.
    editor.select_next_occurrence()
    assert cursors(editor) == [(0, 3), (8, 11), (17, 20)]

    QTest.keyClicks(editor, "ox")
    assert editor.toPlainText() == "ox dog ox bird ox"


def test_a_whole_word_is_matched_only_as_a_whole_word_in_the_same_case(editor):
    editor.setPlainText("id width id_x ID id")
    put_cursor(editor, 0)

    for _ in range(4):
        editor.select_next_occurrence()

    assert cursors(editor) == [(0, 2), (17, 19)]


def test_part_of_a_word_is_matched_wherever_it_appears(editor):
    editor.setPlainText("width wide wind")
    put_cursor(editor, 2, anchor=0)

    editor.select_next_occurrence()
    editor.select_next_occurrence()

    assert cursors(editor) == [(0, 2), (6, 8), (11, 13)]


def test_select_next_occurrence_selects_the_word_at_every_bare_cursor(editor):
    editor.setPlainText("one two")
    place_cursors(editor, 1, len("one t"))

    editor.select_next_occurrence()

    assert cursors(editor) == [(0, 3), (4, 7)]


# Cursors at line ends


def test_a_selection_becomes_a_cursor_at_the_end_of_each_of_its_lines(editor):
    editor.setPlainText("one\ntwo\nthree\nfour")
    put_cursor(editor, len("one\ntwo\nth"), anchor=1)

    editor.add_cursors_to_line_ends()

    assert cursors(editor) == [3, len("one\ntwo"), len("one\ntwo\nthree")]
    # The one kept in view is on the line the cursor was on.
    assert editor.textCursor().blockNumber() == 2
    QTest.keyClicks(editor, ";")
    assert editor.toPlainText() == "one;\ntwo;\nthree;\nfour"


def test_a_line_the_selection_only_reaches_the_start_of_gets_no_cursor(editor):
    editor.setPlainText("one\ntwo\nthree")
    put_cursor(editor, len("one\ntwo\n"), anchor=0)

    editor.add_cursors_to_line_ends()

    assert cursors(editor) == [3, len("one\ntwo")]
    assert editor.textCursor().blockNumber() == 1


def test_without_a_selection_the_cursor_stays_where_it_is(editor):
    editor.setPlainText("one\ntwo")
    put_cursor(editor, 1)

    editor.add_cursors_to_line_ends()

    assert cursors(editor) == [1]


# The clipboard, with several cursors


def test_copy_takes_every_selection_and_paste_gives_each_cursor_its_own(editor):
    editor.setPlainText("ab\ncd\n\n")
    place_cursors(editor, 0, len("ab\n"))
    press(editor, Qt.Key.Key_Right, SHIFT)
    press(editor, Qt.Key.Key_Right, SHIFT)

    press(editor, Qt.Key.Key_C, CONTROL)
    assert clipboard() == "ab\ncd"

    place_cursors(editor, len("ab\ncd\n"), len("ab\ncd\n\n"))
    press(editor, Qt.Key.Key_V, CONTROL)
    assert editor.toPlainText() == "ab\ncd\nab\ncd"

    press(editor, Qt.Key.Key_Z, CONTROL)
    assert editor.toPlainText() == "ab\ncd\n\n"


def test_paste_of_anything_else_goes_in_whole_at_every_cursor(editor):
    editor.setPlainText("a\nb")
    QGuiApplication.clipboard().setText("xyz")
    place_cursors(editor, 1, len("a\nb"))

    press(editor, Qt.Key.Key_V, CONTROL)

    assert editor.toPlainText() == "axyz\nbxyz"


def test_cut_takes_every_selection(editor):
    editor.setPlainText("one two\nthree")
    place_cursors(editor, 0, len("one two\n"))
    for _ in range(3):
        press(editor, Qt.Key.Key_Right, SHIFT)

    press(editor, Qt.Key.Key_X, CONTROL)

    assert editor.toPlainText() == " two\nee"
    assert clipboard() == "one\nthr"
    assert cursors(editor) == [0, len(" two\n")]
