"""The tabs that hold the open files."""

from PySide6.QtWidgets import QComboBox, QTabWidget, QWidget

from pyde.preview import FileView


class FileTabs(QTabWidget):
    """A tab for each of some open files.

    The window has two of these, side by side, so that two files can be seen
    at once. At the right of the tab bar, for files that have a preview, is a
    picker for whether the current file shows as its raw text or as that
    preview.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, documentMode=True, tabsClosable=True, movable=True)
        self.view_picker = QComboBox()
        self.view_picker.addItems(["Raw", "Preview"])
        self.setCornerWidget(self.view_picker)
        self.currentChanged.connect(self.update_view_picker)

    def views(self) -> list[FileView]:
        return [self.widget(index) for index in range(self.count())]

    def update_view_picker(self) -> None:
        """Make the picker match the current file."""
        view = self.currentWidget()
        if view is not None and view.previewing and not view.can_preview:
            view.set_previewing(False)
        self.view_picker.setVisible(view is not None and view.can_preview)
        self.view_picker.setCurrentIndex(1 if view and view.previewing else 0)
