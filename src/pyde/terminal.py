"""The terminal panel: xterm.js in a web view, attached to a shell."""

import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import (
    QChildEvent,
    QEvent,
    QKeyCombination,
    QLocale,
    QObject,
    Qt,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QGuiApplication, QKeySequence, QPalette, QShowEvent
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QWidget

from pyde import __version__
from pyde.pty_session import PtySession

RESOURCES = Path(__file__).parent / "resources"

# A shell writes its output in many small pieces, often a line at a time.
# Passing each one to the page separately is slow, so they are gathered for
# this long and sent together. It is too short a wait to notice when typing.
OUTPUT_BATCH_MS = 5
# How much output may be on its way to the page, in characters. Past the high
# mark the shell is paused; it resumes once the page is back under the low one.
HIGH_WATER_MARK = 1_000_000
LOW_WATER_MARK = 200_000

# Erases the screen and scrollback, for a fresh start in a new folder.
RESET = "\x1bc"
BOLD, PLAIN = "\x1b[1m", "\x1b[0m"
EXITED_NOTICE = "\r\n[The shell has exited. Press Return to start a new one.]\r\n"


def default_shell() -> str:
    """The user's own shell."""
    if sys.platform == "win32":
        # PowerShell where there is one, and otherwise the Command Prompt.
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        return powershell or os.environ.get("COMSPEC", "cmd.exe")
    import pwd

    return os.environ.get("SHELL") or pwd.getpwuid(os.getuid()).pw_shell


def default_shell_command() -> list[str]:
    """The command that starts the user's own shell the way a terminal does."""
    shell = default_shell()
    if sys.platform != "win32":
        # As a login shell, so that it reads the user's profile and finds the
        # same tools their terminal does.
        return [shell, "-l"]
    if "powershell" in Path(shell).name.lower() or "pwsh" in Path(shell).name.lower():
        return [shell, "-NoLogo"]
    return [shell]


def shell_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """The environment a program in the terminal starts with.

    It is Pyde's own environment, or `base` if given, plus what describes the
    terminal itself.
    """
    env = dict(os.environ if base is None else base)
    env.update(
        TERM="xterm-256color",
        COLORTERM="truecolor",
        TERM_PROGRAM="Pyde",
        TERM_PROGRAM_VERSION=__version__,
    )
    # An app launched from the Finder has no locale in its environment, and
    # without a UTF-8 one a shell garbles anything that is not ASCII. Windows
    # does not use these variables.
    has_locale = any(env.get(name) for name in ("LC_ALL", "LC_CTYPE", "LANG"))
    if sys.platform != "win32" and not has_locale:
        language = QLocale.system().name()
        # Qt answers "C" when it cannot tell, and macOS has no C.UTF-8 locale
        # on older versions.
        if "_" not in language:
            language = "en_US"
        env["LANG"] = f"{language}.UTF-8"
    return env


class _Bridge(QObject):
    """The one object the terminal page can see, over the Qt web channel.

    Its signals go to the page; its slots are what the page may call.
    """

    output = Signal(str)
    theme = Signal(bool)
    focus = Signal()

    def __init__(self, terminal: "TerminalView") -> None:
        super().__init__(terminal)
        self._terminal = terminal

    @Slot(int, int)
    def start(self, rows: int, columns: int) -> None:
        self._terminal.page_ready(rows, columns)

    @Slot(str)
    def write(self, text: str) -> None:
        self._terminal.typed(text)

    @Slot(int, int)
    def resize(self, rows: int, columns: int) -> None:
        self._terminal.resized(rows, columns)

    @Slot(int)
    def ack(self, count: int) -> None:
        self._terminal.acknowledged(count)


class TerminalView(QWebEngineView):
    """A terminal that runs a shell, and now and then a one-off task instead.

    The shell is the user's own login shell unless `use_shell` says otherwise,
    as it does to put the terminal inside a dev container.

    Nothing is loaded or run until the terminal is first shown, so one that is
    never looked at costs nothing. What it is asked to do before then waits.
    """

    # The page has loaded, and a shell is running in it unless the terminal
    # has been shut down.
    started = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # Where shells and tasks start.
        self.folder = Path.home()
        # The shell's command and environment; None means the user's own.
        self._shell: list[str] | None = None
        self._shell_env: dict[str, str] | None = None
        # The one-off task running in place of the shell, if any: its command,
        # its environment, and what to call with its exit status.
        self._task: tuple[list[str], dict[str, str], Callable[[int], None]] | None
        self._task = None
        # Whether the terminal has ever been shown, which is what loads its page.
        self._shown = False
        # The page's size in rows and columns; None until it is ready.
        self._size: tuple[int, int] | None = None
        # Whether anything running in the terminal has written to it yet.
        self.has_output = False
        # Set by `shutdown`, after which nothing more is started.
        self._shut_down = False
        # Characters sent to the page that it has not yet drawn.
        self._unacknowledged = 0
        # Output waiting to be sent to the page in one go.
        self._outbox: list[str] = []
        self._outbox_timer = QTimer(self, singleShot=True, interval=OUTPUT_BATCH_MS)
        self._outbox_timer.timeout.connect(self._send_outbox)

        self._session = PtySession(self)
        self._session.output.connect(self._wrote)
        self._session.exited.connect(self._exited)

        # A web view loads a file dropped on it in place of its page, which
        # would be the end of the terminal. This and `eventFilter` leave what
        # is dragged over the terminal to the window instead.
        self.setAcceptDrops(False)

        self._bridge = _Bridge(self)
        channel = QWebChannel(self)
        channel.registerObject("pty", self._bridge)
        self.page().setWebChannel(channel)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._send_theme)

    def showEvent(self, event: QShowEvent) -> None:
        """Load the page, the first time the terminal is shown."""
        if not self._shown:
            self._shown = True
            # A web view is white until its page has loaded, which would
            # flash in a dark window. This is the color behind a file's text.
            base = self.palette().color(QPalette.ColorRole.Base)
            self.page().setBackgroundColor(base)
            self.load(QUrl.fromLocalFile(RESOURCES / "terminal.html"))
        super().showEvent(event)

    @property
    def running(self) -> bool:
        """Whether a shell or task is currently running in the terminal."""
        return self._session.running

    def set_folder(self, folder: Path) -> None:
        """Work in `folder`, starting the user's own shell there."""
        self.folder = folder
        self.use_shell()

    def use_shell(
        self,
        argv: list[str] | None = None,
        env: dict[str, str] | None = None,
        clear: bool = True,
    ) -> None:
        """Run `argv` as the terminal's shell from now on, and start it.

        With no command it is the user's own login shell. Whatever was running,
        shell or task, is ended; a task ended this way is not reported.
        """
        self._shell, self._shell_env = argv, env
        self._task = None
        if clear:
            self._send(RESET)
        self._start()

    def run_task(
        self, argv: list[str], env: dict[str, str], done: Callable[[int], None]
    ) -> None:
        """Run a command in place of the shell, where the user can watch it.

        `done` is called with its exit status. Nothing runs in the terminal
        after that until `use_shell` is called or the user presses Return.
        """
        self._task = (argv, env, done)
        self._start()

    def show_message(self, text: str) -> None:
        """Write a line of Pyde's own into the terminal, in bold to set it
        apart from the output of what runs there."""
        self._send(f"\r\n{BOLD}{text}{PLAIN}\r\n")

    def focus_terminal(self) -> None:
        """Put keyboard focus in the terminal, ready to type a command."""
        self.setFocus()
        self._bridge.focus.emit()

    def shutdown(self) -> None:
        """End the shell, for good. Call before the window goes away.

        Nothing is started after this. Otherwise a window closed while its
        terminal's page was still loading would get a shell once it had, and
        nothing would ever end that one.
        """
        self._shut_down = True
        self._session.stop()

    # Keeping the window's keyboard shortcuts working while typing here.

    def childEvent(self, event: QChildEvent) -> None:
        """Watch the events of the widget the page is shown in.

        The web view makes that widget itself, and it is the one with keyboard
        focus while the terminal is typed into.
        """
        if event.added() and event.child().isWidgetType():
            event.child().installEventFilter(self)
        super().childEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Stop the page keeping a key that is one of the window's shortcuts.

        Before running a shortcut, Qt asks whatever has keyboard focus whether
        it wants the key for itself. A web page that is editing text says yes
        to the keys for bold, italic, underline and the like, and the terminal
        counts as editing text, though those mean nothing in it. So the page
        is not asked about a key that is a shortcut.
        """
        if event.type() == QEvent.Type.ShortcutOverride:
            if self._is_shortcut(event.keyCombination()):
                event.ignore()
                return True
        elif event.type() == QEvent.Type.DragEnter:
            # Nothing may be dropped on the page; see `__init__`.
            event.ignore()
            return True
        return super().eventFilter(watched, event)

    def _is_shortcut(self, key: QKeyCombination) -> bool:
        """Whether a key is, or begins, the shortcut of one of the window's actions."""
        pressed = QKeySequence(key)
        no_match = QKeySequence.SequenceMatch.NoMatch
        return any(
            pressed.matches(action.shortcut()) != no_match
            for action in self.window().actions()
        )

    # Called by the page, through the bridge.

    def page_ready(self, rows: int, columns: int) -> None:
        self._size = (rows, columns)
        self._send_theme(QGuiApplication.styleHints().colorScheme())
        # What was written before there was a page to show it.
        self._send_outbox()
        self._start()
        self.started.emit()

    def typed(self, text: str) -> None:
        if self._session.running:
            self._session.write(text)
        elif "\r" in text:
            self._start()

    def resized(self, rows: int, columns: int) -> None:
        if self._size is None:
            # The page fits itself to the view a moment before it is ready.
            # Taking its size from that would have what is started in between
            # started again by `page_ready`, which brings the size itself.
            return
        self._size = (rows, columns)
        self._session.resize(rows, columns)

    def acknowledged(self, count: int) -> None:
        self._unacknowledged -= count
        if self._unacknowledged < LOW_WATER_MARK:
            self._session.set_paused(False)

    def _start(self) -> None:
        """Start the task if there is one, and otherwise the shell."""
        if self._shut_down:
            return
        if self._size is None:
            # The page has yet to load, and starts this when it is ready.
            return
        if self._task is not None:
            argv, env, _ = self._task
        else:
            argv = self._shell or default_shell_command()
            env = self._shell_env or shell_environment()
        self._session.start(argv, self.folder, env, *self._size)

    def _exited(self, status: int) -> None:
        if self._task is None:
            self._send(EXITED_NOTICE)
        else:
            done = self._task[2]
            self._task = None
            done(status)

    def _wrote(self, text: str) -> None:
        self.has_output = True
        self._send(text)

    def _send(self, text: str) -> None:
        """Show text in the terminal, shortly, or once its page has loaded."""
        self._outbox.append(text)
        if self._size is not None and not self._outbox_timer.isActive():
            self._outbox_timer.start()

    def _send_outbox(self) -> None:
        """Pass the gathered output on, pausing the shell if the page is behind."""
        if not self._outbox:
            return
        text = "".join(self._outbox)
        self._outbox.clear()
        self._unacknowledged += len(text)
        if self._unacknowledged > HIGH_WATER_MARK:
            self._session.set_paused(True)
        self._bridge.output.emit(text)

    def _send_theme(self, scheme: Qt.ColorScheme) -> None:
        self._bridge.theme.emit(scheme == Qt.ColorScheme.Dark)
