"""Application startup."""

import argparse
import os
import sys
from pathlib import Path

from pygments.styles import get_style_by_name
from pygments.util import ClassNotFound
from PySide6.QtCore import QEvent, QTimer, Signal
from PySide6.QtGui import QFileOpenEvent
from PySide6.QtWidgets import QApplication

from pyde import __version__, shell_command
from pyde.highlighter import DARK_STYLE, LIGHT_STYLE, lexer_for

# Importing the window also imports QtWebEngine, which Qt requires to happen
# before the QApplication is created.
from pyde.main_window import MainWindow

SMOKE_TEST_TIMEOUT_MS = 30_000
SMOKE_TEST_POLL_MS = 100
# One file name for each of the Pygments lexer modules worth checking.
SMOKE_TEST_FILE_NAMES = ("a.py", "a.json", "a.toml", "a.html", "a.md", "Dockerfile")


class Application(QApplication):
    """The application, which macOS can ask to open a folder or a file.

    It asks with an event, not with an argument to the program, since Pyde
    may be running already. That is how the `pyde` command hands over what
    it was given.
    """

    open_requested = Signal(Path)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FileOpen:
            path = _path_asked_for(event)
            if path is not None:
                self.open_requested.emit(path)
            return True
        return super().event(event)


def _path_asked_for(event: QFileOpenEvent) -> Path | None:
    """What macOS is asking Pyde to open: a folder, or a file, which may have
    a line to go to after it. None if there is no telling.

    macOS only passes on files that exist, which a file with a line after
    its name does not. The `pyde` command sends one as an address instead,
    `pyde://open/` and then the path, each byte of it as two hex digits so
    that nothing in it needs escaping.
    """
    url = event.url()
    if url.scheme() != "pyde":
        return Path(event.file())
    try:
        path = bytes.fromhex(url.path().removeprefix("/")).decode()
    except ValueError:
        return None
    return Path(path) if path else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pyde", description="The Pyde code editor.")
    parser.add_argument("--version", action="version", version=f"pyde {__version__}")
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="start, check the terminal and syntax highlighting, then exit; "
        "used to verify packaged builds",
    )
    parser.add_argument(
        "path", nargs="?", type=Path, help="a folder or file to open at startup"
    )
    args = parser.parse_args(argv)

    app = Application(sys.argv[:1])
    app.setApplicationName("Pyde")
    app.setApplicationVersion(__version__)

    window = MainWindow()
    app.open_requested.connect(window.open_on_request)
    if args.path:
        window.open_path(args.path)
    if args.smoke_test:
        _run_smoke_test(app, window)
    window.show()
    return app.exec()


def _run_smoke_test(app: QApplication, window: MainWindow) -> None:
    """Exit 0 if the parts a packaged build is most likely to lack all work.

    Those are the parts loaded by name at run time, which PyInstaller cannot
    see when it decides what to bundle: Pygments' lexers and styles, and the
    terminal, which needs the web engine's helper process, the xterm.js files,
    and a shell on a pseudo-terminal that Pyde can read from. The macOS app
    also carries the script behind the `pyde` command, which PyInstaller
    leaves runnable only if it was when the app was built.
    """
    problems = _highlighting_problems()
    launcher = shell_command.launcher()
    if launcher is not None and not os.access(launcher, os.X_OK):
        problems.append("the script behind the pyde command cannot be run")

    def finish(terminal_works: bool) -> None:
        if not terminal_works:
            problems.append("the terminal did not start a shell and show its output")
        for problem in problems:
            print(f"smoke test failed: {problem}", file=sys.stderr)
        window.terminal_view.shutdown()
        app.exit(1 if problems else 0)

    # The terminal starts when it is first shown, and a shell writes its
    # prompt as soon as it starts.
    window.toggle_terminal()
    watch = QTimer(window, interval=SMOKE_TEST_POLL_MS)
    watch.timeout.connect(lambda: window.terminal_view.has_output and finish(True))
    watch.start()
    QTimer.singleShot(SMOKE_TEST_TIMEOUT_MS, lambda: finish(False))


def _highlighting_problems() -> list[str]:
    problems = []
    for name in SMOKE_TEST_FILE_NAMES:
        try:
            lexer = lexer_for(name)
        except ImportError:
            lexer = None
        if lexer is None:
            problems.append(f"no syntax highlighting for {name}")
    for style in (LIGHT_STYLE, DARK_STYLE):
        try:
            get_style_by_name(style)
        except ClassNotFound:
            problems.append(f"the {style} color style is missing")
    return problems
