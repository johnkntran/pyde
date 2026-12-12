"""What the file tree's menu does to the files and folders on disk."""

import errno
import os
import sys
from pathlib import Path

from PySide6.QtCore import QFile, QProcess

# What this system calls the place that deleted files go, and the program
# that shows the files on disk.
TRASH = "Recycle Bin" if sys.platform == "win32" else "Trash"
FILE_MANAGER = "File Explorer" if sys.platform == "win32" else "Finder"


def create_file(folder: Path, name: str) -> Path:
    """Make an empty file in a folder, and return its path.

    The name may lead through folders, as `tests/test_app.py` does, and any
    of them that are missing are made too. Raises OSError, which is a
    FileExistsError if something has the name already.
    """
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=False)
    return path


def create_folder(folder: Path, name: str) -> Path:
    """Make a folder in a folder, and return its path. The name and the
    errors are as for `create_file`."""
    path = folder / name
    path.mkdir(parents=True)
    return path


def rename(path: Path, name: str) -> Path:
    """Give a file or folder another name, in the folder it is in, and return
    its new path.

    Raises OSError, which is a FileExistsError if something else has the name
    already, and ValueError if the name is not one that a file can have.
    """
    target = path.with_name(name)
    # Renaming would replace a file that is in the way without a word. On a
    # disk that ignores capitals, though, a name that differs only in those
    # is found there already, as the file itself.
    if target.exists() and not target.samefile(path):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))
    path.rename(target)
    return target


def move_to_trash(path: Path) -> bool:
    """Move a file, or a folder and all that is in it, to the Trash, from
    where it can be put back. Returns whether that worked; Qt does not say
    why when it did not."""
    return QFile(str(path)).moveToTrash()


def reveal(path: Path) -> None:
    """Show a file or folder in the Finder, selected, in the folder it is in."""
    if sys.platform == "win32":
        QProcess.startDetached("explorer", ["/select,", str(path)])
    else:
        QProcess.startDetached("open", ["-R", str(path)])
