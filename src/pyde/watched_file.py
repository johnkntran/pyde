"""A text file that says when something else changes it on disk."""

from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

# Editors save in bursts, and some replace the file instead of writing to it,
# so a change is acted on only after this long a quiet moment.
SETTLE_MS = 100


class WatchedFile(QObject):
    """A file, such as a settings file, that may not exist yet.

    `read` gives its text, and `write` replaces it. `changed` says that the
    file is no longer as either of them left it, whether it was edited,
    created, replaced, or deleted.
    """

    changed = Signal()

    def __init__(self, path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path = path
        # What the file held when it was last read or written; None if it was
        # missing. Kept as it is on disk, so that a change to the line endings
        # alone is still a change.
        self._data: bytes | None = None

        self._settle = QTimer(self, singleShot=True, interval=SETTLE_MS)
        self._settle.timeout.connect(self._check)
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(lambda _path: self._settle.start())
        self._watcher.directoryChanged.connect(lambda _path: self._settle.start())

    def read(self) -> str | None:
        """The file's text, or None if it does not exist. Watches it from now on.

        The line endings are the file's own. Raises OSError if the file cannot
        be read, and UnicodeDecodeError if it is not UTF-8 text.
        """
        self._watch()
        data = self._read_now()
        # A file that is not text has not been read, so it stays a change.
        text = None if data is None else data.decode("utf-8")
        self._data = data
        return text

    def write(self, text: str) -> None:
        """Replace the file's text, creating the file if need be. Watches it
        from now on. Raises OSError if it cannot be written."""
        data = text.encode("utf-8")
        self.path.write_bytes(data)
        self._data = data
        self._watch()

    def differs(self) -> bool:
        """Whether the file is no longer as it was last read or written.

        Raises OSError if the file is there but cannot be read.
        """
        return self._read_now() != self._data

    def _watch(self) -> None:
        # The folder is watched as well as the file, because an editor that
        # saves by replacing the file leaves the old watch pointing at nothing.
        watched = self._watcher.files() + self._watcher.directories()
        for target in (self.path, self.path.parent):
            if target.exists() and str(target) not in watched:
                self._watcher.addPath(str(target))

    def _read_now(self) -> bytes | None:
        try:
            return self.path.read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            # The second is a folder above the file having become a file.
            return None

    def _check(self) -> None:
        self._watch()
        # The folder also changes when other files in it do.
        if self.differs():
            self.changed.emit()
