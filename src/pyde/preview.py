"""Read-only previews, for files that are easier to read rendered than raw.

Markdown is shown formatted, and comma- or tab-separated values as a table.
A preview shows the editor's text as it stood when the preview was opened,
or was last refreshed; to change the file, the user goes back to the editor.
"""

import csv
import io
import re
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt, QUrl
from PySide6.QtGui import QTextCursor, QTextDocument, QTextFormat
from PySide6.QtWidgets import QStackedWidget, QTableView, QTextBrowser, QWidget

from pyde.editor import CodeEditor

MARKDOWN_SUFFIXES = {".md", ".markdown"}
# The character that separates values, by file suffix.
DELIMITERS = {".csv": ",", ".tsv": "\t"}

# Space around the rendered Markdown, in pixels.
MARKDOWN_MARGIN = 16
# Columns are sized to fit their contents, judged from this many rows so that
# a long file opens quickly, and no wider than this many pixels.
ROWS_MEASURED = 100
MAX_COLUMN_WIDTH = 400


# The HTML elements that have no closing tag.
VOID_ELEMENTS = {
    "area", "base", "br", "col", "embed", "hr", "img",
    "input", "link", "meta", "source", "track", "wbr",
}  # fmt: skip
# Put after the "<" of a tag, this keeps it from being read as a tag. It has no
# width, and is taken out of the preview once the preview is made.
WORD_JOINER = "\u2060"
# The comments and tags in Markdown. Text that is not HTML, whatever it looks
# like, is found first so that it is passed over.
_HTML = re.compile(
    r"""
    (?P<literal>
        # A fenced code block, up to its closing fence or the end of the text.
        ^[ \t>]* (?P<fence> `{3,} | ~{3,} ) [^\n]* \n
        .*? (?: ^[ \t>]* (?P=fence) [`~]* [ \t]* $ | \Z )
      |
        # A character escaped with a backslash, as in \<br>.
        \\ .
      |
        # Where a link goes, written in angle brackets: [text](<my file.md>).
        (?<= \]\( ) < [^<>\n]* >
    )
    # A line with a "<" in it that is set in by four spaces or a tab, as code
    # is, though so is what comes under an item in a list.
    | ^ (?P<indented> (?: [ ]{4} | \t ) [^\n<]* < [^\n]* )
    # A code span, which ends in the paragraph it began in.
    | (?P<span>
        (?<!`) (?P<ticks> `+ ) (?!`)
        (?: (?! \n[ \t]*\n ) . )+?
        (?<!`) (?P=ticks) (?!`)
    )
    | (?P<comment> <!-- .*? --> )
    # A tag. Its attributes may be on several lines, with no blank line among
    # them.
    | < (?P<closing> / )? (?P<name> [a-z][a-z0-9-]* ) (?= [\s/>] )
      (?: [^<>"'\n] | \n (?! [ \t]*\n ) | "[^"\n]*" | '[^'\n]*' )*? >
    """,
    re.VERBOSE | re.DOTALL | re.MULTILINE | re.IGNORECASE,
)


def can_preview(path: Path | None) -> bool:
    """Whether a file is of a kind that has a preview."""
    suffix = path.suffix.lower() if path else ""
    return suffix in MARKDOWN_SUFFIXES or suffix in DELIMITERS


def _as_text(tag: str) -> str:
    """A tag, marked so that it is shown as it was written."""
    return f"<{WORD_JOINER}{tag[1:]}"


def _indented_code(markdown: str) -> set[str]:
    """The lines of the code blocks that are made by indenting, less the indents.

    Qt is asked for them, since whether an indented line is code depends on
    all that came before it. It is asked with HTML turned off, which is when
    it shows all of the text.
    """
    features = QTextDocument.MarkdownFeature
    document = QTextDocument()
    document.setMarkdown(
        markdown, features.MarkdownDialectGitHub | features.MarkdownNoHTML
    )
    # Every code block is marked with its language, and a fenced one with its
    # fence as well.
    language = QTextFormat.Property.BlockCodeLanguage
    fence = QTextFormat.Property.BlockCodeFence
    lines = set()
    block = document.begin()
    while block.isValid():
        form = block.blockFormat()
        if form.hasProperty(language) and not form.hasProperty(fence):
            lines.add(block.text().strip())
        block = block.next()
    return lines


