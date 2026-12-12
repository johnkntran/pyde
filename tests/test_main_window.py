import json
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, QRect, QSize, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
)

from pyde import file_operations, jsonc
from pyde.keybindings import to_key_sequence
from pyde.main_window import MainWindow

BUTTON = QMessageBox.StandardButton


def show(window, wait_until):
    window.show()
    window.activateWindow()
    wait_until(window.isActiveWindow)


def press(target, key):
    QTest.keySequence(target, to_key_sequence(key))


def run(window, command_id):
    window.commands[command_id].action.trigger()


def tab_titles(window):
    return [window.tabs.tabText(index) for index in range(window.tabs.count())]


def take_match(window, query):
    """Type into the palette, and take the best match."""
    QTest.keyClicks(window.palette.field, query)
    QTest.keyClick(window.palette.field, Qt.Key.Key_Return)


def typing_in_the_terminal(window):
    """Whether keyboard focus has reached the text field in the terminal's page."""
    focused = window.focusWidget()
    terminal = window.terminal_view
    return (
        focused is not None
        and terminal.isAncestorOf(focused)
        and focused.inputMethodQuery(Qt.InputMethodQuery.ImEnabled)
    )


def answer_unsaved_changes(monkeypatch, button):
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: button)


def answer_changed_on_disk(monkeypatch, label):
    """Have the button with this label clicked when Pyde asks about a file
    that has changed on disk. Returns a list that gains what each such
    question says."""
    asked = []

    def click(box):
        asked.append(box.text())
        buttons = {button.text().replace("&", ""): button for button in box.buttons()}
        buttons[label].click()

    monkeypatch.setattr(QMessageBox, "exec", click)
    return asked


@pytest.fixture
def file(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("hello\n")
    return path


# Layout


def test_a_new_window_has_no_folder_tabs_or_problems(window):
    assert window.windowTitle() == "Pyde"
    assert window.tabs.count() == 0
    assert window.file_tree_dock.isHidden()
    # Two default keys clashing would be reported here.
    assert window.statusBar().currentMessage() == ""


def test_the_panel_at_the_bottom_has_tabs_for_the_terminal_and_the_search(window):
    panel = window.panel

    assert window.panel_dock.widget() is panel
    assert (
        window.dockWidgetArea(window.panel_dock)
        == Qt.DockWidgetArea.BottomDockWidgetArea
    )
    assert [panel.tabText(index) for index in range(panel.count())] == [
        "Terminal",
        "Search",
    ]
    assert isinstance(panel.widget(0), QWebEngineView)
    assert panel.widget(1) is window.search_panel
    # The terminal is the one in front to begin with.
    assert panel.currentWidget() is window.terminal_view


def test_a_new_window_hides_the_panel_and_starts_no_terminal(window, wait_until):
    show(window, wait_until)

    assert not window.panel_dock.isVisible()
    # No page has been asked for, and without one there is no shell.
    assert window.terminal_view.page().requestedUrl().isEmpty()
    assert not window.terminal_view.running


def test_a_window_too_big_for_its_screen_opens_shrunk_to_fit_it(window, wait_until):
    screen = window.screen().availableGeometry()
    window.resize(screen.size() + QSize(100, 100))

    show(window, wait_until)

    # The frame is the window together with its title bar and borders.
    assert screen.contains(window.frameGeometry())
    assert window.frameGeometry().size() == screen.size()


def test_a_window_that_fits_its_screen_opens_at_its_own_size_in_the_middle(
    window, wait_until
):
    window.resize(600, 400)

    show(window, wait_until)

    assert window.size() == QSize(600, 400)
    screen = window.screen().availableGeometry()
    assert window.frameGeometry().center() == screen.center()


def test_a_window_shown_again_stays_where_it_was_put(window, wait_until):
    show(window, wait_until)
    window.setGeometry(10, 20, 300, 250)
    window.hide()

    window.show()

    assert window.geometry() == QRect(10, 20, 300, 250)


def test_every_default_key_is_valid(window):
    for command in window.commands:
        if command.default_key:
            to_key_sequence(command.default_key)


# Keyboard shortcuts


def test_pressing_the_default_key_toggles_the_terminal(window, wait_until):
    show(window, wait_until)
    assert not window.panel_dock.isVisible()

    press(window, "ctrl+`")
    assert window.panel_dock.isVisible()

    press(window, "ctrl+`")
    assert not window.panel_dock.isVisible()


def test_the_terminal_key_works_while_the_web_view_has_focus(window, wait_until):
    show(window, wait_until)
    run(window, "view.toggleTerminal")
    window.terminal_view.setFocus()
    wait_until(lambda: window.focusWidget() is not None)

    press(window.focusWidget(), "ctrl+`")

    assert not window.panel_dock.isVisible()


def test_the_keybindings_file_rebinds_a_command(qapp, tmp_path, wait_until):
    (tmp_path / "keybindings.json").write_text('{"view.toggleTerminal": "cmd+j"}')
    window = MainWindow(config_dir=tmp_path)
    show(window, wait_until)

    press(window, "ctrl+`")
    assert not window.panel_dock.isVisible()

    press(window, "cmd+j")
    assert window.panel_dock.isVisible()

    window.close()


def test_a_problem_in_the_keybindings_file_shows_in_the_status_bar(qapp, tmp_path):
    (tmp_path / "keybindings.json").write_text('{"view.toggleTerminal": "cmd+nope"}')

    window = MainWindow(config_dir=tmp_path)

    assert "cmd+nope" in window.statusBar().currentMessage()
    window.close()


def test_the_keyboard_shortcuts_file_opens_in_a_tab(window, tmp_path):
    run(window, "preferences.openKeybindings")

    assert tab_titles(window) == ["keybindings.json"]
    assert window.current_editor().path == tmp_path / "config" / "keybindings.json"
    assert window.current_editor().path.exists()


def test_the_default_shortcuts_open_read_only_and_refresh_when_reopened(window):
    run(window, "preferences.openDefaultKeybindings")
    editor = window.current_editor()
    assert editor.isReadOnly()
    assert '"file.save": "cmd+s", // Save' in editor.toPlainText()

    editor.path.write_text("stale")
    run(window, "preferences.openDefaultKeybindings")

    assert tab_titles(window) == ["default-keybindings.json"]
    assert '"file.save": "cmd+s", // Save' in editor.toPlainText()


# Opening files and folders


def test_opening_a_file_shows_it_in_a_tab(window, file):
    editor = window.open_file(file)

    assert tab_titles(window) == ["notes.txt"]
    assert window.current_editor() is editor
    assert editor.toPlainText() == "hello\n"
    assert window.tabs.tabToolTip(0) == str(file)


def test_the_placeholder_shows_only_while_no_file_is_open(window, file):
    assert not window.tabs.isVisibleTo(window)

    window.open_file(file)
    assert window.tabs.isVisibleTo(window)

    window.close_tab()
    assert not window.tabs.isVisibleTo(window)


def test_opening_a_file_twice_reuses_its_tab(window, file, tmp_path):
    first = window.open_file(file)
    (tmp_path / "other.txt").write_text("")
    window.open_file(tmp_path / "other.txt")

    again = window.open_file(file)

    assert again is first
    assert tab_titles(window) == ["notes.txt", "other.txt"]
    assert window.current_editor() is first


@pytest.mark.parametrize(
    ("name", "content", "reason"),
    [
        ("image.png", b"\x89PNG\xff\xfe", "not UTF-8 text"),
        ("missing.txt", None, "No such file or directory"),
    ],
)
def test_a_file_that_cannot_be_opened_is_reported(
    window, tmp_path, name, content, reason
):
    path = tmp_path / name
    if content is not None:
        path.write_bytes(content)

    assert window.open_file(path) is None

    assert window.tabs.count() == 0
    assert window.statusBar().currentMessage() == f"Cannot open {name}: {reason}"


def test_opening_a_folder_shows_it_in_the_file_tree(window, tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()

    window.open_folder(folder)

    assert window.folder == folder
    assert window.windowTitle() == "project — Pyde"
    assert not window.file_tree_dock.isHidden()


def test_open_path_tells_folders_from_files(window, file, tmp_path):
    window.open_path(tmp_path)
    window.open_path(file)

    assert window.folder == tmp_path
    assert tab_titles(window) == ["notes.txt"]


def test_a_request_to_open_a_folder_or_a_file_opens_it(window, file, tmp_path):
    window.open_on_request(tmp_path)
    window.open_on_request(file)

    assert window.folder == tmp_path
    assert tab_titles(window) == ["notes.txt"]


def test_a_request_for_the_folder_already_open_leaves_it_as_it_is(
    window, tmp_path, monkeypatch
):
    window.open_folder(tmp_path)
    reopened = []
    monkeypatch.setattr(window, "open_folder", reopened.append)

    window.open_on_request(tmp_path)

    assert reopened == []


def test_a_request_brings_a_minimized_window_back(window, file, wait_until):
    window.showMinimized()
    wait_until(window.isMinimized)

    window.open_on_request(file)

    wait_until(lambda: not window.isMinimized())


def test_choosing_a_file_in_the_tree_opens_it_to_type_in(window, file, wait_until):
    show(window, wait_until)

    window.file_tree.file_activated.emit(file)

    assert tab_titles(window) == ["notes.txt"]
    assert window.current_editor().hasFocus()


def click_in_tree(window, wait_until, name, double_click=None):
    """Click an entry at the top of the file tree, or double-click it with
    the `double_click` fixture if given."""
    tree = window.file_tree

    def entry():
        model, root = tree.model(), tree.rootIndex()
        for row in range(model.rowCount(root)):
            if model.index(row, 0, root).data() == name:
                return model.index(row, 0, root)
        return None

    wait_until(lambda: entry() is not None and not tree.visualRect(entry()).isEmpty())
    point = tree.visualRect(entry()).center()
    if double_click is None:
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
    else:
        double_click(tree.viewport(), point)


@pytest.fixture
def two_files(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    for name in ("a.txt", "b.txt"):
        (folder / name).write_text(f"{name}\n")
    return folder


def test_clicking_files_in_the_tree_shows_each_and_leaves_focus_there(
    window, two_files, wait_until
):
    window.open_folder(two_files)
    show(window, wait_until)
    tree = window.file_tree

    click_in_tree(window, wait_until, "a.txt")
    assert tab_titles(window) == ["a.txt"]
    assert tree.hasFocus()

    click_in_tree(window, wait_until, "b.txt")
    assert tab_titles(window) == ["a.txt", "b.txt"]
    assert window.current_editor().path == two_files / "b.txt"
    assert tree.hasFocus()

    # A file already open is shown in its own tab.
    click_in_tree(window, wait_until, "a.txt")
    assert tab_titles(window) == ["a.txt", "b.txt"]
    assert window.current_editor().path == two_files / "a.txt"
    assert tree.hasFocus()


def test_double_clicking_a_file_in_the_tree_opens_it_to_type_in(
    window, two_files, wait_until, double_click
):
    window.open_folder(two_files)
    show(window, wait_until)

    click_in_tree(window, wait_until, "a.txt", double_click)

    assert tab_titles(window) == ["a.txt"]
    assert window.current_editor().hasFocus()

    # And so does a double-click on a file that is open already.
    click_in_tree(window, wait_until, "b.txt")
    click_in_tree(window, wait_until, "a.txt", double_click)
    assert window.current_editor().path == two_files / "a.txt"
    assert window.current_editor().hasFocus()


def test_open_file_and_open_folder_use_the_dialog_choice(
    window, file, tmp_path, monkeypatch
):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(file), ""))
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path)
    )

    run(window, "file.open")
    run(window, "file.openFolder")

    assert tab_titles(window) == ["notes.txt"]
    assert window.folder == tmp_path


