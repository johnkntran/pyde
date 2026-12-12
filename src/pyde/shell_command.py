"""The `pyde` command for the terminal, which the macOS app can install.

The app carries a launcher script. Installing the command links to it from a
folder on every shell's path, after which `pyde`, `pyde .`, and
`pyde some/file` work in any terminal.
"""

import shlex
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QProcess

# Where the command goes: the folder macOS puts on every shell's path for
# what the user installs.
LINK = Path("/usr/local/bin/pyde")
_LAUNCHER = Path(__file__).parent / "resources" / "bin" / "pyde"


def launcher() -> Path | None:
    """The launcher script of the app Pyde is running from.

    None if it is not running from Pyde.app: on Windows, or from source.
    """
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        return _LAUNCHER.resolve()
    return None


def install(parent: QObject, report: Callable[[str], None]) -> None:
    """Link the `pyde` command to the app's launcher, and report how it went.

    The folder the link goes in usually belongs to the system. macOS then
    asks for an administrator's password, and the report comes once the user
    has answered.
    """
    script, link = launcher(), LINK
    installed = f"The pyde command is installed in {link.parent}"
    if link.is_symlink():
        if link.readlink() == script:
            report(installed)
            return
    elif link.exists():
        report(f"{link} is not Pyde's. Remove it, then install the command again.")
        return

    def finish(succeeded: bool) -> None:
        report(installed if succeeded else "The pyde command was not installed")

    try:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.unlink(missing_ok=True)
        link.symlink_to(script)
    except PermissionError:
        process = QProcess(parent)
        process.finished.connect(lambda code, _status: finish(code == 0))
        process.finished.connect(process.deleteLater)
        program, *arguments = _administrator_command(script, link)
        process.start(program, arguments)
    except OSError as error:
        report(f"The pyde command was not installed: {error.strerror}")
    else:
        finish(True)


def _administrator_command(script: Path, link: Path) -> list[str]:
    """A command that makes the link as an administrator.

    It has macOS ask for the password, in a dialog that says what for.
    """
    folder, target, name = (shlex.quote(str(p)) for p in (link.parent, script, link))
    return [
        "/usr/bin/osascript",
        "-e",
        "on run {command, reason}",
        "-e",
        "do shell script command with prompt reason with administrator privileges",
        "-e",
        "end run",
        f"mkdir -p {folder} && ln -sf {target} {name}",
        f"Pyde wants to install the pyde command in {link.parent}.",
    ]