def _with_html_qt_can_show(markdown: str) -> str:
    """Markdown with its HTML rewritten so that Qt shows all of the text.

    Qt holds HTML back, along with the text that follows it, until it has
    counted as many closing tags as opening ones. A tag with no partner leaves
    that count uneven, so that nothing after it is ever shown. So here:

    - A tag that has no closing tag, like <br>, is closed where it stands
      (<br />).
    - Any other tag with no partner, like the <name> of a placeholder, is
      marked to be shown as text.
    - A comment is left out, since it may hold tags of its own.

    Code is kept as it was written. In a code span the tags are marked too,
    since Qt reads a line that begins with one as HTML, code span or not.
    """
    pieces = []
    # Where in `pieces` each opening tag still to be closed is, and its name.
    opened: list[tuple[int, str]] = []
    # The lines of indented code, found once there is a line that may be one.
    code = None
    end = at = 0
    while found := _HTML.search(markdown, at):
        at = found.end()
        if found["indented"]:
            if code is None:
                code = _indented_code(markdown)
            if found["indented"].strip() not in code:
                # The line is not code, so it is looked through for tags.
                at = found.start() + 1
                continue
        pieces.append(markdown[end : found.start()])
        end = found.end()
        piece = found[0]
        name = (found["name"] or "").lower()
        if found["comment"]:
            piece = ""
        elif found["span"]:
            piece = piece.replace("<", f"<{WORD_JOINER}")
        elif name in VOID_ELEMENTS:
            if found["closing"]:
                piece = ""
            elif not piece.endswith("/>"):
                piece = f"{piece[:-1].rstrip()} />"
        elif found["closing"]:
            partner = next(
                (i for i in reversed(range(len(opened))) if opened[i][1] == name),
                None,
            )
            if partner is None:
                piece = _as_text(piece)
            else:
                # The tags opened since its partner were never closed. They
                # are inside its HTML, where "<" is written as "&lt;".
                for place, _ in opened[partner + 1 :]:
                    pieces[place] = f"&lt;{pieces[place][1:]}"
                del opened[partner:]
        elif name and not piece.endswith("/>"):
            opened.append((len(pieces), name))
        pieces.append(piece)
    for place, _ in opened:
        pieces[place] = _as_text(pieces[place])
    pieces.append(markdown[end:])
    return "".join(pieces)


class MarkdownPreview(QTextBrowser):
    """Markdown as formatted text: real headings, bold, rules, and tables."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # Links to the web open in the browser.
        self.setOpenExternalLinks(True)
        self.document().setDocumentMargin(MARKDOWN_MARGIN)

    def show_text(self, text: str, path: Path) -> None:
        # Relative links and images are relative to the file's folder.
        self.document().setBaseUrl(QUrl.fromLocalFile(f"{path.parent}/"))
        self.setMarkdown(_with_html_qt_can_show(text))
        # The marks that kept tags from being read as tags have done their
        # work. Taking them out as one edit is much the quicker way.
        document = self.document()
        edit = QTextCursor(document)
        edit.beginEditBlock()
        mark = document.find(WORD_JOINER)
        while not mark.isNull():
            mark.removeSelectedText()
            mark = document.find(WORD_JOINER, mark)
        edit.endEditBlock()


class _Table(QAbstractTableModel):
    """Rows of values, the first of which names the columns."""

    def __init__(self, rows: list[list[str]], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._names = rows[0] if rows else []
        self._rows = rows[1:]
        # Rows may be of different lengths; the table is as wide as the longest.
        self._width = max((len(row) for row in rows), default=0)

    # A table has no rows or columns below any of its cells, which is what a
    # valid parent would be asking about.

    def rowCount(self, parent: QModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else self._width

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        row = self._rows[index.row()]
        return row[index.column()] if index.column() < len(row) else ""

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Vertical:
            return section + 1
        return self._names[section] if section < len(self._names) else ""


class TablePreview(QTableView):
    """Comma- or tab-separated values as a table, with the first row as its
    column headings."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        header = self.horizontalHeader()
        header.setResizeContentsPrecision(ROWS_MEASURED)
        header.setMaximumSectionSize(MAX_COLUMN_WIDTH)

    def show_text(self, text: str, path: Path) -> None:
        delimiter = DELIMITERS[path.suffix.lower()]
        # newline="" lets a quoted value contain line breaks.
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
        previous = self.model()
        self.setModel(_Table(rows, self))
        if previous is not None:
            previous.deleteLater()
        self.resizeColumnsToContents()


class FileView(QStackedWidget):
    """One open file: its editor and, for some kinds of file, a read-only
    preview that can be shown in the editor's place."""

    def __init__(self, editor: CodeEditor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.editor = editor
        self.addWidget(editor)
        self._preview: MarkdownPreview | TablePreview | None = None

    @property
    def can_preview(self) -> bool:
        return can_preview(self.editor.path)

    @property
    def previewing(self) -> bool:
        return self.currentWidget() is not self.editor

    def set_previewing(self, previewing: bool) -> None:
        """Show the preview, made from the editor's current text, or the editor.

        A file of a kind that has no preview always shows its editor.
        """
        if not (previewing and self.can_preview):
            self.setCurrentWidget(self.editor)
            return
        path = self.editor.path
        kind = (
            MarkdownPreview
            if path.suffix.lower() in MARKDOWN_SUFFIXES
            else TablePreview
        )
        if not isinstance(self._preview, kind):
            # The first preview, or the file was saved as a different kind.
            if self._preview is not None:
                self.removeWidget(self._preview)
                self._preview.deleteLater()
            self._preview = kind()
            self.addWidget(self._preview)
        self._preview.show_text(self.editor.toPlainText(), path)
        self.setCurrentWidget(self._preview)

    def refresh(self) -> None:
        """Bring the preview, if it is showing, up to date with the editor's
        text, and leave it scrolled to where it was."""
        if self.previewing:
            bar = self._preview.verticalScrollBar()
            place = bar.value()
            self._preview.show_text(self.editor.toPlainText(), self.editor.path)
            bar.setValue(place)