def test_canceling_the_open_dialogs_changes_nothing(window, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: ("", ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: "")

    run(window, "file.open")
    run(window, "file.openFolder")

    assert window.tabs.count() == 0
    assert window.folder is None


# Editing and saving


def test_editing_marks_the_tab_until_the_file_is_saved(window, file):
    editor = window.open_file(file)

    editor.appendPlainText("more")
    assert tab_titles(window) == ["notes.txt •"]

    assert window.save()
    assert tab_titles(window) == ["notes.txt"]
    assert file.read_text() == "hello\n\nmore"


def test_pressing_the_save_key_saves_from_inside_the_editor(window, file, wait_until):
    editor = window.open_file(file)
    show(window, wait_until)
    editor.appendPlainText("more")

    press(editor, "cmd+s")

    assert file.read_text() == "hello\n\nmore"


def test_saving_a_new_file_asks_where_to_put_it(window, tmp_path, monkeypatch):
    target = tmp_path / "new.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    run(window, "file.new")
    assert tab_titles(window) == ["Untitled"]
    window.current_editor().insertPlainText("fresh")

    assert window.save()

    assert target.read_text() == "fresh"
    assert tab_titles(window) == ["new.txt"]


def test_save_as_writes_a_copy_and_switches_the_tab_to_it(
    window, file, tmp_path, monkeypatch
):
    copy = tmp_path / "copy.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(copy), ""))
    window.open_file(file)

    run(window, "file.saveAs")

    assert copy.read_text() == "hello\n"
    assert tab_titles(window) == ["copy.txt"]


def test_canceling_the_save_dialog_saves_nothing(window, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    window.new_file()
    window.current_editor().insertPlainText("fresh")

    assert not window.save()

    assert tab_titles(window) == ["Untitled •"]


def test_a_failed_save_is_reported_and_the_tab_stays_modified(window, file, tmp_path):
    editor = window.open_file(file)
    editor.appendPlainText("more")
    editor.path = tmp_path / "no-such-folder" / "notes.txt"

    assert not window.save()

    assert window.statusBar().currentMessage() == (
        "Cannot save notes.txt: No such file or directory"
    )
    assert tab_titles(window) == ["notes.txt •"]


# Closing


def test_closing_an_unmodified_tab_asks_nothing(window, file):
    window.open_file(file)

    assert window.close_tab()

    assert window.tabs.count() == 0


def test_closing_a_modified_tab_can_save_first(window, file, monkeypatch):
    answer_unsaved_changes(monkeypatch, BUTTON.Save)
    window.open_file(file).appendPlainText("more")

    assert window.close_tab()

    assert window.tabs.count() == 0
    assert file.read_text() == "hello\n\nmore"


def test_closing_a_modified_tab_can_discard_the_changes(window, file, monkeypatch):
    answer_unsaved_changes(monkeypatch, BUTTON.Discard)
    window.open_file(file).appendPlainText("more")

    assert window.close_tab()

    assert window.tabs.count() == 0
    assert file.read_text() == "hello\n"


def test_closing_a_modified_tab_can_be_canceled(window, file, monkeypatch):
    answer_unsaved_changes(monkeypatch, BUTTON.Cancel)
    window.open_file(file).appendPlainText("more")

    assert not window.close_tab()

    assert tab_titles(window) == ["notes.txt •"]


def test_the_close_button_on_a_tab_closes_that_tab(window, file, tmp_path):
    (tmp_path / "other.txt").write_text("")
    window.open_file(file)
    window.open_file(tmp_path / "other.txt")

    window.tabs.tabCloseRequested.emit(0)

    assert tab_titles(window) == ["other.txt"]


def test_closing_the_window_with_unsaved_changes_can_be_canceled(
    window, file, monkeypatch, wait_until
):
    answer_unsaved_changes(monkeypatch, BUTTON.Cancel)
    window.open_file(file).appendPlainText("more")
    show(window, wait_until)

    assert not window.close()

    assert window.isVisible()


def test_the_close_tab_key_closes_tabs_but_never_the_window(window, file, wait_until):
    window.open_file(file)
    show(window, wait_until)

    press(window, "cmd+w")
    assert window.tabs.count() == 0

    press(window, "cmd+w")
    assert window.isVisible()
    assert not window.close_tab()


# Files changed by other programs


def test_a_file_changed_on_disk_shows_in_its_tab(window, file, wait_until):
    editor = window.open_file(file)

    file.write_text("hello\nfrom elsewhere\n")

    wait_until(lambda: editor.toPlainText() == "hello\nfrom elsewhere\n")
    assert tab_titles(window) == ["notes.txt"]
    assert window.statusBar().currentMessage() == ""


def test_a_file_changed_on_disk_is_not_read_over_unsaved_changes(window, file):
    editor = window.open_file(file)
    editor.appendPlainText("mine")

    file.write_text("theirs\n")
    # Time for the change to be noticed.
    QTest.qWait(700)

    assert editor.toPlainText() == "hello\n\nmine"
    assert tab_titles(window) == ["notes.txt •"]


def test_saving_over_a_file_changed_on_disk_can_overwrite_it(window, file, monkeypatch):
    asked = answer_changed_on_disk(monkeypatch, "Overwrite")
    editor = window.open_file(file)
    editor.appendPlainText("mine")
    file.write_text("theirs\n")

    assert window.save()

    assert asked == ["notes.txt has changed on disk."]
    assert file.read_text() == "hello\n\nmine"
    assert tab_titles(window) == ["notes.txt"]

    # The file is now as Pyde left it, so there is nothing more to ask.
    editor.appendPlainText("more")
    assert window.save()
    assert len(asked) == 1


def test_saving_over_a_file_changed_on_disk_can_revert_to_it(window, file, monkeypatch):
    answer_changed_on_disk(monkeypatch, "Revert")
    editor = window.open_file(file)
    editor.appendPlainText("mine")
    file.write_text("theirs\n")

    assert not window.save()

    assert editor.toPlainText() == "theirs\n"
    assert file.read_text() == "theirs\n"
    assert tab_titles(window) == ["notes.txt"]

    # Reverting is itself undone like any other change.
    editor.undo()
    assert editor.toPlainText() == "hello\n\nmine"
    assert tab_titles(window) == ["notes.txt •"]


def test_saving_over_a_file_changed_on_disk_can_be_canceled(window, file, monkeypatch):
    answer_changed_on_disk(monkeypatch, "Cancel")
    editor = window.open_file(file)
    editor.appendPlainText("mine")
    file.write_text("theirs\n")

    assert not window.save()

    assert editor.toPlainText() == "hello\n\nmine"
    assert file.read_text() == "theirs\n"
    assert tab_titles(window) == ["notes.txt •"]


def test_saving_asks_about_a_change_on_disk_too_new_to_have_been_shown(
    window, file, monkeypatch, wait_until
):
    asked = answer_changed_on_disk(monkeypatch, "Cancel")
    editor = window.open_file(file)
    file.write_text("theirs\n")

    # At once, before the tab has had the moment it takes to follow the file.
    assert not window.save()

    assert len(asked) == 1
    assert file.read_text() == "theirs\n"
    wait_until(lambda: editor.toPlainText() == "theirs\n")


def test_closing_a_modified_tab_asks_before_saving_over_a_change_on_disk(
    window, file, monkeypatch
):
    answer_unsaved_changes(monkeypatch, BUTTON.Save)
    asked = answer_changed_on_disk(monkeypatch, "Cancel")
    window.open_file(file).appendPlainText("mine")
    file.write_text("theirs\n")

    assert not window.close_tab()

    assert len(asked) == 1
    assert file.read_text() == "theirs\n"
    assert tab_titles(window) == ["notes.txt •"]


def test_a_file_deleted_on_disk_keeps_its_tab_and_saving_puts_it_back(
    window, file, patiently
):
    editor = window.open_file(file)

    patiently(file.unlink)
    # Time for the deletion to be noticed.
    QTest.qWait(700)

    assert tab_titles(window) == ["notes.txt"]
    assert editor.toPlainText() == "hello\n"
    assert window.statusBar().currentMessage() == ""

    assert window.save()
    assert file.read_text() == "hello\n"


def test_a_deleted_file_that_comes_back_changed_shows_in_its_tab(
    window, file, wait_until, patiently
):
    editor = window.open_file(file)
    patiently(file.unlink)
    QTest.qWait(700)

    file.write_text("back\n")

    wait_until(lambda: editor.toPlainText() == "back\n")
    assert tab_titles(window) == ["notes.txt"]


def test_a_file_that_stops_being_text_is_reported_and_keeps_its_tab(
    window, file, wait_until
):
    editor = window.open_file(file)

    file.write_bytes(b"\x89PNG\xff\xfe")

    wait_until(
        lambda: (
            window.statusBar().currentMessage()
            == "Cannot reload notes.txt: not UTF-8 text"
        )
    )
    assert editor.toPlainText() == "hello\n"
    assert tab_titles(window) == ["notes.txt"]


def test_a_preview_follows_its_file_as_it_changes_on_disk(window, readme, wait_until):
    window.open_file(readme)
    choose(window, "Preview")
    preview = window.current_view().currentWidget()

    readme.write_text("# Renamed\n")

    wait_until(lambda: preview.toPlainText() == "Renamed")
    assert window.current_view().previewing


# The file tree's menu


def answer_name(monkeypatch, name):
    """Have this name given when Pyde asks for one, or with None, have the
    question canceled. Returns a list that gains each question: its title,
    what it says, and the name it starts with."""
    asked = []

    def get_text(parent, title, label, text=""):
        asked.append((title, label, text))
        return (name or "", name is not None)

    monkeypatch.setattr(QInputDialog, "getText", get_text)
    return asked


@pytest.fixture
def workspace(window, two_files):
    """The window with a folder open: a.txt and b.txt, and a folder `docs`
    with guide.md in it."""
    (two_files / "docs").mkdir()
    (two_files / "docs" / "guide.md").write_text("# Guide\n")
    window.open_folder(two_files)
    return window.folder


def test_a_new_file_goes_in_the_open_folder_and_opens_in_a_tab(
    window, workspace, monkeypatch
):
    asked = answer_name(monkeypatch, "  new.py ")

    run(window, "fileTree.newFile")

    assert asked == [("New File", "Name for a new file in project:", "")]
    assert (workspace / "new.py").read_text() == ""
    assert tab_titles(window) == ["new.py"]
    assert window.current_editor().path == workspace / "new.py"
    assert window.file_tree.selected_path() == workspace / "new.py"


def test_a_new_file_goes_in_the_folder_that_is_selected_in_the_tree(
    window, workspace, monkeypatch
):
    asked = answer_name(monkeypatch, "notes.md")
    window.file_tree.select(workspace / "docs")

    run(window, "fileTree.newFile")

    assert asked == [("New File", "Name for a new file in docs:", "")]
    assert (workspace / "docs" / "notes.md").is_file()
    assert tab_titles(window) == ["notes.md"]


def test_a_new_file_goes_beside_the_file_that_is_selected_in_the_tree(
    window, workspace, monkeypatch
):
    answer_name(monkeypatch, "notes.md")
    window.file_tree.select(workspace / "docs" / "guide.md")

    run(window, "fileTree.newFile")

    assert (workspace / "docs" / "notes.md").is_file()


def test_a_new_folder_is_selected_in_the_tree_and_opens_no_tab(
    window, workspace, monkeypatch
):
    asked = answer_name(monkeypatch, "src/pyde")

    run(window, "fileTree.newFolder")

    assert asked == [("New Folder", "Name for a new folder in project:", "")]
    assert (workspace / "src" / "pyde").is_dir()
    assert window.file_tree.selected_path() == workspace / "src" / "pyde"
    assert window.tabs.count() == 0


@pytest.mark.parametrize("name", [None, "", "   "])
def test_giving_no_name_makes_nothing(window, workspace, monkeypatch, name):
    answer_name(monkeypatch, name)
    before = sorted(workspace.rglob("*"))

    run(window, "fileTree.newFile")
    run(window, "fileTree.newFolder")

    assert sorted(workspace.rglob("*")) == before
    assert window.statusBar().currentMessage() == ""


def test_a_new_file_with_a_name_that_is_taken_is_reported(
    window, workspace, monkeypatch
):
    answer_name(monkeypatch, "a.txt")

    run(window, "fileTree.newFile")

    assert window.statusBar().currentMessage() == "Cannot create a.txt: File exists"
    assert (workspace / "a.txt").read_text() == "a.txt\n"
    assert window.tabs.count() == 0


def test_renaming_a_file_takes_its_tab_along(
    window, workspace, monkeypatch, wait_until
):
    asked = answer_name(monkeypatch, "renamed.md")
    editor = window.open_file(workspace / "a.txt")
    window.open_file(workspace / "b.txt")
    window.file_tree.select(workspace / "a.txt")

    run(window, "fileTree.rename")

    assert asked == [("Rename", "New name for a.txt:", "a.txt")]
    assert not (workspace / "a.txt").exists()
    assert (workspace / "renamed.md").read_text() == "a.txt\n"
    assert tab_titles(window) == ["renamed.md", "b.txt"]
    assert editor.path == workspace / "renamed.md"
    assert window.tabs.tabToolTip(0) == str(workspace / "renamed.md")
    assert window.file_tree.selected_path() == workspace / "renamed.md"
    # The tab is the file's as before: it saves to it, and follows it.
    assert not editor.changed_on_disk()
    (workspace / "renamed.md").write_text("from elsewhere\n")
    wait_until(lambda: editor.toPlainText() == "from elsewhere\n")
    assert not (workspace / "a.txt").exists()


def test_renaming_a_file_gives_its_tab_the_preview_its_new_name_has(
    window, workspace, monkeypatch
):
    answer_name(monkeypatch, "a.md")
    window.open_file(workspace / "a.txt")
    assert not window.tabs.view_picker.isVisibleTo(window)
    window.file_tree.select(workspace / "a.txt")

    run(window, "fileTree.rename")

    assert window.tabs.view_picker.isVisibleTo(window)


def test_renaming_a_file_keeps_the_changes_not_yet_saved_to_it(
    window, workspace, monkeypatch
):
    answer_name(monkeypatch, "renamed.txt")
    editor = window.open_file(workspace / "a.txt")
    editor.appendPlainText("mine")
    window.file_tree.select(workspace / "a.txt")

    run(window, "fileTree.rename")

    assert tab_titles(window) == ["renamed.txt •"]
    assert editor.toPlainText() == "a.txt\n\nmine"
    assert (workspace / "renamed.txt").read_text() == "a.txt\n"

    assert window.save()
    assert (workspace / "renamed.txt").read_text() == "a.txt\n\nmine"
    assert not (workspace / "a.txt").exists()


def test_renaming_a_folder_takes_along_the_tabs_for_the_files_in_it(
    window, workspace, monkeypatch
):
    answer_name(monkeypatch, "manual")
    guide = window.open_file(workspace / "docs" / "guide.md")
    other = window.open_file(workspace / "a.txt")
    window.file_tree.select(workspace / "docs")

    run(window, "fileTree.rename")

    assert guide.path == workspace / "manual" / "guide.md"
    assert other.path == workspace / "a.txt"
    assert window.tabs.tabToolTip(0) == str(workspace / "manual" / "guide.md")
    assert (workspace / "manual" / "guide.md").read_text() == "# Guide\n"


@pytest.mark.parametrize(
    ("name", "reason"),
    [("b.txt", "File exists"), ("docs/a.txt", "not a name")],
)
def test_a_rename_that_cannot_be_done_is_reported(
    window, workspace, monkeypatch, name, reason
):
    answer_name(monkeypatch, name)
    window.open_file(workspace / "a.txt")
    window.file_tree.select(workspace / "a.txt")

    run(window, "fileTree.rename")

    assert window.statusBar().currentMessage() == (
        f"Cannot rename a.txt to {name}: {reason}"
    )
    assert (workspace / "a.txt").read_text() == "a.txt\n"
    assert (workspace / "b.txt").read_text() == "b.txt\n"
    assert tab_titles(window) == ["a.txt"]


@pytest.mark.parametrize("name", [None, "a.txt"])
def test_canceling_a_rename_or_keeping_the_name_changes_nothing(
    window, workspace, monkeypatch, name
):
    answer_name(monkeypatch, name)
    window.file_tree.select(workspace / "a.txt")

    run(window, "fileTree.rename")

    assert (workspace / "a.txt").exists()
    assert window.statusBar().currentMessage() == ""


def test_moving_a_file_to_the_trash_closes_its_tab(window, workspace, trash):
    window.open_file(workspace / "a.txt")
    window.open_file(workspace / "b.txt")
    window.file_tree.select(workspace / "a.txt")

    run(window, "fileTree.moveToTrash")

    assert not (workspace / "a.txt").exists()
    assert (trash / "a.txt").read_text() == "a.txt\n"
    assert tab_titles(window) == ["b.txt"]
    assert window.statusBar().currentMessage() == (
        f"Moved a.txt to the {file_operations.TRASH}"
    )


def test_moving_a_file_to_the_trash_leaves_a_tab_with_unsaved_changes(
    window, workspace, trash
):
    editor = window.open_file(workspace / "a.txt")
    editor.appendPlainText("mine")
    window.file_tree.select(workspace / "a.txt")

    run(window, "fileTree.moveToTrash")

    assert not (workspace / "a.txt").exists()
    assert tab_titles(window) == ["a.txt •"]
    # Saving puts the file back, with the changes.
    assert window.save()
    assert (workspace / "a.txt").read_text() == "a.txt\n\nmine"


def test_moving_a_folder_to_the_trash_closes_the_tabs_for_the_files_in_it(
    window, workspace, trash
):
    window.open_file(workspace / "docs" / "guide.md")
    window.open_file(workspace / "a.txt")
    window.file_tree.select(workspace / "docs")

    run(window, "fileTree.moveToTrash")

    assert (trash / "docs" / "guide.md").exists()
    assert tab_titles(window) == ["a.txt"]


def test_a_file_that_cannot_be_moved_to_the_trash_is_reported(
    window, workspace, monkeypatch
):
    monkeypatch.setattr(file_operations, "move_to_trash", lambda path: False)
    window.open_file(workspace / "a.txt")
    window.file_tree.select(workspace / "a.txt")

    run(window, "fileTree.moveToTrash")

    assert window.statusBar().currentMessage() == (
        f"Cannot move a.txt to the {file_operations.TRASH}"
    )
    assert tab_titles(window) == ["a.txt"]


def test_renaming_and_the_trash_need_an_entry_to_be_selected(window, workspace):
    run(window, "fileTree.rename")
    assert window.statusBar().currentMessage() == (
        "Choose a file or folder in the file tree to rename"
    )

    run(window, "fileTree.moveToTrash")
    assert window.statusBar().currentMessage() == (
        "Choose a file or folder in the file tree to move to the "
        + file_operations.TRASH
    )
    assert len(list(workspace.iterdir())) == 3


def test_revealing_shows_the_selected_entry_or_else_the_open_folder(
    window, workspace, monkeypatch
):
    revealed = []
    monkeypatch.setattr(file_operations, "reveal", revealed.append)

    run(window, "fileTree.reveal")
    window.file_tree.select(workspace / "docs" / "guide.md")
    run(window, "fileTree.reveal")

    assert revealed == [workspace, workspace / "docs" / "guide.md"]


def test_copying_a_path_copies_where_the_selected_entry_is(window, workspace):
    window.file_tree.select(workspace / "docs" / "guide.md")

    run(window, "fileTree.copyPath")
    assert QGuiApplication.clipboard().text() == str(workspace / "docs" / "guide.md")
    assert window.statusBar().currentMessage() == (
        f"Copied {workspace / 'docs' / 'guide.md'}"
    )

    # From the open folder, and with forward slashes on any system.
    run(window, "fileTree.copyRelativePath")
    assert QGuiApplication.clipboard().text() == "docs/guide.md"
    assert window.statusBar().currentMessage() == "Copied docs/guide.md"


def test_copying_a_path_with_no_entry_selected_copies_the_open_folders(
    window, workspace
):
    run(window, "fileTree.copyPath")

    assert QGuiApplication.clipboard().text() == str(workspace)


def test_the_file_trees_commands_need_a_folder_to_be_open(window, monkeypatch):
    for command in window.commands:
        if command.id.startswith("fileTree."):
            command.action.trigger()
            assert window.statusBar().currentMessage() == (
                "Open a folder to use the file tree's commands"
            )
            window.statusBar().clearMessage()


def test_a_key_given_to_one_of_the_file_trees_commands_works_only_in_the_tree(
    qapp, tmp_path, two_files, monkeypatch, wait_until
):
    (tmp_path / "keybindings.json").write_text('{"fileTree.rename": "f2"}')
    asked = answer_name(monkeypatch, None)
    window = MainWindow(config_dir=tmp_path)
    window.open_folder(two_files)
    editor = window.open_file(two_files / "a.txt")
    show(window, wait_until)
    window.file_tree.select(two_files / "a.txt")

    editor.setFocus()
    press(editor, "f2")
    assert asked == []

    window.file_tree.setFocus()
    press(window.file_tree, "f2")
    assert asked == [("Rename", "New name for a.txt:", "a.txt")]

    window.close()


def menu_titles(window):
    """What the file tree's menu offers, with None for each dividing line.
    The menu is closed again."""
    (menu,) = window.file_tree.findChildren(QMenu)
    titles = [
        None if action.isSeparator() else action.text() for action in menu.actions()
    ]
    menu.close()
    return titles


def test_the_menu_for_an_entry_offers_everything(window, workspace, wait_until):
    show(window, wait_until)
    window.file_tree.select(workspace / "a.txt")

    window.file_tree.menu_requested.emit(QPoint(100, 100))

    assert menu_titles(window) == [
        "New File…",
        "New Folder…",
        None,
        f"Reveal in {file_operations.FILE_MANAGER}",
        "Copy Path",
        "Copy Relative Path",
        None,
        "Rename…",
        f"Move to {file_operations.TRASH}",
    ]


def test_the_menu_for_the_folder_as_a_whole_leaves_out_what_needs_an_entry(
    window, workspace, wait_until
):
    show(window, wait_until)

    window.file_tree.menu_requested.emit(QPoint(100, 100))

    assert menu_titles(window) == [
        "New File…",
        "New Folder…",
        None,
        f"Reveal in {file_operations.FILE_MANAGER}",
        "Copy Path",
    ]


def test_choosing_from_the_menu_runs_the_command(
    window, workspace, monkeypatch, wait_until
):
    answer_name(monkeypatch, "c.txt")
    show(window, wait_until)
    window.file_tree.menu_requested.emit(QPoint(100, 100))
    (menu,) = window.file_tree.findChildren(QMenu)

    menu.actions()[0].trigger()
    menu.close()

    assert (workspace / "c.txt").is_file()
    assert tab_titles(window) == ["c.txt"]


# Tabs, panels, and find


def test_the_tab_commands_cycle_through_the_tabs(window, tmp_path):
    for name in ("a.txt", "b.txt", "c.txt"):
        (tmp_path / name).write_text("")
        window.open_file(tmp_path / name)
    assert window.tabs.currentIndex() == 2

    run(window, "view.nextTab")
    assert window.tabs.currentIndex() == 0

    run(window, "view.previousTab")
    run(window, "view.previousTab")
    assert window.tabs.currentIndex() == 1


def test_the_file_tree_can_be_toggled(window, tmp_path, wait_until):
    window.open_folder(tmp_path)
    show(window, wait_until)
    assert window.file_tree_dock.isVisible()

    press(window, "cmd+b")

    assert not window.file_tree_dock.isVisible()


def test_collapse_all_folders_closes_every_open_folder(window, tmp_path, wait_until):
    (tmp_path / "outer" / "inner").mkdir(parents=True)
    (tmp_path / "outer" / "inner" / "deep.txt").write_text("")
    window.open_folder(tmp_path)
    show(window, wait_until)
    tree = window.file_tree

    def folder(name, parent=None):
        """The tree's entry for a folder, once the tree has loaded it."""
        parent = parent or tree.rootIndex()
        model = tree.model()
        for row in range(model.rowCount(parent)):
            if model.index(row, 0, parent).data() == name:
                return model.index(row, 0, parent)
        return None

    wait_until(lambda: folder("outer"))
    tree.expand(folder("outer"))
    wait_until(lambda: folder("inner", folder("outer")))
    tree.expand(folder("inner", folder("outer")))
    assert tree.isExpanded(folder("outer"))
    assert tree.isExpanded(folder("inner", folder("outer")))

    press(window, "cmd+u")

    assert not tree.isExpanded(folder("outer"))
    assert not tree.isExpanded(folder("inner", folder("outer")))


def test_collapse_all_folders_is_harmless_before_a_folder_is_open(window):
    run(window, "view.collapseFolders")

    assert window.statusBar().currentMessage() == ""


def test_find_searches_the_current_file_and_escape_dismisses_it(
    window, file, wait_until
):
    editor = window.open_file(file)
    show(window, wait_until)

    press(editor, "cmd+f")
    assert window.find_bar.isVisible()
    QTest.keyClicks(window.find_bar.find_field, "ell")
    QTest.keyClick(window.find_bar.find_field, Qt.Key.Key_Return)
    assert editor.textCursor().selectedText() == "ell"

    QTest.keyClick(window.find_bar.find_field, Qt.Key.Key_Escape)
    assert not window.find_bar.isVisible()


def test_find_follows_the_current_tab(window, file, tmp_path):
    other = tmp_path / "other.txt"
    other.write_text("yellow\n")
    first = window.open_file(file)
    second = window.open_file(other)
    window.find_bar.find_field.setText("ell")

    run(window, "edit.findNext")
    window.tabs.setCurrentIndex(0)
    run(window, "edit.findNext")

    assert second.textCursor().selectedText() == "ell"
    assert first.textCursor().selectedText() == "ell"


# Selection commands


@pytest.fixture
def lines(tmp_path):
    path = tmp_path / "lines.txt"
    path.write_text("word\nmore\nword\n")
    return path


def test_the_selection_keys_work_in_the_file_being_typed_in(window, lines, wait_until):
    editor = window.open_file(lines)
    show(window, wait_until)
    wait_until(editor.hasFocus)

    press(editor, "alt+down")
    assert editor.toPlainText() == "more\nword\nword\n"
    press(editor, "alt+up")
    assert editor.toPlainText() == "word\nmore\nword\n"

    press(editor, "cmd+d")
    press(editor, "cmd+d")
    assert [cursor.selectedText() for cursor in editor.cursors()] == ["word", "word"]

    QTest.keyClick(editor, Qt.Key.Key_Escape)
    press(editor, "cmd+alt+up")
    press(editor, "cmd+alt+up")
    press(editor, "cmd+alt+down")
    assert sorted(cursor.blockNumber() for cursor in editor.cursors()) == [0, 1, 2, 3]

    QTest.keyClick(editor, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    press(editor, "alt+shift+i")
    QTest.keyClicks(editor, ";")
    # The selection only reaches the start of the empty last line.
    assert editor.toPlainText() == "word;\nmore;\nword;\n"


def test_the_selection_keys_are_typed_as_usual_outside_a_file(
    window, lines, wait_until
):
    editor = window.open_file(lines)
    show(window, wait_until)
    run(window, "edit.find")
    field = window.find_bar.find_field
    wait_until(field.hasFocus)
    ran = []
    keys = []
    for command in window.commands:
        if command.id.startswith("selection."):
            command.action.triggered.connect(
                lambda _checked=False, command=command: ran.append(command.id)
            )
            keys.append(command.default_key)
    assert len(keys) == 6

    for key in keys:
        press(field, key)

    assert ran == []
    assert editor.toPlainText() == "word\nmore\nword\n"
    # Nor does the terminal give them up, as it does the window's shortcuts:
    # there, on Windows, the key for the next occurrence ends a shell's input.
    assert not window.terminal_view._is_shortcut(to_key_sequence("cmd+d")[0])
    assert window.terminal_view._is_shortcut(to_key_sequence("cmd+f")[0])


def test_a_selection_command_run_from_the_menu_bar_needs_a_file_in_focus(
    window, lines, wait_until
):
    # Chosen from the menu, a command runs whatever has keyboard focus, even
    # the find bar.
    editor = window.open_file(lines)
    show(window, wait_until)
    run(window, "edit.find")
    wait_until(window.find_bar.find_field.hasFocus)

    run(window, "selection.moveLineDown")
    assert editor.toPlainText() == "word\nmore\nword\n"

    editor.setFocus()
    run(window, "selection.moveLineDown")
    assert editor.toPlainText() == "more\nword\nword\n"


# Commenting lines out


def test_the_comment_key_comments_out_the_line_being_typed_in(
    window, tmp_path, wait_until
):
    path = tmp_path / "app.py"
    path.write_text("x = 1\ny = 2\n")
    editor = window.open_file(path)
    show(window, wait_until)
    wait_until(editor.hasFocus)

    press(editor, "cmd+/")
    assert editor.toPlainText() == "# x = 1\ny = 2\n"
    assert tab_titles(window) == ["app.py •"]

    press(editor, "cmd+/")
    assert editor.toPlainText() == "x = 1\ny = 2\n"


def test_toggle_line_comment_says_so_when_the_language_has_no_comments(
    window, tmp_path, wait_until
):
    path = tmp_path / "changes.diff"
    path.write_text("+added\n")
    editor = window.open_file(path)
    show(window, wait_until)
    wait_until(editor.hasFocus)

    run(window, "view.commandPalette")
    take_match(window, "toggle line comment")

    assert editor.toPlainText() == "+added\n"
    assert window.statusBar().currentMessage() == (
        "Pyde does not know how to write a comment in this file"
    )


def test_the_comment_key_is_typed_as_usual_outside_a_file(window, file, wait_until):
    window.open_file(file)
    show(window, wait_until)
    ran = []
    window.commands["edit.toggleLineComment"].action.triggered.connect(ran.append)

    run(window, "edit.find")
    press(window.focusWidget(), "cmd+/")

    assert ran == []
    # In the terminal the key is the shell's.
    assert not window.terminal_view._is_shortcut(to_key_sequence("cmd+/")[0])


# Go to File


def test_go_to_file_lists_the_folder_and_opens_the_choice(window, tmp_path, wait_until):
    folder = tmp_path / "project"
    (folder / "src").mkdir(parents=True)
    (folder / "src" / "editor.py").write_text("")
    (folder / "README.md").write_text("")
    window.open_folder(folder)
    show(window, wait_until)

    press(window, "cmd+p")
    assert window.palette.isVisible()
    QTest.keyClicks(window.palette.field, "edit")
    QTest.keyClick(window.palette.field, Qt.Key.Key_Return)

    assert tab_titles(window) == ["editor.py"]
    assert window.current_editor().path == folder / "src" / "editor.py"
    assert window.palette.isHidden()


def test_go_to_file_without_a_folder_explains_itself(window):
    run(window, "file.goToFile")

    assert window.palette.isHidden()
    assert window.statusBar().currentMessage() == "Open a folder to use Go to File"


def listed(window):
    """What the palette lists."""
    matches = window.palette.matches
    return [matches.item(row).text() for row in range(matches.count())]


def place(window):
    """What the status bar says of where the cursor is; None if nothing."""
    label = window.place_label
    return label.text() if label.isVisibleTo(window) else None


@pytest.fixture
def ten_lines(tmp_path):
    """A folder with a file of ten ten_lines, `lines.txt`, and another file."""
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "lines.txt").write_text("".join(f"line {n}\n" for n in range(1, 11)))
    (folder / "other.md").write_text("# One\n\n# Two\n")
    return folder


def test_go_to_file_takes_a_line_to_go_to_after_the_name(window, ten_lines, wait_until):
    window.open_folder(ten_lines)
    show(window, wait_until)

    run(window, "file.goToFile")
    QTest.keyClicks(window.palette.field, "lin:")
    # The line, and the colon before it, are no part of the name looked for.
    assert listed(window) == ["lines.txt"]
    QTest.keyClicks(window.palette.field, "7")
    assert listed(window) == ["lines.txt"]
    QTest.keyClick(window.palette.field, Qt.Key.Key_Return)

    editor = window.current_editor()
    assert tab_titles(window) == ["lines.txt"]
    assert editor.textCursor().block().text() == "line 7"
    assert editor.hasFocus()
    assert place(window) == "Line 7, Column 1"


def test_go_to_file_takes_a_column_after_the_line(window, ten_lines):
    window.open_folder(ten_lines)

    run(window, "file.goToFile")
    take_match(window, "lines:3:6")

    assert window.current_editor().place() == (3, 6)
    assert place(window) == "Line 3, Column 6"


def test_go_to_line_goes_to_a_line_of_the_current_file(window, ten_lines, wait_until):
    window.open_folder(ten_lines)
    editor = window.open_file(ten_lines / "lines.txt")
    show(window, wait_until)

    wait_until(editor.hasFocus)
    press(editor, window.commands["edit.goToLine"].default_key)
    assert window.palette.isVisible()
    assert window.palette.field.text() == ":"
    assert listed(window) == ["Type a line of lines.txt to go to, from 1 to 11"]

    QTest.keyClicks(window.palette.field, "4")
    assert listed(window) == ["Go to line 4 of lines.txt"]
    QTest.keyClicks(window.palette.field, ":3")
    assert listed(window) == ["Go to line 4, column 3 of lines.txt"]
    QTest.keyClick(window.palette.field, Qt.Key.Key_Return)

    assert window.palette.isHidden()
    assert editor.place() == (4, 3)
    assert editor.hasFocus()
    assert tab_titles(window) == ["lines.txt"]


def test_the_key_for_go_to_line_is_one_that_find_next_has_not_taken(window):
    keys = {command.id: command.default_key for command in window.commands}

    assert keys["edit.goToLine"] == ("ctrl+g" if sys.platform == "darwin" else "alt+g")
    assert to_key_sequence(keys["edit.goToLine"]) != to_key_sequence(
        keys["edit.findNext"]
    )


def test_the_key_for_go_to_line_works_from_the_file_tree_too(
    window, ten_lines, wait_until
):
    window.open_folder(ten_lines)
    show(window, wait_until)
    # A click on a file in the tree shows it, and leaves keyboard focus there.
    click_in_tree(window, wait_until, "lines.txt")
    assert window.file_tree.hasFocus()

    press(window.file_tree, window.commands["edit.goToLine"].default_key)
    take_match(window, "6")

    editor = window.current_editor()
    assert editor.place() == (6, 1)
    assert editor.hasFocus()


def test_the_key_for_go_to_line_is_left_to_whatever_runs_in_the_terminal(window):
    key = to_key_sequence(window.commands["edit.goToLine"].default_key)[0]

    # A shell cancels a search with ctrl+g, among other uses of it.
    assert not window.terminal_view._is_shortcut(key)


def test_go_to_line_needs_no_folder_to_be_open(window, ten_lines):
    editor = window.open_file(ten_lines / "lines.txt")

    run(window, "edit.goToLine")
    take_match(window, "9")

    assert editor.place() == (9, 1)


def test_go_to_line_works_in_a_file_that_has_never_been_saved(window):
    run(window, "file.new")
    editor = window.current_editor()
    editor.setPlainText("one\ntwo\nthree")

    run(window, "edit.goToLine")
    assert listed(window) == ["Type a line of Untitled to go to, from 1 to 3"]
    take_match(window, "2")

    assert editor.place() == (2, 1)


def test_choosing_before_a_line_is_typed_goes_nowhere(window, ten_lines):
    editor = window.open_file(ten_lines / "lines.txt")
    editor.go_to(5, 2)

    run(window, "edit.goToLine")
    QTest.keyClick(window.palette.field, Qt.Key.Key_Return)

    assert window.palette.isHidden()
    assert editor.place() == (5, 2)


def test_go_to_line_without_a_file_explains_itself(window):
    run(window, "edit.goToLine")

    assert window.palette.isHidden()
    assert window.statusBar().currentMessage() == "Open a file to go to a line in it"


def test_a_file_can_be_named_after_go_to_line_has_opened_the_palette(window, ten_lines):
    window.open_folder(ten_lines)
    window.open_file(ten_lines / "other.md")

    run(window, "edit.goToLine")
    window.palette.field.clear()
    take_match(window, "lines:2")

    assert tab_titles(window) == ["other.md", "lines.txt"]
    assert window.current_editor().place() == (2, 1)


def test_going_to_a_line_of_a_previewed_file_shows_its_text(window, ten_lines):
    window.open_file(ten_lines / "other.md")
    run(window, "view.togglePreview")
    assert window.current_view().previewing

    run(window, "edit.goToLine")
    take_match(window, "3")

    assert not window.current_view().previewing
    assert window.current_editor().place() == (3, 1)
    assert window.tabs.view_picker.currentText() == "Raw"


# Where the cursor is, in the status bar


def test_the_status_bar_says_where_the_cursor_is(window, ten_lines):
    assert place(window) is None

    editor = window.open_file(ten_lines / "lines.txt")
    assert place(window) == "Line 1, Column 1"

    editor.go_to(3, 5)
    assert place(window) == "Line 3, Column 5"

    window.close_tab()
    assert place(window) is None


def test_the_status_bar_follows_the_tab_and_the_side_in_use(window, ten_lines):
    first = window.open_file(ten_lines / "lines.txt")
    first.go_to(8, 2)
    second = window.open_file(ten_lines / "other.md")
    second.go_to(3, 1)
    assert place(window) == "Line 3, Column 1"

    run(window, "view.previousTab")
    assert place(window) == "Line 8, Column 2"

    # Side by side, it is the side in use that the status bar speaks of.
    run(window, "view.moveTabToOtherSide")
    assert place(window) == "Line 8, Column 2"
    run(window, "view.focusOtherSide")
    assert place(window) == "Line 3, Column 1"

    # A cursor that moves in the file not in use changes nothing.
    first.go_to(1, 1)
    assert place(window) == "Line 3, Column 1"


def test_the_status_bar_says_nothing_of_the_cursor_while_a_preview_shows(
    window, ten_lines
):
    window.open_file(ten_lines / "other.md")
    assert place(window) == "Line 1, Column 1"

    run(window, "view.togglePreview")
    assert place(window) is None

    run(window, "view.togglePreview")
    assert place(window) == "Line 1, Column 1"


# A file opened with a line to go to


def test_a_path_with_a_line_after_it_opens_the_file_at_that_line(window, ten_lines):
    window.open_path(Path(f"{ten_lines / 'lines.txt'}:6"))

    assert tab_titles(window) == ["lines.txt"]
    assert window.current_editor().path == ten_lines / "lines.txt"
    assert place(window) == "Line 6, Column 1"


def test_a_path_can_have_a_column_after_its_line(window, ten_lines):
    window.open_on_request(Path(f"{ten_lines / 'lines.txt'}:6:4"))

    assert place(window) == "Line 6, Column 4"


def test_a_path_with_a_line_goes_to_it_in_a_file_that_is_open_already(
    window, ten_lines
):
    editor = window.open_file(ten_lines / "lines.txt")
    window.open_file(ten_lines / "other.md")

    window.open_path(Path(f"{ten_lines / 'lines.txt'}:2"))

    assert tab_titles(window) == ["lines.txt", "other.md"]
    assert window.current_editor() is editor
    assert place(window) == "Line 2, Column 1"


@pytest.mark.skipif(sys.platform == "win32", reason="no file name has a colon there")
def test_a_file_whose_own_name_ends_in_a_colon_and_a_number_is_opened_as_it_is(
    window, ten_lines
):
    (ten_lines / "lines.txt:6").write_text("the file itself\n")

    window.open_path(ten_lines / "lines.txt:6")

    assert tab_titles(window) == ["lines.txt:6"]
    assert window.current_editor().toPlainText() == "the file itself\n"


def test_a_line_in_a_file_that_is_not_there_is_reported_as_the_file_missing(
    window, ten_lines
):
    window.open_path(ten_lines / "missing.txt:6")

    assert window.tabs.count() == 0
    assert window.statusBar().currentMessage() == (
        "Cannot open missing.txt: No such file or directory"
    )


# The Command Palette


def test_the_command_palette_lists_every_other_command_by_name(window, wait_until):
    show(window, wait_until)

    press(window, "cmd+shift+p")

    assert window.palette.isVisible()
    matches = window.palette.matches
    listed = [matches.item(row).text() for row in range(matches.count())]
    titles = [command.action.text() for command in window.commands]
    assert listed == sorted(set(titles) - {"Command Palette…"})
    # No two commands share a name, which would leave one of them out.
    assert len(listed) == len(titles) - 1


def test_the_command_palette_runs_the_command_chosen(window):
    run(window, "view.commandPalette")

    take_match(window, "new file")

    assert tab_titles(window) == ["Untitled"]
    assert window.palette.isHidden()


def test_a_command_from_the_palette_acts_on_the_file_being_typed_in(
    window, file, wait_until
):
    show(window, wait_until)
    editor = window.open_file(file)
    editor.setPlainText("one\ntwo")
    wait_until(editor.hasFocus)

    run(window, "view.commandPalette")
    take_match(window, "add cursor below")

    assert len(editor.cursors()) == 2
    assert editor.hasFocus()


def test_the_command_palette_can_be_swapped_for_go_to_file(
    window, file, tmp_path, wait_until
):
    window.open_folder(tmp_path)
    show(window, wait_until)
    editor = window.open_file(file)
    wait_until(editor.hasFocus)

    run(window, "view.commandPalette")
    take_match(window, "go to file")

    assert window.palette.isVisible()
    assert window.palette.field.placeholderText() == (
        "Go to file (add :42 for a line of it)"
    )
    QTest.keyClick(window.palette.field, Qt.Key.Key_Escape)
    assert editor.hasFocus()


# Terminal


def test_toggling_the_terminal_moves_keyboard_focus_with_it(window, file, wait_until):
    editor = window.open_file(file)
    show(window, wait_until)
    terminal = window.terminal_view

    press(window, "ctrl+`")
    assert window.panel_dock.isVisible()
    focused = window.focusWidget()
    assert focused is terminal or terminal.isAncestorOf(focused)

    press(window, "ctrl+`")
    assert not window.panel_dock.isVisible()
    assert editor.hasFocus()


def test_showing_the_terminal_for_the_first_time_starts_it_ready_to_type_in(
    window, wait_until
):
    show(window, wait_until)

    press(window, "ctrl+`")

    wait_until(lambda: window.terminal_view.running, timeout=30)
    wait_until(lambda: typing_in_the_terminal(window))


def test_keys_a_web_page_would_keep_still_run_commands_from_the_terminal(
    window, wait_until
):
    show(window, wait_until)
    run(window, "view.toggleTerminal")
    wait_until(lambda: window.terminal_view.running, timeout=30)
    window.terminal_view.focus_terminal()
    wait_until(lambda: typing_in_the_terminal(window))
    ran = []
    for command_id in ("view.toggleFileTree", "view.collapseFolders"):
        window.commands[command_id].action.triggered.connect(
            lambda _checked=False, command_id=command_id: ran.append(command_id)
        )

    # To a web page that is editing text, these are bold and underline.
    press(window.focusWidget(), "cmd+b")
    press(window.focusWidget(), "cmd+u")

    assert ran == ["view.toggleFileTree", "view.collapseFolders"]


def test_opening_a_folder_points_the_terminal_at_it(window, tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()

    window.open_folder(folder)

    assert window.terminal_view.folder == folder


def test_a_window_closed_while_its_terminal_was_loading_gets_no_shell(
    window, wait_until
):
    loaded = []
    window.terminal_view.started.connect(lambda: loaded.append(True))
    window.show()
    run(window, "view.toggleTerminal")

    window.close()
    wait_until(lambda: loaded, timeout=30)

    assert not window.terminal_view.running


def test_closing_the_window_ends_the_terminals_shell(window, wait_until):
    show(window, wait_until)
    run(window, "view.toggleTerminal")
    wait_until(lambda: window.terminal_view.running, timeout=30)

    window.close()

    assert not window.terminal_view.running


# Dev containers


def connect(window, wait_until):
    """Click "Reopen in Container" and wait for the terminal to be inside."""
    window.notice_bar.action_button.click()
    wait_until(lambda: window.container_label.isVisibleTo(window), timeout=30)


def test_a_folder_with_a_dev_container_offers_to_reopen_in_it(window, project):
    window.open_folder(project)

    assert not window.notice_bar.isHidden()
    assert window.notice_bar.label.text() == (
        "This folder has a dev container configuration."
    )
    assert window.notice_bar.action_button.text() == "Reopen in Container"


def test_a_folder_without_one_offers_nothing(window, tmp_path):
    window.open_folder(tmp_path)

    assert window.notice_bar.isHidden()
    run(window, "devcontainer.reopenInContainer")
    assert "no dev container configuration" in window.statusBar().currentMessage()


def test_a_configuration_pyde_cannot_use_says_why_and_offers_no_button(window, project):
    config = project / ".devcontainer" / "devcontainer.json"
    config.write_text('{"image": "python:3"}')

    window.open_folder(project)

    assert "can't be used" in window.notice_bar.label.text()
    assert "this one uses 'image'" in window.notice_bar.label.text()
    assert window.notice_bar.action_button.isHidden()


def test_reopening_in_the_container_moves_the_terminal_into_it(
    window, project, fake_docker, wait_until
):
    show(window, wait_until)
    window.open_folder(project)

    connect(window, wait_until)

    assert window.windowTitle() == "project [Dev Container: Sample] — Pyde"
    assert window.container_label.text() == "Dev Container: Sample"
    assert window.notice_bar.isHidden()
    wait_until(lambda: fake_docker.shell_calls)
    [shell] = fake_docker.shell_calls
    assert shell[shell.index("--workdir") + 1] == "/workspace"


def test_a_failed_start_is_reported_with_a_way_to_retry(
    window, project, fake_docker, wait_until
):
    fake_docker.set_up_exit_code(1)
    show(window, wait_until)
    window.open_folder(project)

    window.notice_bar.action_button.click()
    wait_until(lambda: "did not start" in window.notice_bar.label.text(), timeout=30)

    assert window.notice_bar.action_button.text() == "Retry"
    assert window.container_label.isHidden()
    assert window.windowTitle() == "project — Pyde"

    fake_docker.set_up_exit_code(0)
    connect(window, wait_until)
    assert len(fake_docker.calls_to("up")) == 2


def test_reopening_locally_leaves_the_container_and_offers_it_again(
    window, project, fake_docker, wait_until
):
    show(window, wait_until)
    window.open_folder(project)
    connect(window, wait_until)

    run(window, "devcontainer.reopenLocally")

    assert window.windowTitle() == "project — Pyde"
    assert window.container_label.isHidden()
    assert window.notice_bar.action_button.text() == "Reopen in Container"
    wait_until(lambda: fake_docker.stopped)


def test_opening_another_folder_leaves_the_container(
    window, project, fake_docker, tmp_path, wait_until
):
    other = tmp_path / "other"
    other.mkdir()
    show(window, wait_until)
    window.open_folder(project)
    connect(window, wait_until)

    window.open_folder(other)

    assert window.windowTitle() == "other — Pyde"
    assert window.container_label.isHidden()
    assert window.notice_bar.isHidden()
    wait_until(lambda: fake_docker.stopped)


def test_closing_the_window_stops_the_containers(
    window, project, fake_docker, wait_until
):
    show(window, wait_until)
    window.open_folder(project)
    connect(window, wait_until)

    window.close()

    wait_until(lambda: fake_docker.stopped)


def add_to_config(project, **properties):
    path = project / ".devcontainer" / "devcontainer.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **properties}))


def test_rebuild_container_replaces_the_containers(
    window, project, fake_docker, wait_until
):
    show(window, wait_until)
    window.open_folder(project)
    connect(window, wait_until)

    run(window, "devcontainer.rebuild")
    wait_until(lambda: len(fake_docker.calls_to("up")) == 2, timeout=30)

    first, second = fake_docker.calls_to("up")
    assert "--force-recreate" not in first
    assert "--build" in second and "--force-recreate" in second


def test_a_failed_lifecycle_command_is_reported_once_connected(
    window, project, fake_docker, wait_until
):
    add_to_config(project, postCreateCommand="install-things")
    fake_docker.set_failing_command("install-things")
    show(window, wait_until)
    window.open_folder(project)

    connect(window, wait_until)

    assert window.container_label.text() == "Dev Container: Sample"
    assert not window.notice_bar.isHidden()
    assert "postCreateCommand failed" in window.notice_bar.label.text()


def test_the_configuration_is_read_again_when_reopening(
    window, project, fake_docker, wait_until
):
    show(window, wait_until)
    window.open_folder(project)
    # Edited after the folder was opened.
    add_to_config(project, name="Renamed")

    connect(window, wait_until)

    assert window.container_label.text() == "Dev Container: Renamed"


def test_reconnecting_does_not_stop_the_containers_first(
    window, project, fake_docker, wait_until
):
    show(window, wait_until)
    window.open_folder(project)
    connect(window, wait_until)
    wait_until(lambda: len(fake_docker.shell_calls) == 1)

    run(window, "devcontainer.reopenInContainer")
    wait_until(lambda: len(fake_docker.shell_calls) == 2, timeout=30)

    assert not fake_docker.stopped


def test_a_bring_up_waits_for_the_containers_to_finish_stopping(
    window, project, fake_docker, wait_until
):
    fake_docker.set_stop_seconds(1.5)
    show(window, wait_until)
    window.open_folder(project)
    connect(window, wait_until)
    wait_until(lambda: len(fake_docker.shell_calls) == 1)

    # Leave, and come straight back while the containers are still stopping.
    run(window, "devcontainer.reopenLocally")
    run(window, "devcontainer.reopenInContainer")
    wait_until(lambda: len(fake_docker.shell_calls) == 2, timeout=30)

    # The second `up` waited for the stop, which would otherwise have taken
    # down the containers it started.
    steps = [
        "up" if "up" in call else "stop-finished"
        for call in fake_docker.calls
        if "up" in call or call == ["stop-finished"]
    ]
    assert steps == ["up", "stop-finished", "up"]


# Settings


def test_open_settings_creates_the_file_and_opens_it_in_a_tab(window, tmp_path):
    run(window, "preferences.openSettings")

    assert tab_titles(window) == ["settings.json"]
    assert window.current_editor().path == tmp_path / "config" / "settings.json"
    assert "theme" in window.current_editor().toPlainText()


def test_saving_the_settings_file_in_pyde_recolors_open_code(
    window, tmp_path, color_at, wait_until
):
    code = tmp_path / "script.py"
    code.write_text("return 1\n")
    script = window.open_file(code)
    wait_until(lambda: color_at(script.document(), 0, 0) == "#008000")

    run(window, "preferences.openSettings")
    window.current_editor().setPlainText('{"theme": {"light": "xcode"}}')
    window.save()

    wait_until(lambda: color_at(script.document(), 0, 0) == "#a90d91")
    assert window.statusBar().currentMessage() == "Settings reloaded"


def test_toggle_word_wrap_from_the_palette_writes_the_setting(window, file, tmp_path):
    editor = window.open_file(file)
    settings = tmp_path / "config" / "settings.json"
    mode = QPlainTextEdit.LineWrapMode

    run(window, "view.commandPalette")
    take_match(window, "word wrap")

    assert jsonc.loads(settings.read_text()) == {"word_wrap": True}
    assert editor.lineWrapMode() == mode.WidgetWidth
    assert window.statusBar().currentMessage() == "Word wrap on"

    run(window, "view.toggleWordWrap")

    assert jsonc.loads(settings.read_text()) == {"word_wrap": False}
    assert editor.lineWrapMode() == mode.NoWrap
    assert window.statusBar().currentMessage() == "Word wrap off"


def test_toggling_word_wrap_shows_in_the_settings_file_if_it_is_open(window):
    run(window, "preferences.openSettings")
    tab = window.current_editor()

    run(window, "view.toggleWordWrap")

    assert tab.toPlainText().endswith('\n  "word_wrap": true\n}\n')
    assert tab.toPlainText() == tab.path.read_text()
    assert not tab.document().isModified()
    assert tab_titles(window) == ["settings.json"]


def test_toggling_word_wrap_waits_for_unsaved_settings_to_be_saved(window):
    run(window, "preferences.openSettings")
    tab = window.current_editor()
    saved = tab.path.read_text()
    tab.insertPlainText("// mine\n")

    run(window, "view.toggleWordWrap")

    assert tab.path.read_text() == saved
    assert tab.lineWrapMode() == QPlainTextEdit.LineWrapMode.NoWrap
    assert window.statusBar().currentMessage() == (
        "Save settings.json before toggling word wrap"
    )


# Code folding


@pytest.fixture
def package(tmp_path):
    path = tmp_path / "package.json"
    path.write_text('{\n  "scripts": {\n    "test": "pytest"\n  }\n}\n')
    return path


def folded_lines(editor):
    """The numbers of the lines that are folded away, counted from 1."""
    document = editor.document()
    return [
        number + 1
        for number in range(document.blockCount())
        if not document.findBlockByNumber(number).isVisible()
    ]


def test_the_fold_keys_fold_and_unfold_the_file_being_typed_in(
    window, package, wait_until
):
    editor = window.open_file(package)
    show(window, wait_until)
    wait_until(editor.hasFocus)
    QTest.keyClick(editor, Qt.Key.Key_Down)
    QTest.keyClick(editor, Qt.Key.Key_Down)

    press(editor, "cmd+alt+[")
    assert folded_lines(editor) == [3]
    assert editor.textCursor().blockNumber() == 1
    press(editor, "cmd+alt+]")
    assert folded_lines(editor) == []

    press(editor, "cmd+k cmd+0")
    assert folded_lines(editor) == [2, 3, 4]
    press(editor, "cmd+k cmd+j")
    assert folded_lines(editor) == []


def test_fold_all_from_the_palette_folds_the_file_that_was_being_typed_in(
    window, package, wait_until
):
    editor = window.open_file(package)
    show(window, wait_until)
    wait_until(editor.hasFocus)

    run(window, "view.commandPalette")
    take_match(window, "Fold All")

    assert folded_lines(editor) == [2, 3, 4]
    assert editor.hasFocus()


def test_folding_a_kind_of_file_that_the_settings_do_not_list_explains_itself(
    window, file, wait_until
):
    editor = window.open_file(file)
    show(window, wait_until)
    wait_until(editor.hasFocus)

    for command in ("view.fold", "view.unfold", "view.foldAll", "view.unfoldAll"):
        window.statusBar().clearMessage()
        run(window, command)

        assert window.statusBar().currentMessage() == (
            "This kind of file is not among those that code_folding lists"
            " in the settings"
        )


def test_the_code_folding_setting_applies_to_the_files_that_are_open(
    window, package, tmp_path, wait_until
):
    code = tmp_path / "script.py"
    code.write_text("def main():\n    return 1\n")
    script = window.open_file(code)
    editor = window.open_file(package)
    editor.fold_all()
    assert folded_lines(editor) == [2, 3, 4]
    assert not script.folding

    run(window, "preferences.openSettings")
    window.current_editor().setPlainText('{"code_folding": [".py"]}')
    window.save()

    wait_until(lambda: script.folding)
    assert not editor.folding
    assert folded_lines(editor) == []
    assert window.statusBar().currentMessage() == "Settings reloaded"
    # The settings file is itself one of the kind that no longer folds.
    assert not window.current_editor().folding


def test_a_mistake_in_the_settings_file_shows_in_the_status_bar(qapp, tmp_path):
    (tmp_path / "settings.json").write_text('{"theme": {"dark": "no-such-style"}}')

    window = MainWindow(config_dir=tmp_path)

    assert "unknown style 'no-such-style'" in window.statusBar().currentMessage()
    window.close()


# Previews


@pytest.fixture
def readme(tmp_path):
    path = tmp_path / "README.md"
    path.write_text("# Title\n\nSome **bold** text.\n")
    return path


def choose(window, label, side=None):
    """Pick an item in the Raw/Preview picker, as a click on it would. The
    picker is the one on the side in use, unless another side is given."""
    picker = (side or window.tabs).view_picker
    picker.setCurrentIndex(picker.findText(label))
    picker.activated.emit(picker.currentIndex())


def test_the_picker_shows_only_for_files_that_have_a_preview(
    window, file, readme, tmp_path
):
    assert not window.tabs.view_picker.isVisibleTo(window)

    window.open_file(file)
    assert not window.tabs.view_picker.isVisibleTo(window)

    window.open_file(readme)
    assert window.tabs.view_picker.isVisibleTo(window)
    assert window.tabs.view_picker.currentText() == "Raw"

    for name in ("data.csv", "data.tsv"):
        (tmp_path / name).write_text("a\n1\n")
        window.open_file(tmp_path / name)
        assert window.tabs.view_picker.isVisibleTo(window)

    window.tabs.setCurrentIndex(0)
    assert not window.tabs.view_picker.isVisibleTo(window)


def test_choosing_preview_renders_the_file_and_raw_brings_the_text_back(window, readme):
    editor = window.open_file(readme)

    choose(window, "Preview")
    view = window.current_view()
    assert view.previewing
    assert view.currentWidget().toPlainText() == "Title\nSome bold text."

    choose(window, "Raw")
    assert view.currentWidget() is editor
    assert editor.toPlainText() == "# Title\n\nSome **bold** text.\n"


def test_a_csv_file_previews_as_a_table(window, tmp_path):
    path = tmp_path / "people.csv"
    path.write_text("name,age\nAda,36\n")
    window.open_file(path)

    choose(window, "Preview")

    model = window.current_view().currentWidget().model()
    assert model.headerData(1, Qt.Orientation.Horizontal) == "age"
    assert model.index(0, 0).data() == "Ada"


def test_each_tab_remembers_its_own_choice(window, readme, tmp_path):
    other = tmp_path / "OTHER.md"
    other.write_text("plain\n")
    window.open_file(readme)
    choose(window, "Preview")
    window.open_file(other)
    assert window.tabs.view_picker.currentText() == "Raw"

    window.tabs.setCurrentIndex(0)

    assert window.tabs.view_picker.currentText() == "Preview"
    assert window.current_view().previewing


def test_the_toggle_preview_key_switches_back_and_forth(window, readme, wait_until):
    window.open_file(readme)
    show(window, wait_until)

    press(window, "cmd+shift+v")
    assert window.current_view().previewing
    assert window.tabs.view_picker.currentText() == "Preview"

    press(window, "cmd+shift+v")
    assert not window.current_view().previewing
    assert window.tabs.view_picker.currentText() == "Raw"


def test_toggling_preview_on_a_file_without_one_explains_itself(window, file):
    window.open_file(file)

    run(window, "view.togglePreview")

    assert not window.current_view().previewing
    assert window.statusBar().currentMessage() == (
        "Only Markdown, CSV, and TSV files have a preview"
    )


def test_find_leaves_the_preview_so_that_the_text_can_be_searched(window, readme):
    editor = window.open_file(readme)
    choose(window, "Preview")

    run(window, "edit.find")

    assert not window.current_view().previewing
    assert window.tabs.view_picker.currentText() == "Raw"
    assert not window.find_bar.isHidden()
    window.find_bar.find_field.setText("bold")
    run(window, "edit.findNext")
    assert editor.textCursor().selectedText() == "bold"


def test_saving_under_a_name_with_a_preview_brings_the_picker(
    window, tmp_path, monkeypatch
):
    target = tmp_path / "notes.md"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    window.new_file()
    window.current_editor().insertPlainText("# Notes\n")
    assert not window.tabs.view_picker.isVisibleTo(window)

    window.save()

    assert window.tabs.view_picker.isVisibleTo(window)


def test_saving_a_previewed_file_as_a_kind_without_one_returns_to_the_text(
    window, readme, tmp_path, monkeypatch
):
    target = tmp_path / "readme.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))
    window.open_file(readme)
    choose(window, "Preview")

    run(window, "file.saveAs")

    assert not window.current_view().previewing
    assert not window.tabs.view_picker.isVisibleTo(window)


def test_a_previewed_file_with_unsaved_changes_still_asks_before_closing(
    window, readme, monkeypatch
):
    answer_unsaved_changes(monkeypatch, BUTTON.Cancel)
    window.open_file(readme).appendPlainText("more")
    choose(window, "Preview")

    assert not window.close_tab()

    assert tab_titles(window) == ["README.md •"]


def test_the_previewed_file_can_be_saved_and_closed(window, readme):
    window.open_file(readme).appendPlainText("more")
    choose(window, "Preview")

    assert window.save()
    assert window.close_tab()

    assert readme.read_text().endswith("more")
    assert window.tabs.count() == 0


# Find in Files


@pytest.fixture
def haystack(tmp_path):
    """A folder with a needle in two of its files."""
    folder = tmp_path / "haystack"
    folder.mkdir()
    (folder / "notes.txt").write_text("one\ntwo needle\n")
    (folder / "README.md").write_text("# Title\n\nA **needle** here\n")
    (folder / "empty.txt").write_text("nothing\n")
    return folder


def search_for(window, wait_until, query):
    """Search the open folder, and return the rows of results by file name."""
    panel = window.search_panel
    panel.field.setText(query)
    panel.search()
    wait_until(lambda: not panel.searching)
    files = [
        panel.results.topLevelItem(row)
        for row in range(panel.results.topLevelItemCount())
    ]
    return {
        file.text(0): [file.child(row) for row in range(file.childCount())]
        for file in files
    }


def choose_result(window, row):
    window.search_panel.results.itemDoubleClicked.emit(row, 0)


def test_find_in_files_shows_the_search_ready_to_type(window, haystack, wait_until):
    window.open_folder(haystack)
    show(window, wait_until)
    assert not window.panel_dock.isVisible()

    press(window, "cmd+shift+f")

    assert window.panel_dock.isVisible()
    assert window.panel.currentWidget() is window.search_panel
    assert window.search_panel.field.hasFocus()
    # The terminal, behind the search, has still not been asked for.
    assert window.terminal_view.page().requestedUrl().isEmpty()


def test_find_in_files_starts_from_the_selected_text(window, haystack):
    window.open_folder(haystack)
    window.open_file(haystack / "notes.txt").select(2, 4, 6)

    run(window, "edit.findInFiles")

    assert window.search_panel.field.text() == "needle"
    assert window.search_panel.field.selectedText() == "needle"


def test_find_in_files_keeps_its_text_when_whole_lines_are_selected(window, haystack):
    window.open_folder(haystack)
    window.open_file(haystack / "notes.txt").selectAll()
    window.search_panel.field.setText("before")

    run(window, "edit.findInFiles")

    assert window.search_panel.field.text() == "before"


def test_find_in_files_needs_an_open_folder(window):
    run(window, "edit.findInFiles")

    assert window.statusBar().currentMessage() == "Open a folder to use Find in Files"
    assert window.panel.currentWidget() is window.terminal_view


def test_the_terminal_key_brings_the_terminal_in_front_of_the_search(
    window, haystack, wait_until
):
    window.open_folder(haystack)
    show(window, wait_until)
    terminal = window.terminal_view
    run(window, "edit.findInFiles")

    press(window, "ctrl+`")
    assert window.panel_dock.isVisible()
    assert window.panel.currentWidget() is terminal
    focused = window.focusWidget()
    assert focused is terminal or terminal.isAncestorOf(focused)

    press(window, "ctrl+`")
    assert not window.panel_dock.isVisible()


def test_choosing_the_terminals_tab_in_the_panel_starts_it_too(
    window, haystack, wait_until
):
    window.open_folder(haystack)
    show(window, wait_until)
    run(window, "edit.findInFiles")
    tabs = window.panel.tabBar()

    QTest.mouseClick(tabs, Qt.MouseButton.LeftButton, pos=tabs.tabRect(0).center())

    wait_until(lambda: window.terminal_view.running, timeout=30)


def test_choosing_a_search_result_opens_the_file_with_the_text_selected(
    window, haystack, wait_until
):
    window.open_folder(haystack)
    show(window, wait_until)
    results = search_for(window, wait_until, "needle")
    assert sorted(results) == ["README.md", "notes.txt"]

    choose_result(window, results["notes.txt"][0])

    editor = window.current_editor()
    assert editor.path == haystack / "notes.txt"
    assert editor.textCursor().selectedText() == "needle"
    assert editor.textCursor().blockNumber() == 1
    assert editor.hasFocus()


def test_a_search_result_in_a_file_already_open_returns_to_its_tab(
    window, haystack, wait_until
):
    window.open_folder(haystack)
    notes = window.open_file(haystack / "notes.txt")
    window.open_file(haystack / "empty.txt")
    show(window, wait_until)
    results = search_for(window, wait_until, "needle")
    # Keyboard focus is in the search, as it is when a result is chosen.
    run(window, "edit.findInFiles")
    assert window.search_panel.field.hasFocus()

    choose_result(window, results["notes.txt"][0])

    assert tab_titles(window) == ["notes.txt", "empty.txt"]
    assert window.current_editor() is notes
    assert notes.hasFocus()


def test_a_search_result_in_a_previewed_file_shows_its_text(
    window, haystack, wait_until
):
    window.open_folder(haystack)
    window.open_file(haystack / "README.md")
    window.set_previewing(True)
    results = search_for(window, wait_until, "needle")

    choose_result(window, results["README.md"][0])

    assert not window.current_view().previewing
    assert window.current_editor().textCursor().selectedText() == "needle"


def test_a_search_result_whose_file_has_gone_is_reported(
    window, haystack, wait_until, patiently
):
    window.open_folder(haystack)
    results = search_for(window, wait_until, "needle")
    patiently((haystack / "notes.txt").unlink)

    choose_result(window, results["notes.txt"][0])

    assert tab_titles(window) == []
    assert window.statusBar().currentMessage().startswith("Cannot open notes.txt")


def test_escape_in_the_search_returns_to_the_file(window, haystack, wait_until):
    window.open_folder(haystack)
    editor = window.open_file(haystack / "notes.txt")
    show(window, wait_until)
    run(window, "edit.findInFiles")
    assert not editor.hasFocus()

    QTest.keyClick(window.search_panel.field, Qt.Key.Key_Escape)

    assert editor.hasFocus()
    # The results stay where they can be read.
    assert window.panel_dock.isVisible()


def test_the_button_beside_the_tabs_hides_the_panel_and_returns_to_the_file(
    window, haystack, wait_until
):
    window.open_folder(haystack)
    editor = window.open_file(haystack / "notes.txt")
    show(window, wait_until)
    run(window, "edit.findInFiles")
    assert not editor.hasFocus()

    window.panel.cornerWidget().click()

    assert not window.panel_dock.isVisible()
    assert editor.hasFocus()


def test_opening_another_folder_drops_the_search_results(
    window, haystack, tmp_path, wait_until
):
    window.open_folder(haystack)
    assert search_for(window, wait_until, "needle")

    window.open_folder(tmp_path)

    assert window.search_panel.results.topLevelItemCount() == 0


def test_starting_a_dev_container_brings_the_terminal_to_the_front(
    window, project, fake_docker, wait_until
):
    show(window, wait_until)
    window.open_folder(project)
    run(window, "edit.findInFiles")
    assert window.panel.currentWidget() is window.search_panel

    connect(window, wait_until)

    assert window.panel.currentWidget() is window.terminal_view


def test_closing_the_window_stops_a_search(window, haystack):
    window.open_folder(haystack)
    window.search_panel.field.setText("needle")
    window.search_panel.search()
    assert window.search_panel.searching

    window.close()

    assert not window.search_panel.searching


# Dropping files and folders

COPY, REFUSED = Qt.DropAction.CopyAction, Qt.DropAction.IgnoreAction


def drop(window, paths=(), onto=None, text=None, urls=None):
    """Drag files, or text, over part of the window and let go of them there.

    The events go to the window the way the system sends them, which leaves
    Qt to work out which widget each is for. Returns what the window said it
    did with the drop: copied it, or refused it.
    """
    data = QMimeData()
    if paths or urls:
        data.setUrls(urls or [QUrl.fromLocalFile(str(path)) for path in paths])
    if text is not None:
        data.setText(text)
    onto = onto or window.centralWidget()
    point = QPointF(onto.mapTo(window, onto.rect().center()))
    details = (
        Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
        data,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    enter = QDragEnterEvent(point, *details)
    QApplication.sendEvent(window.windowHandle(), enter)
    if not enter.isAccepted():
        return REFUSED
    # Qt accepts each move the way the entry was accepted, before sending it.
    move = QDragMoveEvent(point, *details)
    move.setDropAction(enter.dropAction())
    move.accept()
    QApplication.sendEvent(window.windowHandle(), move)
    released = QDropEvent(point, *details)
    QApplication.sendEvent(window.windowHandle(), released)
    return released.dropAction() if released.isAccepted() else REFUSED


@pytest.fixture
def dropped(tmp_path):
    """A file outside the open folder, to drag in."""
    path = tmp_path / "elsewhere" / "dropped.txt"
    path.parent.mkdir()
    path.write_text("dropped\n")
    return path


@pytest.mark.parametrize(
    "place", ["placeholder", "file tree", "editor", "preview", "terminal"]
)
def test_a_file_dropped_anywhere_on_the_window_opens_in_a_tab(
    window, two_files, readme, dropped, wait_until, place
):
    window.open_folder(two_files)
    show(window, wait_until)
    if place == "placeholder":
        onto = window.centralWidget()
    elif place == "file tree":
        onto = window.file_tree
    elif place == "terminal":
        onto = window.terminal_view
    else:
        onto = window.open_file(readme)
        if place == "preview":
            window.set_previewing(True)
            onto = window.current_view().currentWidget()

    assert drop(window, [dropped], onto) == COPY

    editor = window.current_editor()
    assert editor.path == dropped
    assert editor.toPlainText() == "dropped\n"
    assert editor.hasFocus()
    assert tab_titles(window)[-1] == "dropped.txt"


def test_a_file_dropped_on_the_editor_is_not_typed_into_it(
    window, file, dropped, wait_until
):
    editor = window.open_file(file)
    show(window, wait_until)

    drop(window, [dropped], editor)

    assert editor.toPlainText() == "hello\n"
    assert not editor.document().isModified()


def test_text_dragged_into_the_editor_is_still_typed_there(window, file, wait_until):
    editor = window.open_file(file)
    show(window, wait_until)

    assert drop(window, onto=editor, text="dragged words") != REFUSED

    assert "dragged words" in editor.toPlainText()
    assert tab_titles(window) == ["notes.txt •"]


def test_a_dropped_folder_becomes_the_open_folder(window, two_files, wait_until):
    show(window, wait_until)

    assert drop(window, [two_files]) == COPY

    assert window.folder == two_files
    assert not window.file_tree_dock.isHidden()
    assert tab_titles(window) == []


def test_files_and_a_folder_dropped_together_all_open(
    window, two_files, dropped, file, wait_until
):
    show(window, wait_until)

    drop(window, [dropped, two_files, file])

    assert window.folder == two_files
    assert tab_titles(window) == ["dropped.txt", "notes.txt"]
    assert window.statusBar().currentMessage() == ""


def test_only_the_first_of_several_dropped_folders_is_opened(
    window, two_files, dropped, wait_until
):
    show(window, wait_until)

    drop(window, [two_files, dropped.parent])

    assert window.folder == two_files
    assert window.statusBar().currentMessage() == (
        "Opened project only: one folder can be open at a time"
    )


def test_a_drag_with_no_files_in_it_is_refused(window, two_files, wait_until):
    window.open_folder(two_files)
    show(window, wait_until)
    link = [QUrl("https://example.com/page.html")]

    assert drop(window, urls=link, onto=window.file_tree) == REFUSED
    assert drop(window, text="words", onto=window.file_tree) == REFUSED

    assert tab_titles(window) == []


# Side by side


def open_files(window, folder, *names):
    """Open files with these names, making them first. Returns their editors."""
    for name in names:
        (folder / name).write_text(f"{name}\n")
    return [window.open_file(folder / name) for name in names]


def side_titles(window):
    """The titles of the tabs on each side, from left to right."""
    return [
        [side.tabText(index) for index in range(side.count())]
        for side in window.sides()
    ]


def test_moving_a_tab_to_the_other_side_shows_two_files_side_by_side(
    window, tmp_path, wait_until
):
    a, b = open_files(window, tmp_path, "a.txt", "b.txt")
    show(window, wait_until)
    assert side_titles(window) == [["a.txt", "b.txt"], []]
    assert window.sides()[1].isHidden()

    press(window, "cmd+\\")

    left, right = window.sides()
    assert side_titles(window) == [["a.txt"], ["b.txt"]]
    assert a.isVisible() and b.isVisible()
    # Each has half the width, but for the divider between them.
    wait_until(lambda: 0 < window.centralWidget().width() - 2 * right.width() < 20)
    assert abs(left.width() - right.width()) <= 1
    assert right.tabToolTip(0) == str(tmp_path / "b.txt")
    # The file that moved is still the one being worked in.
    assert window.tabs is right
    assert window.current_editor() is b
    assert b.hasFocus()


def test_moving_a_sides_last_tab_back_makes_the_window_whole_again(window, tmp_path):
    a, b = open_files(window, tmp_path, "a.txt", "b.txt")
    run(window, "view.moveTabToOtherSide")

    run(window, "view.moveTabToOtherSide")

    left, right = window.sides()
    assert side_titles(window) == [["a.txt", "b.txt"], []]
    assert right.isHidden()
    assert window.tabs is left
    assert window.current_editor() is b


def test_a_lone_tab_has_nothing_to_show_beside(window, file):
    run(window, "view.moveTabToOtherSide")
    assert window.statusBar().currentMessage() == (
        "Open two files to see them side by side"
    )
    window.statusBar().clearMessage()
    window.open_file(file)

    run(window, "view.moveTabToOtherSide")

    assert side_titles(window) == [["notes.txt"], []]
    assert window.statusBar().currentMessage() == (
        "Open two files to see them side by side"
    )


def test_two_markdown_files_can_be_previewed_side_by_side(
    window, readme, tmp_path, wait_until
):
    other = tmp_path / "OTHER.md"
    other.write_text("plain\n")
    window.open_file(readme)
    window.open_file(other)
    show(window, wait_until)
    press(window, "cmd+\\")
    left, right = window.sides()

    press(window, "cmd+shift+v")
    choose(window, "Preview", left)

    for side in (left, right):
        assert side.currentWidget().previewing
        assert side.currentWidget().currentWidget().isVisible()
        assert side.view_picker.isVisibleTo(window)
        assert side.view_picker.currentText() == "Preview"
    assert left.currentWidget().currentWidget().toPlainText() == (
        "Title\nSome bold text."
    )
    assert right.currentWidget().currentWidget().toPlainText() == "plain"
    # The picker that was used last says which side is in use.
    assert window.tabs is left

    choose(window, "Raw", right)

    assert not right.currentWidget().previewing
    assert left.currentWidget().previewing
    assert window.current_editor().path == other


def test_a_tab_keeps_its_preview_when_it_moves_across(window, readme, file):
    window.open_file(file)
    window.open_file(readme)
    choose(window, "Preview")

    run(window, "view.moveTabToOtherSide")

    assert window.current_view().previewing
    assert window.tabs.view_picker.currentText() == "Preview"
    assert not window.sides()[0].view_picker.isVisibleTo(window)


def test_a_file_opens_on_the_side_in_use(window, tmp_path):
    open_files(window, tmp_path, "a.txt", "b.txt")
    run(window, "view.moveTabToOtherSide")

    open_files(window, tmp_path, "c.txt")
    assert side_titles(window) == [["a.txt"], ["b.txt", "c.txt"]]

    run(window, "view.focusOtherSide")
    open_files(window, tmp_path, "d.txt")
    assert side_titles(window) == [["a.txt", "d.txt"], ["b.txt", "c.txt"]]


def test_a_file_already_open_on_the_other_side_is_shown_there(window, tmp_path):
    a, b = open_files(window, tmp_path, "a.txt", "b.txt")
    run(window, "view.moveTabToOtherSide")

    again = window.open_file(tmp_path / "a.txt")

    assert again is a
    assert side_titles(window) == [["a.txt"], ["b.txt"]]
    assert window.tabs is window.sides()[0]
    assert window.current_editor() is a


def test_a_file_clicked_in_the_tree_is_shown_on_the_side_it_is_open_on(
    window, two_files, wait_until
):
    window.open_folder(two_files)
    a = window.open_file(two_files / "a.txt")
    window.open_file(two_files / "b.txt")
    show(window, wait_until)
    press(window, "cmd+\\")

    click_in_tree(window, wait_until, "a.txt")

    assert side_titles(window) == [["a.txt"], ["b.txt"]]
    assert window.current_editor() is a
    assert window.file_tree.hasFocus()


def test_typing_follows_to_a_file_shown_on_the_other_side(
    window, two_files, wait_until
):
    a = window.open_file(two_files / "a.txt")
    b = window.open_file(two_files / "b.txt")
    show(window, wait_until)
    press(window, "cmd+\\")
    assert b.hasFocus()

    # Shown the way a click in the tree shows a file, which leaves keyboard
    # focus where it is unless that is in another file.
    window.file_tree.file_clicked.emit(two_files / "a.txt")

    assert window.current_editor() is a
    assert a.hasFocus()


def test_the_focus_key_moves_between_the_sides(window, tmp_path, wait_until):
    a, b = open_files(window, tmp_path, "a.txt", "b.txt")
    show(window, wait_until)
    # With one side there is nowhere to go.
    press(window, "cmd+k cmd+\\")
    assert b.hasFocus()
    press(window, "cmd+\\")

    press(window, "cmd+k cmd+\\")
    assert a.hasFocus()
    assert window.current_editor() is a

    press(window, "cmd+k cmd+\\")
    assert b.hasFocus()
    assert window.current_editor() is b


def test_clicking_in_a_file_makes_its_side_the_one_in_use(window, tmp_path, wait_until):
    a, b = open_files(window, tmp_path, "a.txt", "b.txt")
    show(window, wait_until)
    press(window, "cmd+\\")
    left, right = window.sides()

    QTest.mouseClick(a.viewport(), Qt.MouseButton.LeftButton)
    assert window.tabs is left
    assert window.current_editor() is a

    # So does clicking its tab, and typing then goes to its file.
    bar = right.tabBar()
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(0).center())
    assert window.tabs is right
    assert b.hasFocus()


def test_commands_act_on_the_file_of_the_side_in_use(window, tmp_path):
    a, b = open_files(window, tmp_path, "a.txt", "b.txt")
    run(window, "view.moveTabToOtherSide")
    a.appendPlainText("more")
    b.appendPlainText("more")
    assert side_titles(window) == [["a.txt •"], ["b.txt •"]]
    run(window, "view.focusOtherSide")

    run(window, "file.save")
    window.find_bar.find_field.setText("more")
    run(window, "edit.findNext")

    assert side_titles(window) == [["a.txt"], ["b.txt •"]]
    assert (tmp_path / "b.txt").read_text() == "b.txt\n"
    assert a.textCursor().selectedText() == "more"
    assert not b.textCursor().hasSelection()


def test_the_tab_keys_stay_on_the_side_in_use(window, tmp_path):
    a, b, c = open_files(window, tmp_path, "a.txt", "b.txt", "c.txt")
    run(window, "view.moveTabToOtherSide")
    run(window, "view.focusOtherSide")
    assert window.current_editor() is b

    run(window, "view.nextTab")
    assert window.current_editor() is a

    run(window, "view.previousTab")
    assert window.current_editor() is b
    assert side_titles(window) == [["a.txt", "b.txt"], ["c.txt"]]


def test_closing_a_tab_carries_on_in_the_next_one_on_its_side(
    window, tmp_path, wait_until
):
    a, b, c = open_files(window, tmp_path, "a.txt", "b.txt", "c.txt")
    show(window, wait_until)
    press(window, "cmd+\\")
    run(window, "view.focusOtherSide")
    press(window, "cmd+\\")
    assert side_titles(window) == [["a.txt"], ["c.txt", "b.txt"]]

    press(window, "cmd+w")

    assert side_titles(window) == [["a.txt"], ["c.txt"]]
    assert window.tabs is window.sides()[1]
    assert c.hasFocus()


def test_closing_a_sides_last_tab_gives_the_other_the_whole_window(
    window, tmp_path, wait_until
):
    a, b = open_files(window, tmp_path, "a.txt", "b.txt")
    show(window, wait_until)
    press(window, "cmd+\\")

    press(window, "cmd+w")

    left, right = window.sides()
    assert side_titles(window) == [["a.txt"], []]
    assert right.isHidden()
    wait_until(lambda: left.width() == window.centralWidget().width())
    assert window.tabs is left
    assert a.hasFocus()


def test_the_side_left_with_tabs_is_the_one_a_tab_moves_right_from(window, tmp_path):
    a, b = open_files(window, tmp_path, "a.txt", "b.txt")
    run(window, "view.moveTabToOtherSide")
    run(window, "view.focusOtherSide")

    # Closing the tab at the left leaves the one that was at the right.
    window.close_tab()
    assert side_titles(window) == [["b.txt"], []]
    assert window.current_editor() is b

    open_files(window, tmp_path, "c.txt")
    run(window, "view.moveTabToOtherSide")
    assert side_titles(window) == [["b.txt"], ["c.txt"]]


def test_a_tabs_close_button_closes_it_on_whichever_side_it_is(window, tmp_path):
    a, b, c = open_files(window, tmp_path, "a.txt", "b.txt", "c.txt")
    run(window, "view.moveTabToOtherSide")
    left = window.sides()[0]

    left.tabCloseRequested.emit(0)

    assert side_titles(window) == [["b.txt"], ["c.txt"]]
    # The side being worked in is still the one in use.
    assert window.current_editor() is c


def test_closing_the_window_saves_changes_on_the_side_not_in_use(
    window, tmp_path, monkeypatch
):
    answer_unsaved_changes(monkeypatch, BUTTON.Save)
    a, b = open_files(window, tmp_path, "a.txt", "b.txt")
    run(window, "view.moveTabToOtherSide")
    a.appendPlainText("more")

    assert window.close()

    assert (tmp_path / "a.txt").read_text() == "a.txt\n\nmore"
    assert (tmp_path / "b.txt").read_text() == "b.txt\n"


def test_a_file_dropped_on_a_side_opens_on_that_side(
    window, tmp_path, dropped, wait_until
):
    a, b = open_files(window, tmp_path, "a.txt", "b.txt")
    show(window, wait_until)
    press(window, "cmd+\\")

    drop(window, [dropped], onto=a)

    assert side_titles(window) == [["a.txt", "dropped.txt"], ["b.txt"]]
    assert window.current_editor().path == dropped
    assert window.current_editor().hasFocus()

    # Dropped anywhere else, a file opens on the side in use.
    (tmp_path / "c.txt").write_text("")
    drop(window, [tmp_path / "c.txt"], onto=window.terminal_view)
    assert side_titles(window) == [["a.txt", "dropped.txt", "c.txt"], ["b.txt"]]
