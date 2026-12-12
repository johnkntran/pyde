"""The main application window."""

import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, QStandardPaths, Qt
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from pyde import __version__, file_operations, shell_command
from pyde.commands import CommandRegistry
from pyde.devcontainer.config import (
    ConfigError,
    DevContainerConfig,
    find_config,
    load_config,
)
from pyde.devcontainer.controller import DevContainer
from pyde.editor import PARAGRAPH_SEPARATOR, CodeEditor, dropped_paths
from pyde.file_list import list_files
from pyde.file_tabs import FileTabs
from pyde.file_tree import FileTree
from pyde.find_bar import FindBar
from pyde.fuzzy import rank
from pyde.keybindings import Keybindings
from pyde.notice_bar import NoticeBar
from pyde.palette import MAX_MATCHES, Palette
from pyde.place import split_place
from pyde.preview import FileView
from pyde.search_panel import SearchPanel
from pyde.settings import Settings
from pyde.terminal import TerminalView

# How big the window opens, on a screen with room for it.
DEFAULT_SIZE = QSize(1200, 800)
STATUS_MESSAGE_MS = 10_000
# Appended to the tab title of a file with unsaved changes.
MODIFIED_MARK = " •"


def default_config_dir() -> Path:
    """Where the user's settings live.

    That is ~/Library/Application Support/Pyde on macOS, and %APPDATA%\\Pyde
    on Windows.
    """
    location = QStandardPaths.StandardLocation.AppDataLocation
    return Path(QStandardPaths.writableLocation(location))


def _reason(error: OSError | UnicodeDecodeError) -> str:
    """Why a file could not be read, in a few words."""
    return error.strerror if isinstance(error, OSError) else "not UTF-8 text"


