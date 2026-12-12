"""The tree of files in the open folder."""

from pathlib import Path

from PySide6.QtCore import (
    QDir,
    QModelIndex,
    QPoint,
    QSortFilterProxyModel,
    Signal,
    SignalInstance,
)
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QFileSystemModel, QTreeView, QWidget

# Clutter that is never worth showing. Other dotfiles stay visible, because
# files such as .gitignore and .devcontainer are ones people edit.
HIDDEN_NAMES = {".git", ".DS_Store"}


class _FoldersFirst(QSortFilterProxyModel):
    """Sorts folders ahead of files, and leaves out the hidden names."""

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:
        return self.sourceModel().index(row, 0, parent).data() not in HIDDEN_NAMES

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        files = self.sourceModel()
        if files.isDir(left) != files.isDir(right):
            return files.isDir(left)
        return files.fileName(left).lower() < files.fileName(right).lower()


class FileTree(QTreeView):
    # The user clicked a file, to look at it.
    file_clicked = Signal(Path)
    # The user opened a file to work in, by double-clicking it or pressing
    # Return on it.
    file_activated = Signal(Path)
    # The user right-clicked, for a menu of things to do with the selected
    # entry: where on the screen to show it.
    menu_requested = Signal(QPoint)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._files = QFileSystemModel(self)
        self._files.setFilter(
            QDir.Filter.AllEntries | QDir.Filter.NoDotAndDotDot | QDir.Filter.Hidden
        )
        self._sorted = _FoldersFirst(self)
        self._sorted.setSourceModel(self._files)
        self._sorted.sort(0)

        self.setHeaderHidden(True)
        self.clicked.connect(lambda index: self._announce(index, self.file_clicked))
        self.activated.connect(lambda index: self._announce(index, self.file_activated))

    def set_folder(self, folder: Path) -> None:
        """Show the contents of a folder."""
        # The model is attached only now, so that the tree is empty, not a view
        # of the whole disk, until a folder is opened.
        if self.model() is None:
            self.setModel(self._sorted)
            # Name is the only column worth the space; hide size, type, and date.
            for column in range(1, self._files.columnCount()):
                self.hideColumn(column)
        root = self._files.setRootPath(str(folder))
        self.setRootIndex(self._sorted.mapFromSource(root))

    def selected_path(self) -> Path | None:
        """The file or folder that is selected, if one is."""
        index = self.currentIndex()
        # Qt makes the first entry the current one when keyboard focus comes
        # to the tree, without selecting it. Nothing shows that it has, so
        # that entry is not one the user chose.
        if self.model() is None or not self.selectionModel().isSelected(index):
            return None
        return Path(self._files.filePath(self._sorted.mapToSource(index)))

    def select(self, path: Path) -> None:
        """Select a file or folder, and show it: the folders it is in are
        opened, and the tree is scrolled to it."""
        # Asked for by its path, a file made a moment ago is found at once,
        # without the wait for the tree to notice it.
        index = self._sorted.mapFromSource(self._files.index(str(path)))
        if index.isValid():
            self.setCurrentIndex(index)
            self.scrollTo(index)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        # A right-click on an entry selects it. One on the space below the
        # entries is for the folder as a whole, so it leaves none selected.
        index = self.indexAt(event.pos())
        if index.isValid():
            self.setCurrentIndex(index)
        elif self.selectionModel() is not None:
            self.selectionModel().clear()
        self.menu_requested.emit(event.globalPos())

    def _announce(self, index: QModelIndex, signal: SignalInstance) -> None:
        """Pass the path of the file at `index` to `signal`. Folders are passed over."""
        source = self._sorted.mapToSource(index)
        if not self._files.isDir(source):
            signal.emit(Path(self._files.filePath(source)))