class MainWindow(QMainWindow):
    def __init__(self, config_dir: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Pyde")
        self.resize(DEFAULT_SIZE)
        # Whether the window has been shown, and so fitted to its screen.
        self._fitted = False
        # The folder shown in the file tree; None until one is opened.
        self.folder: Path | None = None
        # Where the user's settings, and Pyde's own working files, are kept.
        self._config_dir = config_dir or default_config_dir()
        # The open folder's dev container configuration, if it has a usable
        # one, and the dev container itself once the user has asked for it.
        self._container_config: DevContainerConfig | None = None
        self.dev_container: DevContainer | None = None
        self._in_container = False

        # The middle of the window: one tab per open file, or a placeholder
        # when there are none, with the find bar underneath. The tabs are in
        # two sets, side by side, so that two files can be seen at once. A
        # side shows only while it has tabs, and one that has them is kept at
        # the left, so the window looks split only once a tab is moved across.
        # Where the cursor is in the current file, at the right of the
        # status bar.
        self.place_label = QLabel()
        self._splitter = QSplitter(childrenCollapsible=False)
        for _ in range(2):
            self._splitter.addWidget(self._new_side())
        self.tabs = self._splitter.widget(0)
        QApplication.instance().focusChanged.connect(self._focus_moved)
        self._placeholder = QLabel(f"Pyde {__version__}")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setEnabled(False)
        self._stack = QStackedWidget()
        self._stack.addWidget(self._placeholder)
        self._stack.addWidget(self._splitter)
        self.find_bar = FindBar(self.current_editor)
        self.notice_bar = NoticeBar()
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.notice_bar)
        layout.addWidget(self._stack)
        layout.addWidget(self.find_bar)
        self.setCentralWidget(central)
        # Files and folders dragged onto the window are opened.
        self.setAcceptDrops(True)

        self.file_tree = FileTree()
        # A click shows a file and leaves the tree to be browsed on through. A
        # double-click opens it to work in.
        self.file_tree.file_clicked.connect(
            lambda path: self.open_file(path, focus=False)
        )
        self.file_tree.file_activated.connect(self.open_file)
        self.file_tree.menu_requested.connect(self._show_tree_menu)
        self.file_tree_dock = self._add_dock(
            "Files", "files", self.file_tree, Qt.DockWidgetArea.LeftDockWidgetArea
        )
        # There is nothing to show until a folder is opened.
        self.file_tree_dock.hide()

        # Along the bottom, a panel with a tab each for the terminal and for
        # searching the folder's files.
        self.terminal_view = TerminalView()
        self.search_panel = SearchPanel()
        self.search_panel.match_activated.connect(self._open_match)
        self.search_panel.dismissed.connect(self._focus_file)
        self.panel = QTabWidget(documentMode=True)
        self.panel.addTab(self.terminal_view, "Terminal")
        self.panel.addTab(self.search_panel, "Search")
        self.panel_dock = self._add_dock(
            "Panel", "panel", self.panel, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        # The tabs say what the panel is showing, so they stand in for its
        # title bar, with the button that hides it at their far end.
        self.panel_dock.setTitleBarWidget(QWidget())
        hide_panel = QToolButton(autoRaise=True, toolTip="Hide Panel")
        hide_panel.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarCloseButton)
        )
        hide_panel.clicked.connect(self._hide_panel)
        self.panel.setCornerWidget(hide_panel)
        # The panel stays out of the way until it is asked for. The terminal
        # starts when it is first shown, so until then there is no shell.
        self.panel_dock.hide()

        # The file tree runs the full height of the window, with the panel
        # beside it rather than underneath.
        self.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.resizeDocks([self.file_tree_dock], [240], Qt.Orientation.Horizontal)
        # Without this the web view's size hint claims most of the window.
        self.resizeDocks([self.panel_dock], [260], Qt.Orientation.Vertical)

        # Floats over the top of the window while it is open.
        self.palette = Palette(self)

        self.commands = CommandRegistry(self)
        self._add_commands()

        self.keybindings = Keybindings(
            self.commands, self._config_dir / "keybindings.json", parent=self
        )
        self.keybindings.message.connect(self._report)
        self.settings = Settings(self._config_dir / "settings.json", parent=self)
        self.settings.message.connect(self._report)
        self.statusBar().addPermanentWidget(self.place_label)
        # Shown at the right of the status bar while working in a container.
        self.container_label = QLabel()
        self.container_label.hide()
        self.statusBar().addPermanentWidget(self.container_label)
        self.keybindings.load()
        self.settings.load()

    @property
    def tabs(self) -> FileTabs:
        """The side in use: the one whose file was last shown or typed in."""
        return self._tabs

    @tabs.setter
    def tabs(self, side: FileTabs) -> None:
        self._tabs = side
        self._show_place()

    def showEvent(self, event: QShowEvent) -> None:
        # This comes just before the window appears, which is the first
        # moment its title bar and borders can be measured.
        if not self._fitted:
            self._fitted = True
            self._fit_to_screen()
        super().showEvent(event)

    def _fit_to_screen(self) -> None:
        """Center the window on its screen, shrunk if need be so that all of
        it shows, title bar included.

        The screen's taskbar, Dock, and menu bar are left clear.
        """
        available = self.screen().availableGeometry()
        # A window's size and place are those of its contents. Its frame goes
        # around the outside, so this is where the contents have room to be.
        room = available.marginsRemoved(self.windowHandle().frameMargins())
        self.setGeometry(
            QStyle.alignedRect(
                Qt.LayoutDirection.LeftToRight,
                Qt.AlignmentFlag.AlignCenter,
                self.size().boundedTo(room.size()),
                room,
            )
        )

    def _add_dock(
        self, title: str, name: str, widget: QWidget, area: Qt.DockWidgetArea
    ) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(name)
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _add_commands(self) -> None:
        find = self.find_bar
        self._add_menu(
            "File",
            ("file.new", "New File", self.new_file, "cmd+n"),
            ("file.open", "Open File…", self.pick_file, "cmd+o"),
            ("file.openFolder", "Open Folder…", self.pick_folder, "cmd+shift+o"),
            ("file.goToFile", "Go to File…", self.go_to_file, "cmd+p"),
            (
                "devcontainer.reopenInContainer",
                "Reopen in Container",
                self.reopen_in_container,
            ),
            (
                "devcontainer.reopenLocally",
                "Reopen Folder Locally",
                self.reopen_locally,
            ),
            ("devcontainer.rebuild", "Rebuild Container", self.rebuild_container),
            ("file.save", "Save", self.save, "cmd+s"),
            ("file.saveAs", "Save As…", self.save_as, "cmd+shift+s"),
            ("file.closeTab", "Close Tab", self.close_tab, "cmd+w"),
        )
        edit = self._add_menu(
            "Edit",
            ("edit.find", "Find", self._in_raw(find.show_find), "cmd+f"),
            ("edit.replace", "Replace", self._in_raw(find.show_replace), "cmd+alt+f"),
            ("edit.findNext", "Find Next", self._in_raw(find.find_next), "cmd+g"),
            (
                "edit.findPrevious",
                "Find Previous",
                self._in_raw(find.find_previous),
                "cmd+shift+g",
            ),
            ("edit.findInFiles", "Find in Files", self.find_in_files, "cmd+shift+f"),
        )
        # Programs in a terminal have their own use for this key: a shell
        # cancels a search with it. So it is the command's only while
        # keyboard focus is in a file or in the file tree.
        go_to_line = self.commands.register(
            "edit.goToLine",
            "Go to Line…",
            self.go_to_line,
            # Where a key written with cmd is one with Control, ctrl+g is
            # Find Next's.
            "ctrl+g" if sys.platform == "darwin" else "alt+g",
            scope=self._splitter,
        )
        self.file_tree.addAction(go_to_line)
        edit.addAction(go_to_line)
        typing = self._while_typing
        # It changes the file being typed in, so like the Selection commands
        # below, its key is left to whatever else has keyboard focus.
        edit.addAction(
            self.commands.register(
                "edit.toggleLineComment",
                "Toggle Line Comment",
                typing(self._toggle_line_comment),
                "cmd+/",
                scope=self._splitter,
            )
        )
        self._add_menu(
            "Selection",
            (
                "selection.addCursorAbove",
                "Add Cursor Above",
                typing(CodeEditor.add_cursor_above),
                "cmd+alt+up",
            ),
            (
                "selection.addCursorBelow",
                "Add Cursor Below",
                typing(CodeEditor.add_cursor_below),
                "cmd+alt+down",
            ),
            (
                "selection.addCursorsToLineEnds",
                "Add Cursors to Line Ends",
                typing(CodeEditor.add_cursors_to_line_ends),
                "alt+shift+i",
            ),
            (
                "selection.selectNextOccurrence",
                "Select Next Occurrence",
                typing(CodeEditor.select_next_occurrence),
                "cmd+d",
            ),
            (
                "selection.moveLineUp",
                "Move Line Up",
                typing(CodeEditor.move_lines_up),
                "alt+up",
            ),
            (
                "selection.moveLineDown",
                "Move Line Down",
                typing(CodeEditor.move_lines_down),
                "alt+down",
            ),
            # Anywhere but in a file, these keys are left to whatever has
            # keyboard focus. On Windows, the key for the next occurrence is
            # the one that ends a shell's input in the terminal.
            scope=self._splitter,
        )
        folding = self._folding
        self._add_menu(
            "View",
            (
                "view.commandPalette",
                "Command Palette…",
                self.show_commands,
                "cmd+shift+p",
            ),
            ("view.toggleFileTree", "Toggle File Tree", self.toggle_file_tree, "cmd+b"),
            (
                "view.collapseFolders",
                "Collapse All Folders",
                self.file_tree.collapseAll,
                "cmd+u",
            ),
            ("view.toggleTerminal", "Toggle Terminal", self.toggle_terminal, "ctrl+`"),
            ("view.nextTab", "Next Tab", self.next_tab, "ctrl+tab"),
            ("view.previousTab", "Previous Tab", self.previous_tab, "ctrl+shift+tab"),
            (
                "view.moveTabToOtherSide",
                "Move Tab to Other Side",
                self.move_tab_to_other_side,
                "cmd+\\",
            ),
            (
                "view.focusOtherSide",
                "Focus Other Side",
                self.focus_other_side,
                "cmd+k cmd+\\",
            ),
            (
                "view.togglePreview",
                "Toggle Preview",
                self.toggle_preview,
                "cmd+shift+v",
            ),
            ("view.toggleWordWrap", "Toggle Word Wrap", self.toggle_word_wrap),
            ("view.fold", "Fold", folding(CodeEditor.fold), "cmd+alt+["),
            ("view.unfold", "Unfold", folding(CodeEditor.unfold), "cmd+alt+]"),
            ("view.foldAll", "Fold All", folding(CodeEditor.fold_all), "cmd+k cmd+0"),
            (
                "view.unfoldAll",
                "Unfold All",
                folding(CodeEditor.unfold_all),
                "cmd+k cmd+j",
            ),
        )
        # The file tree's own commands, which are in the menu that a
        # right-click on it brings up. Their keys, for anyone who gives them
        # some, work while keyboard focus is in the tree.
        in_tree = self._in_tree
        for command in (
            ("fileTree.newFile", "New File…", in_tree(self.create_in_tree)),
            (
                "fileTree.newFolder",
                "New Folder…",
                in_tree(lambda: self.create_in_tree(folder=True)),
            ),
            (
                "fileTree.reveal",
                f"Reveal in {file_operations.FILE_MANAGER}",
                in_tree(self.reveal_in_tree),
            ),
            ("fileTree.copyPath", "Copy Path", in_tree(self.copy_path_in_tree)),
            (
                "fileTree.copyRelativePath",
                "Copy Relative Path",
                in_tree(lambda: self.copy_path_in_tree(relative=True)),
            ),
            ("fileTree.rename", "Rename…", in_tree(self.rename_in_tree)),
            (
                "fileTree.moveToTrash",
                f"Move to {file_operations.TRASH}",
                in_tree(self.trash_in_tree),
            ),
        ):
            self.commands.register(*command, scope=self.file_tree)
        preferences = self._add_menu(
            "Preferences",
            ("preferences.openSettings", "Open Settings", self.open_settings, "cmd+,"),
            (
                "preferences.openKeybindings",
                "Open Keyboard Shortcuts",
                self.open_keybindings,
                "cmd+k cmd+s",
            ),
            (
                "preferences.openDefaultKeybindings",
                "Open Default Keyboard Shortcuts",
                self.open_default_keybindings,
            ),
        )
        # Only the macOS app has a launcher for the command to run.
        if shell_command.launcher():
            preferences.addAction(
                self.commands.register(
                    "preferences.installShellCommand",
                    "Install 'pyde' Command in PATH",
                    lambda: shell_command.install(self, self._report),
                )
            )
        # macOS moves actions with these roles into the application menu, and
        # hides the menu they came from once it is empty. The settings one
        # takes the place macOS reserves for an app's settings.
        settings = self.commands["preferences.openSettings"].action
        for action in preferences.actions():
            is_settings = action is settings
            action.setMenuRole(
                QAction.MenuRole.PreferencesRole
                if is_settings
                else QAction.MenuRole.ApplicationSpecificRole
            )

    def _add_menu(
        self, title: str, *commands: tuple, scope: QWidget | None = None
    ) -> QMenu:
        """Add a menu of commands, each given as (id, title, callback, key).

        Their keys work anywhere in the window, or with a `scope`, only while
        keyboard focus is inside that widget.
        """
        menu = self.menuBar().addMenu(title)
        for command in commands:
            menu.addAction(self.commands.register(*command, scope=scope))
        return menu

    # Opening

    def current_view(self) -> FileView | None:
        """The current tab: a file's editor together with its preview."""
        return self.tabs.currentWidget()

    def current_editor(self) -> CodeEditor | None:
        view = self.current_view()
        return view.editor if view else None

    def editors(self) -> list[CodeEditor]:
        """The editor of every open file, on either side."""
        return [view.editor for side in self.sides() for view in side.views()]

    def open_path(self, path: Path) -> None:
        """Open a folder in the file tree, or a file in a tab. A file may
        have a line to go to after it, as in `notes.txt:42`, and a column
        after that."""
        if path.is_dir():
            self.open_folder(path)
            return
        line = column = None
        if not path.exists():
            name, line, column = split_place(str(path))
            path = Path(name)
        editor = self.open_file(path)
        if editor is not None and line is not None:
            self._go_to_place(editor, line, column or 1)

    def open_on_request(self, path: Path) -> None:
        """Open what the `pyde` command was given, and come to the front.

        The folder that is already open is left as it is: opening it again
        would restart its terminal and leave its dev container.
        """
        if path.resolve() != self.folder:
            self.open_path(path)
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def open_folder(self, folder: Path) -> None:
        self._leave_container()
        self.folder = folder.resolve()
        self.file_tree.set_folder(self.folder)
        self.terminal_view.set_folder(self.folder)
        self.search_panel.set_folder(self.folder)
        self.file_tree_dock.show()
        self._update_title()
        self._offer_container()

    def open_file(
        self, path: Path, focus: bool = True, side: FileTabs | None = None
    ) -> CodeEditor | None:
        """Show a file in a tab, reusing its tab if it is already open.

        A new tab goes on the side in use, unless `side` names the other one.
        Keyboard focus moves to the file, unless `focus` is false.
        """
        path = path.resolve()
        for editor in self.editors():
            if editor.path == path:
                self._show(editor.parentWidget(), focus)
                return editor

        editor = CodeEditor()
        try:
            editor.load(path)
        except (OSError, UnicodeDecodeError) as error:
            self._report(f"Cannot open {path.name}: {_reason(error)}")
            editor.deleteLater()
            return None
        self._add_tab(editor, focus, side)
        return editor

    def new_file(self) -> None:
        self._add_tab(CodeEditor())

    def pick_file(self) -> None:
        start = str(self.folder or Path.home())
        chosen, _ = QFileDialog.getOpenFileName(self, "Open File", start)
        if chosen:
            self.open_file(Path(chosen))

    def pick_folder(self) -> None:
        start = str(self.folder or Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Open Folder", start)
        if chosen:
            self.open_folder(Path(chosen))

    def go_to_file(self) -> None:
        """Pick one of the open folder's files by typing part of its name,
        with a line to go to after it if wanted, as in `edit:42`."""
        if self.folder is None:
            self._report("Open a folder to use Go to File")
        else:
            self._go_to("")

    def go_to_line(self) -> None:
        """Go to a line of the current file, by typing its number."""
        if self.current_editor() is None:
            self._report("Open a file to go to a line in it")
        else:
            self._go_to(":")

    def _go_to(self, text: str) -> None:
        """Open the palette for going to a file, a line of it, or both, with
        some text typed already.

        What is typed is the name of a file, then a colon and a line, then a
        colon and a column, each of which may be left out. With no file
        named, the line is one of the current file.
        """
        folder = self.folder
        files = list_files(folder) if folder is not None else []

        def names_a_file(typed: str) -> bool:
            return not typed or bool(split_place(typed)[0])

        def matches(typed: str) -> list[str]:
            name, line, column = split_place(typed)
            editor = self.current_editor()
            if names_a_file(typed):
                return rank(name, files, MAX_MATCHES)
            if editor is None:
                return []
            if line is None:
                lines = editor.blockCount()
                return [f"Type a line of {editor.title} to go to, from 1 to {lines}"]
            place = f"line {line}, column {column}" if column else f"line {line}"
            return [f"Go to {place} of {editor.title}"]

        def choose(item: str) -> None:
            typed = self.palette.field.text()
            _name, line, column = split_place(typed)
            if names_a_file(typed):
                editor = self.open_file(folder / item)
            else:
                editor = self.current_editor()
            if editor is not None and line is not None:
                self._go_to_place(editor, line, column or 1)

        self.palette.open(
            matches,
            choose,
            placeholder="Go to file (add :42 for a line of it)",
            text=text,
        )

    def _go_to_place(self, editor: CodeEditor, line: int, column: int) -> None:
        """Put the cursor at a line and column of an open file, and keyboard
        focus with it."""
        self._show(editor.parentWidget())
        if self.current_view().previewing:
            self.set_previewing(False)
        editor.go_to(line, column)
        editor.setFocus()

    def show_commands(self) -> None:
        """Pick a command by typing part of its name, and run it."""
        actions = {
            command.action.text(): command.action
            for command in self.commands
            if command.id != "view.commandPalette"
        }
        self.palette.open(
            sorted(actions),
            lambda title: actions[title].trigger(),
            placeholder="Run a command",
        )

    def find_in_files(self) -> None:
        """Show the search of the folder's files, ready to type what to find.

        As with Find, it starts from the text selected in the current file.
        """
        if self.folder is None:
            self._report("Open a folder to use Find in Files")
            return
        editor = self.current_editor()
        selected = editor.textCursor().selectedText() if editor else ""
        self._show_panel(self.search_panel)
        self.search_panel.start_typing(
            "" if PARAGRAPH_SEPARATOR in selected else selected
        )

    def _open_match(self, path: Path, line: int, column: int, length: int) -> None:
        """Show a search result: its file, with the text that was found selected."""
        editor = self.open_file(path)
        if editor is None:
            return
        if self.current_view().previewing:
            self.set_previewing(False)
        editor.select(line, column, length)
        editor.setFocus()

    def open_settings(self) -> None:
        self.open_file(self.settings.ensure_user_file())

    def toggle_word_wrap(self) -> None:
        """Turn word wrap on or off, by changing it in the settings file."""
        path = self.settings.path.resolve()
        tab = next((editor for editor in self.editors() if editor.path == path), None)
        if tab is not None and tab.document().isModified():
            # Changing the file would leave the tab at odds with it, and
            # saving the tab would then undo the change.
            self._report(f"Save {path.name} before toggling word wrap")
            return
        self.settings.toggle_word_wrap()
        if tab is not None:
            self._reload(tab)

    def open_keybindings(self) -> None:
        self.open_file(self.keybindings.ensure_user_file())

    def open_default_keybindings(self) -> None:
        editor = self.open_file(self.keybindings.write_defaults_file())
        if editor is not None:
            # The file was just rewritten, and its tab may already have been
            # open with the old text.
            editor.load(editor.path)
            editor.setReadOnly(True)

    # Saving and closing

    def save(self) -> bool:
        """Save the current file, asking where to if it is new."""
        editor = self.current_editor()
        if editor is None:
            return False
        if editor.path is None:
            return self.save_as()
        return self._may_overwrite(editor) and self._write(editor, editor.path)

    def save_as(self) -> bool:
        editor = self.current_editor()
        if editor is None:
            return False
        start = str(editor.path or self.folder or Path.home())
        chosen, _ = QFileDialog.getSaveFileName(self, "Save As", start)
        return bool(chosen) and self._write(editor, Path(chosen))

    def close_tab(self, view: FileView | None = None) -> bool:
        """Close a file's tab, by default the current one. Returns whether it
        closed.

        With no tabs open this does nothing. It never closes the window:
        quitting is cmd+q's job.
        """
        if view is None:
            view = self.current_view()
        if view is None:
            return False
        if not self._may_close(view.editor):
            return False
        typing = view.isAncestorOf(self.focusWidget())
        side = self._side_of(view)
        side.removeTab(side.indexOf(view))
        view.deleteLater()
        if typing:
            # Carry on in the file that shows in its place, or in the one
            # across the window if this was the last tab on its side. Qt has
            # moved keyboard focus already, but to whatever was next in line.
            if side.count():
                self.tabs = side
            self._focus_file()
        return True

    def closeEvent(self, event: QCloseEvent) -> None:
        if all(self._may_close(editor) for editor in self.editors()):
            self._leave_container(quitting=True)
            self.terminal_view.shutdown()
            self.search_panel.shutdown()
            event.accept()
        else:
            event.ignore()

    def _may_close(self, editor: CodeEditor) -> bool:
        """Offer to save an editor's unsaved changes. False means canceled."""
        if not editor.document().isModified():
            return True
        # Saving saves the current file, so that is what this one becomes.
        self._show(editor.parentWidget())
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.warning(
            self,
            "Unsaved Changes",
            f"Do you want to save the changes you made to {editor.title}?",
            buttons.Save | buttons.Discard | buttons.Cancel,
            buttons.Save,
        )
        if answer == buttons.Save:
            return self.save()
        return answer == buttons.Discard

    def _may_overwrite(self, editor: CodeEditor) -> bool:
        """Ask before saving over changes that something else has made to an
        editor's file. False means that it is not to be saved."""
        try:
            if not editor.changed_on_disk():
                return True
        except OSError:
            # Saving will say what is wrong with the file.
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Changed on Disk")
        box.setText(f"{editor.title} has changed on disk.")
        box.setInformativeText(
            "Overwrite replaces it with what you have here. Revert shows what "
            "is on disk instead, and Undo brings your changes back."
        )
        role = QMessageBox.ButtonRole
        overwrite = box.addButton("Overwrite", role.AcceptRole)
        revert = box.addButton("Revert", role.DestructiveRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
        box.exec()
        if box.clickedButton() is revert:
            self._reload(editor)
        return box.clickedButton() is overwrite

    def _write(self, editor: CodeEditor, path: Path) -> bool:
        try:
            editor.save(path.resolve())
        except OSError as error:
            self._report(f"Cannot save {path.name}: {error.strerror}")
            return False
        self._label_tab(editor)
        return True

    # Changes made to open files by other programs

    def _file_changed(self, editor: CodeEditor) -> None:
        """Show what something else has done to an editor's file.

        Changes not yet saved are left alone: the file is not read over
        them, and `save` asks before writing them over the file. So is a file
        that has been deleted, which saving puts back.
        """
        if not editor.document().isModified() and editor.path.exists():
            self._reload(editor)

    def _reload(self, editor: CodeEditor) -> None:
        """Show an editor's file as it now is on disk, in place of what the
        editor has."""
        try:
            editor.reload()
        except (OSError, UnicodeDecodeError) as error:
            self._report(f"Cannot reload {editor.title}: {_reason(error)}")
            return
        editor.parentWidget().refresh()

    # The file tree's menu

    def _show_tree_menu(self, position: QPoint) -> None:
        """Show the menu of things to do with the file tree's selected entry,
        or with none selected, with the open folder."""
        ids = ["fileTree.newFile", "fileTree.newFolder", None]
        ids += ["fileTree.reveal", "fileTree.copyPath"]
        if self.file_tree.selected_path() is not None:
            ids += ["fileTree.copyRelativePath", None]
            ids += ["fileTree.rename", "fileTree.moveToTrash"]
        menu = QMenu(self.file_tree)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        for command_id in ids:
            if command_id is None:
                menu.addSeparator()
            else:
                menu.addAction(self.commands[command_id].action)
        menu.popup(position)

    def _in_tree(self, action: Callable[[], object]) -> Callable[[], None]:
        """A command of the file tree's, which has nothing to work on until
        a folder is open."""

        def run() -> None:
            if self.folder is None:
                self._report("Open a folder to use the file tree's commands")
            else:
                action()

        return run

    def _ask_for_name(self, title: str, label: str, name: str = "") -> str:
        """Ask the user to name a file or folder. Nothing means canceled."""
        name, accepted = QInputDialog.getText(self, title, label, text=name)
        return name.strip() if accepted else ""

    def create_in_tree(self, folder: bool = False) -> None:
        """Make a file, or a folder, with a name that the user gives. It goes
        in the file tree's selected entry if that is a folder, or beside it if
        it is a file, and with none selected, in the open folder."""
        entry = self.file_tree.selected_path() or self.folder
        parent = entry if entry.is_dir() else entry.parent
        kind = "Folder" if folder else "File"
        name = self._ask_for_name(
            f"New {kind}", f"Name for a new {kind.lower()} in {parent.name}:"
        )
        if not name:
            return
        create = (
            file_operations.create_folder if folder else file_operations.create_file
        )
        try:
            path = create(parent, name)
        except OSError as error:
            self._report(f"Cannot create {name}: {error.strerror}")
            return
        self.file_tree.select(path)
        if not folder:
            self.open_file(path)

    def rename_in_tree(self) -> None:
        """Give the file tree's selected entry a name that the user gives."""
        old = self.file_tree.selected_path()
        if old is None:
            self._report("Choose a file or folder in the file tree to rename")
            return
        name = self._ask_for_name("Rename", f"New name for {old.name}:", old.name)
        if not name or name == old.name:
            return
        try:
            new = file_operations.rename(old, name)
        except (OSError, ValueError) as error:
            reason = error.strerror if isinstance(error, OSError) else "not a name"
            self._report(f"Cannot rename {old.name} to {name}: {reason}")
            return
        self.file_tree.select(new)
        # The tabs for it, or for the files in it, carry on with them where
        # they now are.
        for editor in self._editors_under(old):
            try:
                editor.follow(new / editor.path.relative_to(old))
            except (OSError, UnicodeDecodeError) as error:
                self._report(f"Cannot reload {editor.title}: {_reason(error)}")
            self._label_tab(editor)

    def trash_in_tree(self) -> None:
        """Move the file tree's selected entry to the Trash."""
        path = self.file_tree.selected_path()
        trash = file_operations.TRASH
        if path is None:
            self._report(
                f"Choose a file or folder in the file tree to move to the {trash}"
            )
        elif not file_operations.move_to_trash(path):
            self._report(f"Cannot move {path.name} to the {trash}")
        else:
            # The tabs for it, or for the files in it, go too, but for those
            # with changes that are saved nowhere. They stay, as they do for
            # a file that anything else deletes.
            for editor in self._editors_under(path):
                if not editor.document().isModified():
                    self.close_tab(editor.parentWidget())
            self._report(f"Moved {path.name} to the {trash}")

    def reveal_in_tree(self) -> None:
        """Show the file tree's selected entry in the Finder, or with none
        selected, the open folder."""
        file_operations.reveal(self.file_tree.selected_path() or self.folder)

    def copy_path_in_tree(self, relative: bool = False) -> None:
        """Copy the path of the file tree's selected entry, or with none
        selected, of the open folder. A relative path is the way to it from
        the open folder, which is where the terminal starts."""
        path = self.file_tree.selected_path() or self.folder
        # Written with forward slashes, a relative path works in a dev
        # container's shell as well as in any on Windows.
        text = path.relative_to(self.folder).as_posix() if relative else str(path)
        QGuiApplication.clipboard().setText(text)
        self._report(f"Copied {text}")

    def _editors_under(self, path: Path) -> list[CodeEditor]:
        """The editors whose files are a file, or are in a folder."""
        return [
            editor
            for editor in self.editors()
            if editor.path is not None
            and (editor.path == path or path in editor.path.parents)
        ]

    # Tabs and panels

    def _add_tab(
        self, editor: CodeEditor, focus: bool = True, side: FileTabs | None = None
    ) -> None:
        view = FileView(editor)
        (side or self.tabs).addTab(view, "")
        editor.document().modificationChanged.connect(
            lambda _modified: self._label_tab(editor)
        )
        editor.file_changed.connect(lambda: self._file_changed(editor))
        editor.cursorPositionChanged.connect(self._show_place)
        self._label_tab(editor)
        self._show(view, focus)

    def _label_tab(self, editor: CodeEditor) -> None:
        view = editor.parentWidget()
        side = self._side_of(view)
        index = side.indexOf(view)
        modified = editor.document().isModified()
        side.setTabText(index, editor.title + (MODIFIED_MARK if modified else ""))
        side.setTabToolTip(index, str(editor.path or ""))
        # Saving under a new name can give a file a preview, or take it away.
        side.update_view_picker()

    def _show(self, view: FileView, focus: bool = True) -> None:
        """Bring a file's tab to the front, and make its side the one in use."""
        # Keyboard focus follows from one file to the next even when not
        # asked to, as it does between the tabs of one side. Left behind on
        # the other side, it would have typing go to a file that is not the
        # current one.
        focus = focus or self.tabs.isAncestorOf(self.focusWidget())
        side = self._side_of(view)
        side.setCurrentWidget(view)
        self.tabs = side
        if focus:
            self._focus_file()

    # The two sides

    def sides(self) -> list[FileTabs]:
        """The two sets of tabs, from left to right. One with no tabs is hidden."""
        return [self._splitter.widget(index) for index in range(self._splitter.count())]

    def move_tab_to_other_side(self) -> None:
        """Move the current file across, so that it shows beside the others.

        The first move splits the window in two. Moving the last tab off a
        side leaves the other side the whole window again.
        """
        view = self.current_view()
        here, there = self.tabs, self._other_side()
        if view is None or (here.count() == 1 and not there.count()):
            self._report("Open two files to see them side by side")
            return
        here.removeTab(here.indexOf(view))
        there.addTab(view, "")
        self._label_tab(view.editor)
        self._show(view)

    def focus_other_side(self) -> None:
        """Move keyboard focus to the file showing on the other side."""
        if self._other_side().count():
            self._use_side(self._other_side())

    def _new_side(self) -> FileTabs:
        side = FileTabs()
        side.hide()
        side.currentChanged.connect(self._arrange_sides)
        side.currentChanged.connect(self._show_place)
        side.tabCloseRequested.connect(lambda index: self.close_tab(side.widget(index)))
        side.tabBarClicked.connect(lambda _index: self._use_side(side))
        side.view_picker.activated.connect(
            lambda choice: self._pick_view(side, choice == 1)
        )
        return side

    def _other_side(self) -> FileTabs:
        return next(side for side in self.sides() if side is not self.tabs)

    def _side_of(self, view: FileView) -> FileTabs:
        return next(side for side in self.sides() if side.indexOf(view) >= 0)

    def _side_at(self, position: QPoint) -> FileTabs | None:
        """The side that a point in the window is over, if it is over one."""
        widget = self.childAt(position)
        if widget is None:
            return None
        over = (side for side in self.sides() if side.isAncestorOf(widget))
        return widget if isinstance(widget, FileTabs) else next(over, None)

    def _use_side(self, side: FileTabs) -> None:
        """Make a side the one in use, with keyboard focus in its file."""
        if side is not self.tabs:
            self.tabs = side
            self._focus_file()

    def _focus_moved(self, _old: QWidget | None, new: QWidget | None) -> None:
        """Take the side that keyboard focus has moved into as the one in use."""
        if new is None:
            return
        for side in self.sides():
            if side.isAncestorOf(new):
                self.tabs = side

    def _arrange_sides(self) -> None:
        """Show each side only while it has tabs, and the placeholder when
        neither has."""
        sides = self.sides()
        with_tabs = [side for side in sides if side.count()]
        if with_tabs and self.tabs not in with_tabs:
            self.tabs = with_tabs[0]
        if with_tabs and with_tabs[0] is not sides[0]:
            self._splitter.insertWidget(0, with_tabs[0])
        newly_split = len(with_tabs) == 2 and any(side.isHidden() for side in sides)
        for side in sides:
            side.setVisible(side in with_tabs)
        if newly_split:
            # Whatever width each had when last shown, they start out equal.
            self._splitter.setSizes([1, 1])
        self._stack.setCurrentWidget(self._splitter if with_tabs else self._placeholder)

    # Previews

    def set_previewing(self, previewing: bool) -> None:
        """Show the current file as its preview, or as raw text to edit."""
        view = self.current_view()
        if view is None:
            return
        view.set_previewing(previewing)
        view.currentWidget().setFocus()
        self.tabs.update_view_picker()
        self._show_place()

    def toggle_preview(self) -> None:
        view = self.current_view()
        if view is None or not view.can_preview:
            self._report("Only Markdown, CSV, and TSV files have a preview")
            return
        self.set_previewing(not view.previewing)

    def _pick_view(self, side: FileTabs, previewing: bool) -> None:
        """Do as the picker on one of the sides was just told."""
        self.tabs = side
        self.set_previewing(previewing)

    def _while_typing(
        self, action: Callable[[CodeEditor], object]
    ) -> Callable[[], None]:
        """A command for the file being typed in, which does nothing while
        keyboard focus is anywhere else.

        The commands' scope sees to that for their keys. Chosen from the menu,
        though, a command runs wherever keyboard focus is.
        """

        def run() -> None:
            editor = self.focusWidget()
            if isinstance(editor, CodeEditor):
                action(editor)

        return run

    def _toggle_line_comment(self, editor: CodeEditor) -> None:
        if not editor.toggle_line_comment():
            self._report("Pyde does not know how to write a comment in this file")

    def _folding(self, action: Callable[[CodeEditor], object]) -> Callable[[], None]:
        """A command that folds lines of the file being typed in, or says why
        it cannot."""

        def run(editor: CodeEditor) -> None:
            if editor.folding:
                action(editor)
            else:
                self._report(
                    "This kind of file is not among those that code_folding lists"
                    " in the settings"
                )

        return self._while_typing(run)

    def _in_raw(self, action: Callable[[], object]) -> Callable[[], None]:
        """A command that works on the text, so leaves any preview first."""

        def run() -> None:
            view = self.current_view()
            if view is not None and view.previewing:
                self.set_previewing(False)
            action()

        return run

    def next_tab(self) -> None:
        self._step_tab(1)

    def previous_tab(self) -> None:
        self._step_tab(-1)

    def _step_tab(self, step: int) -> None:
        if self.tabs.count():
            index = (self.tabs.currentIndex() + step) % self.tabs.count()
            self.tabs.setCurrentIndex(index)

    def toggle_file_tree(self) -> None:
        self.file_tree_dock.setVisible(not self.file_tree_dock.isVisible())

    def toggle_terminal(self) -> None:
        """Show the terminal and type into it, or hide it and return to the file.

        If the panel is showing its other tab, the terminal comes to the front.
        """
        showing = self.panel.currentWidget() is self.terminal_view
        if self.panel_dock.isVisible() and showing:
            self._hide_panel()
        else:
            self._show_panel(self.terminal_view)
            self.terminal_view.focus_terminal()

    def _show_panel(self, tab: QWidget) -> None:
        """Show the panel along the bottom, with this one of its tabs in front."""
        self.panel.setCurrentWidget(tab)
        self.panel_dock.show()

    def _hide_panel(self) -> None:
        """Hide the panel along the bottom, and return to the file."""
        self.panel_dock.hide()
        self._focus_file()

    def _show_place(self) -> None:
        """Say in the status bar where the cursor is in the current file,
        while it is the file's text that shows."""
        view = self.current_view()
        showing = view is not None and not view.previewing
        if showing:
            line, column = view.editor.place()
            self.place_label.setText(f"Line {line}, Column {column}")
        self.place_label.setVisible(showing)

    def _focus_file(self) -> None:
        """Put keyboard focus back in the current file, if there is one."""
        view = self.current_view()
        if view is not None:
            view.currentWidget().setFocus()

    def _report(self, text: str) -> None:
        self.statusBar().showMessage(text, STATUS_MESSAGE_MS)

    # Dropping files and folders on the window

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if dropped_paths(event.mimeData()):
            self._accept_drop(event)

    def dropEvent(self, event: QDropEvent) -> None:
        """Open what was dropped: each file in a tab, and a folder as the
        folder the window shows. A file dropped on one of the sides opens
        there."""
        paths = dropped_paths(event.mimeData())
        folders = [path for path in paths if path.is_dir()]
        side = self._side_at(event.position().toPoint())
        if folders:
            self.open_folder(folders[0])
        for path in paths:
            if path not in folders:
                self.open_file(path, side=side)
        if len(folders) > 1:
            self._report(
                f"Opened {folders[0].name} only: one folder can be open at a time"
            )
        self._accept_drop(event)
        # Whatever the files were dragged from is still the app in front.
        self.raise_()
        self.activateWindow()

    @staticmethod
    def _accept_drop(event: QDropEvent) -> None:
        # Opening a file leaves it where it is, which is what a copy tells
        # the app it was dragged from. A move would tell it the file is gone.
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def _update_title(self) -> None:
        title = "Pyde"
        if self.folder is not None:
            place = self.folder.name
            if self._in_container:
                place += f" [Dev Container: {self.dev_container.config.name}]"
            title = f"{place} — Pyde"
        self.setWindowTitle(title)

    # Dev containers

    def reopen_in_container(self, rebuild: bool = False) -> None:
        """Bring the folder's dev container up and move the terminal into it.

        The files are still edited where they are: a dev container mounts the
        folder, so only what runs, which is the terminal, moves.
        """
        # The file may have been edited since the folder was opened.
        self._offer_container()
        if self._container_config is None:
            if self.notice_bar.isHidden():
                self._report("This folder has no dev container configuration")
            return
        # About to bring it up again, so leave the containers running.
        self._leave_container(stop=False)
        self.dev_container = DevContainer(
            self._container_config, self.terminal_view, self._config_dir, parent=self
        )
        self.dev_container.connected.connect(self._container_connected)
        self.dev_container.failed.connect(self._container_failed)
        self.dev_container.warned.connect(self.notice_bar.show_notice)
        self.notice_bar.show_notice("Starting the dev container…")
        # Where the bring-up can be watched.
        self._show_panel(self.terminal_view)
        self.dev_container.start(rebuild)

    def rebuild_container(self) -> None:
        """Build the images again and replace the containers with new ones.

        The lifecycle commands that run once per container then run again.
        """
        self.reopen_in_container(rebuild=True)

    def reopen_locally(self) -> None:
        """Leave the dev container and return the terminal to this Mac."""
        if self.dev_container is None:
            return
        self._leave_container()
        self.terminal_view.use_shell()
        self._offer_container()

    def _offer_container(self) -> None:
        """Tell the user if the open folder has a dev container configuration."""
        self._container_config = None
        self.notice_bar.hide()
        path = find_config(self.folder) if self.folder else None
        if path is None:
            return
        try:
            self._container_config = load_config(path, self.folder)
        except ConfigError as error:
            self.notice_bar.show_notice(
                f"This folder's dev container configuration can't be used: {error}."
            )
            return
        self.notice_bar.show_notice(
            "This folder has a dev container configuration.",
            "Reopen in Container",
            self.reopen_in_container,
        )

    def _leave_container(self, stop: bool = True, quitting: bool = False) -> None:
        if self.dev_container is not None:
            self.dev_container.leave(stop, quitting)
            self.dev_container.deleteLater()
            self.dev_container = None
        self._in_container = False
        self.container_label.hide()
        self._update_title()

    def _container_connected(self) -> None:
        self._in_container = True
        self.notice_bar.hide()
        self.container_label.setText(f"Dev Container: {self.dev_container.config.name}")
        self.container_label.show()
        self._update_title()
        self.terminal_view.focus_terminal()

    def _container_failed(self, reason: str) -> None:
        self.notice_bar.show_notice(
            f"The dev container did not start. {reason}",
            "Retry",
            self.reopen_in_container,
        )
