"""The text editing widget: one per open file."""

import errno
import os
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from difflib import SequenceMatcher
from itertools import accumulate
from pathlib import Path

from PySide6.QtCore import (
    QMimeData,
    QObject,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QDragEnterEvent,
    QFontDatabase,
    QGuiApplication,
    QInputMethodEvent,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QPolygonF,
    QResizeEvent,
    QTextBlock,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit, QWidget

from pyde.comments import comment_marks
from pyde.highlighter import SyntaxHighlighter, lexer_for, utf16_length
from pyde.watched_file import WatchedFile

# How many spaces a file is indented by, unless its lines show otherwise, and
# how many columns a tab takes up.
INDENT_WIDTH = 4
FONT_SIZE = 13
# Space between the line numbers and the edges of their gutter.
GUTTER_PADDING = 8
# The files whose lines fold, unless the settings say otherwise: those whose
# names end in one of these.
FOLDING_EXTENSIONS = (".json", ".jsonl", ".jsonc")

# Qt puts this character, not "\n", between the lines of a multi-line selection.
PARAGRAPH_SEPARATOR = "\u2029"

# A file that has changed on disk is compared with the text line by line, so
# long as no more of its lines than this differ. Comparing more could hold
# Pyde up for seconds.
MAX_LINES_COMPARED = 5_000

_KEEP_ANCHOR = QTextCursor.MoveMode.KeepAnchor
_MOVE_ANCHOR = QTextCursor.MoveMode.MoveAnchor
_MOVE = QTextCursor.MoveOperation
_STANDARD_KEY = QKeySequence.StandardKey


class _WordWrap(QObject):
    """Whether a line too long to fit across an editor carries on along the
    rows below it, rather than running off the right edge.

    Every editor shares this, and lays its text out again when it changes.
    """

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.enabled = False

    def set(self, enabled: bool) -> None:
        if enabled != self.enabled:
            self.enabled = enabled
            self.changed.emit()


word_wrap = _WordWrap()


class _CodeFolding(QObject):
    """Which files have lines that fold away under the line above them: those
    whose names end in one of these extensions.

    Every editor shares this, and looks at its file's name again when it
    changes.
    """

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.extensions = FOLDING_EXTENSIONS

    def set(self, extensions: tuple[str, ...]) -> None:
        if extensions != self.extensions:
            self.extensions = extensions
            self.changed.emit()

    def covers(self, path: Path | None) -> bool:
        return path is not None and path.name.lower().endswith(self.extensions)


code_folding = _CodeFolding()


def dropped_paths(data: QMimeData) -> list[Path]:
    """The files and folders among what is being dragged, or was dropped."""
    return [Path(url.toLocalFile()) for url in data.urls() if url.isLocalFile()]


def _is_plain(event: QKeyEvent) -> bool:
    """Whether a key was pressed on its own, with no modifier held."""
    return event.modifiers() in (
        Qt.KeyboardModifier.NoModifier,
        Qt.KeyboardModifier.KeypadModifier,
    )


# The arrows that, with Alt held, take the cursor to an end of its line.
_LINE_ENDS = {
    Qt.Key.Key_Left: _MOVE.StartOfLine,
    Qt.Key.Key_Right: _MOVE.EndOfLine,
}
# The modifiers that make something else of Alt with an arrow. Shift is not
# one, as it selects, and nor is the mark of a key on the numeric keypad.
# Alt with Control is the key that some keyboards call AltGr.
_NOT_WITH_ALT = (
    Qt.KeyboardModifier.ControlModifier
    | Qt.KeyboardModifier.MetaModifier
    | Qt.KeyboardModifier.GroupSwitchModifier
)


def _line_end_move(
    event: QKeyEvent,
) -> tuple[QTextCursor.MoveOperation, QTextCursor.MoveMode] | None:
    """How a key moves the cursor, if it is one that takes it to an end of
    its line where the keyboard has no Command key: Alt with the left or the
    right arrow, and Shift as well to select as far.

    Qt's keys for that there are Home and End, which are a reach, and they
    still work. On a Mac it is Command with an arrow, and Alt with one moves
    by a word, so there the keys are left to Qt.
    """
    if sys.platform == "darwin":
        return None
    operation = _LINE_ENDS.get(event.key())
    # The modifiers are looked for one by one, not compared once the others
    # are taken off with `~`. On Windows that takes Alt off as well: one of
    # Qt's modifier values is negative there, which Python's flags do not
    # expect.
    modifiers = event.modifiers()
    alt = modifiers & Qt.KeyboardModifier.AltModifier
    if operation is None or not alt or modifiers & _NOT_WITH_ALT:
        return None
    selecting = modifiers & Qt.KeyboardModifier.ShiftModifier
    return operation, _KEEP_ANCHOR if selecting else _MOVE_ANCHOR


def _is_word_character(character: str) -> bool:
    return character.isalnum() or character == "_"


def _meet(first: QTextCursor, second: QTextCursor) -> bool:
    """Whether two cursors, the one that starts first given first, are to
    become one: their selections overlap, or one that selects nothing touches
    the other."""
    if first.hasSelection() and second.hasSelection():
        return second.selectionStart() < first.selectionEnd()
    return second.selectionStart() <= first.selectionEnd()


def _spanning(first: QTextCursor, second: QTextCursor) -> QTextCursor:
    """A cursor that selects all that either of two cursors does, the one that
    starts first given first."""
    if first.selectionEnd() >= second.selectionEnd():
        return first
    if first.selectionStart() == second.selectionStart():
        return second
    ends = [first.selectionStart(), second.selectionEnd()]
    if first.position() < first.anchor():
        # Selected backward, so the cursor is at the start.
        ends.reverse()
    both = QTextCursor(first)
    both.setPosition(ends[0])
    both.setPosition(ends[1], _KEEP_ANCHOR)
    return both


def _indentation(line: str) -> int | None:
    """How many columns a line is indented by, or None if it is blank."""
    text = line.lstrip()
    if not text:
        return None
    return len(line[: len(line) - len(text)].expandtabs(INDENT_WIDTH))


def _indent_of(text: str) -> str | None:
    """What a text indents its lines with: a tab, or so many spaces. None if
    none of its lines say.

    It is a tab if more lines start with one than start with spaces.
    Otherwise it is as many spaces as a line is most often indented further
    than the line above it, which is what the first line of a block is.
    """
    tabs = spaces = 0
    steps: Counter[int] = Counter()
    # How far the last line was indented, if it was by spaces alone.
    above: int | None = 0
    for line in re.finditer(r"^([ \t]*)\S", text, re.MULTILINE):
        indentation = line.group(1)
        if "\t" in indentation:
            tabs += indentation.startswith("\t")
            above = None
            continue
        depth = len(indentation)
        # One space is not indentation: it is the star down the side of a
        # comment. Nor is more than 8 further in than the line above, which
        # is a line carried on under an open bracket.
        spaces += depth > 1
        if above is not None and 1 < depth - above <= 8:
            steps[depth - above] += 1
        above = depth
    if tabs > spaces:
        return "\t"
    if not steps:
        return None
    # Of two that are as common, the smaller: lines carried on are often
    # indented twice over, and blocks are never indented by half.
    return " " * min(steps, key=lambda step: (-steps[step], step))


def _common_start(first: list[str] | str, second: list[str] | str) -> int:
    """How many lines of two lists, or characters of two texts, are the same
    from the start."""
    return len(os.path.commonprefix([first, second]))


def _lines(text: str) -> list[str]:
    """The lines of a text, each with the line break that ends it."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def _differences(old: list[str], new: list[str]) -> list[tuple[int, int, list[str]]]:
    """What to replace in some lines to make them into others: for each run
    of lines to go, where it starts and ends, and the lines to go there."""
    start = _common_start(old, new)
    end = _common_start(old[start:][::-1], new[start:][::-1])
    old_end, new_end = len(old) - end, len(new) - end
    if max(old_end, new_end) - start > MAX_LINES_COMPARED:
        return [(start, old_end, new[start:new_end])]
    differences = []
    matcher = SequenceMatcher(None, old[start:old_end], new[start:new_end])
    for kind, old_from, old_to, new_from, new_to in matcher.get_opcodes():
        if kind == "equal":
            continue
        first, last = start + old_from, start + old_to
        lines = new[start + new_from : start + new_to]
        # The lines are taken to have been changed where they are, which is
        # what tidying them does, for as far as there are lines both to go
        # and to go there. Each is then replaced on its own, so that a cursor
        # in one of them stays in it.
        paired = min(last - first, len(lines))
        differences += [
            (first + count, first + count + 1, [line])
            for count, line in enumerate(lines[:paired])
            if line != old[first + count]
        ]
        if first + paired < last or paired < len(lines):
            differences.append((first + paired, last, lines[paired:]))
    return differences


def _remove(line: QTextBlock, start: int, end: int) -> None:
    """Remove part of a line: from one character of its text to another."""
    text = line.text()
    edit = QTextCursor(line)
    edit.setPosition(line.position() + utf16_length(text[:start]))
    edit.setPosition(line.position() + utf16_length(text[:end]), _KEEP_ANCHOR)
    edit.removeSelectedText()


def _runs(numbers: list[int]) -> list[tuple[int, int]]:
    """The first and last of each run of neighbors among some sorted numbers."""
    runs: list[tuple[int, int]] = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], number)
        else:
            runs.append((number, number))
    return runs


class _LineNumberArea(QWidget):
    """The gutter down the left side of an editor. The editor paints it."""

    def __init__(self, editor: "CodeEditor") -> None:
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self._editor.line_number_area_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:
        self._editor.paint_line_numbers(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self._editor.click_fold_arrow(event.position()):
            super().mousePressEvent(event)


class CodeEditor(QPlainTextEdit):
    # Something else has changed the file on disk, created it, or deleted it.
    file_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # The file this editor holds; None until a new file is first saved.
        self.path: Path | None = None
        # That file on disk, which says when something else changes it.
        self._file: WatchedFile | None = None
        # How the file on disk ends its lines, and what it indents them with,
        # so that saving and typing keep to the file's own style.
        self._newline = "\n"
        self._indent = " " * INDENT_WIDTH
        # Colors the text; None while the file's language is unknown.
        self._highlighter: SyntaxHighlighter | None = None
        # The cursors there are besides the one Qt gives a text widget. That
        # one is the last to have been placed: it blinks, and is kept in view.
        self._extra_cursors: list[QTextCursor] = []
        # Whether this file's lines fold, which goes by its name.
        self.folding = False
        # The folds. Each selects from the start of a line to the end of the
        # last of the lines folded away under it. Qt moves a cursor along
        # with its text, so a fold stays on its lines while others are edited.
        # The hidden lines are all those that the folds make them, so that
        # no edit can leave a line hidden with nothing to unfold it.
        self._folds: list[QTextCursor] = []
        # Where the text that an edit is changing starts and ends, until the
        # edit is done.
        self._changed: tuple[int, int] | None = None
        # How many lines the text had when it was last edited.
        self._line_count = 1
        # Where the cursor was before the key now being pressed, for as long
        # as that key has not changed the text.
        self._moving_from: int | None = None
        # Whether changes are being made that are to be undone together.
        self._in_undo_step = False

        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(FONT_SIZE)
        self.setFont(font)
        word_wrap.changed.connect(self._follow_word_wrap)
        self._follow_word_wrap()
        self.setTabStopDistance(
            INDENT_WIDTH * self.fontMetrics().horizontalAdvance(" ")
        )

        self._line_numbers = _LineNumberArea(self)
        self.blockCountChanged.connect(self._update_left_margin)
        self.updateRequest.connect(self._scroll_line_numbers)
        self._update_left_margin()

        code_folding.changed.connect(self._follow_code_folding)
        self.document().contentsChange.connect(self._note_change)
        self.document().contentsChanged.connect(self._mend_folds)
        self.cursorPositionChanged.connect(self._keep_cursor_in_view)

    @property
    def title(self) -> str:
        return self.path.name if self.path else "Untitled"

    def load(self, path: Path) -> None:
        """Replace the contents with a file's text.

        Raises OSError if the file cannot be read, and UnicodeDecodeError if it
        is not UTF-8 text.
        """
        file = WatchedFile(path)
        text = self._read(file)
        self._watch(file)
        self.clear_extra_cursors()
        self._folds = []
        self.setPlainText(text)
        self.path = path
        self._highlight_for_path()
        self._follow_code_folding()

    def reload(self) -> None:
        """Show the file's text as it now is, after something else changed it.

        Only the lines that differ are replaced, and of those only the part
        that does, so that the view and the cursors stay where they are, and
        undo still works. Raises as `load` does.
        """
        old = _lines(self.toPlainText())
        differences = _differences(old, _lines(self._read(self._file)))
        # Where each line starts, as Qt counts, and the text ends.
        starts = [0, *accumulate(map(utf16_length, old))]
        # The line at the top of the view, and how far into its rows that is.
        bar = self.verticalScrollBar()
        top = self.firstVisibleBlock()
        top_number, rows_down = top.blockNumber(), bar.value() - top.firstLineNumber()
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        # From the last, so that each is still where `starts` has it.
        for first, last, lines in reversed(differences):
            before, after = "".join(old[first:last]), "".join(lines)
            start = _common_start(before, after)
            end = _common_start(before[start:][::-1], after[start:][::-1])
            same_at_end = utf16_length(before[len(before) - end :])
            cursor.setPosition(starts[first] + utf16_length(before[:start]))
            cursor.setPosition(starts[last] - same_at_end, _KEEP_ANCHOR)
            cursor.insertText(after[start : len(after) - end])
        cursor.endEditBlock()
        # Qt keeps the view at the same line number, which the line that was
        # at its top no longer has if there are more lines above it, or fewer.
        added_above = sum(
            len(lines) - (last - first)
            for first, last, lines in differences
            if last <= top_number
        )
        if added_above:
            top_number = min(top_number + added_above, self.blockCount() - 1)
            top = self.document().findBlockByNumber(top_number)
            bar.setValue(top.firstLineNumber() + rows_down)
        self.document().setModified(False)

    def changed_on_disk(self) -> bool:
        """Whether something else has changed the file since it was last read
        or saved here, so that saving would undo what it did.

        A file that has been deleted has nothing to undo. Raises OSError if
        the file is there but cannot be read.
        """
        file = self._file
        return file is not None and file.path.exists() and file.differs()

    def _watch(self, file: WatchedFile) -> None:
        """Make a file on disk the one this editor holds, and pass on what it
        says of changes to it."""
        if self._file is not None:
            self._file.deleteLater()
        file.setParent(self)
        file.changed.connect(self.file_changed)
        self._file = file

    def _read(self, file: WatchedFile) -> str:
        """A file's text, with every line ending as Qt has them. How the file
        ends its lines and indents is noted, for typing and saving."""
        text = file.read()
        if text is None:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), file.path)
        self._newline = "\r\n" if "\r\n" in text else "\n"
        text = text.replace("\r\n", "\n")
        self._note_indent(text)
        return text

    def _note_indent(self, text: str) -> None:
        """Take up what a text indents its lines with. One that does not say
        leaves that as it was, which to begin with is 4 spaces."""
        self._indent = _indent_of(text) or self._indent

    def save(self, path: Path | None = None) -> None:
        """Write the contents to the file, or to a new path. Raises OSError."""
        path = path or self.path
        text = self.toPlainText()
        file = self._file
        if file is None or file.path != path:
            file = WatchedFile(path)
        file.write(text.replace("\n", self._newline))
        if file is not self._file:
            self._watch(file)
        # A file that was new, or had no indented lines, may say by now.
        self._note_indent(text)
        self.document().setModified(False)
        self._take_path(path)

    def follow(self, path: Path) -> None:
        """Carry on with the file at the path it has been moved to. The text
        stays as it is, unsaved changes and all. Raises as `load` does."""
        file = WatchedFile(path)
        self._read(file)
        self._watch(file)
        self._take_path(path)

    def _take_path(self, path: Path) -> None:
        """Note where the file now is. Its name may make it another kind of
        file."""
        renamed = path != self.path
        self.path = path
        if renamed:
            self._highlight_for_path()
            self._follow_code_folding()

    def select(self, line: int, column: int, length: int) -> None:
        """Select part of a line, and scroll so that it shows.

        The line is counted from 1, and the column from 0, in characters. If
        the text has changed and no longer reaches that far, the nearest place
        that exists is used.
        """
        block = self.document().findBlockByNumber(line - 1)
        if not block.isValid():
            block = self.document().lastBlock()
        text = block.text()
        self.clear_extra_cursors()
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + utf16_length(text[:column]))
        end = block.position() + utf16_length(text[: column + length])
        cursor.setPosition(end, _KEEP_ANCHOR)
        self.setTextCursor(cursor)
        self.centerCursor()

    def go_to(self, line: int, column: int = 1) -> None:
        """Put the cursor in a line, at a column of it, and scroll so that it
        shows. Both are counted from 1, in characters, and the nearest place
        that exists is used."""
        self.select(max(line, 1), max(column, 1) - 1, 0)

    def place(self) -> tuple[int, int]:
        """The line the cursor is in, and the column it is at, counted as
        `go_to` counts them."""
        cursor = self.textCursor()
        # Qt counts in UTF-16 units, of which some characters take two.
        units = cursor.block().text().encode("utf-16-le")
        before = units[: 2 * cursor.positionInBlock()].decode("utf-16-le")
        return cursor.blockNumber() + 1, len(before) + 1

    def _highlight_for_path(self) -> None:
        """Color the text as the language that the file's name implies."""
        if self._highlighter is not None:
            self._highlighter.setDocument(None)
            self._highlighter.deleteLater()
            self._highlighter = None
        lexer = lexer_for(self.path.name, self.toPlainText())
        if lexer is not None:
            self._highlighter = SyntaxHighlighter(self.document(), lexer)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if dropped_paths(event.mimeData()):
            # Files are for the window to open. A text widget left to itself
            # would type their addresses into the document.
            event.ignore()
        else:
            super().dragEnterEvent(event)

    # Line numbers

    def line_number_area_width(self) -> int:
        digits = max(2, len(str(self.blockCount())))
        numbers = digits * self.fontMetrics().horizontalAdvance("9")
        # In a file whose lines fold, the arrows that fold them take the
        # place of the space to the right of the numbers.
        right = self._fold_arrow_width() if self.folding else GUTTER_PADDING
        return GUTTER_PADDING + numbers + right

    def _fold_arrow_width(self) -> int:
        return self.fontMetrics().height()

    def paint_line_numbers(self, event: QPaintEvent) -> None:
        painter = QPainter(self._line_numbers)
        palette = self.palette()
        painter.fillRect(event.rect(), palette.color(QPalette.ColorRole.Window))
        painter.setPen(QPen(palette.color(QPalette.ColorRole.PlaceholderText), 1.5))
        painter.setFont(self.font())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        arrows = self._fold_arrow_width() if self.folding else 0
        width = self._line_numbers.width() - (arrows or GUTTER_PADDING)
        line_height = self.fontMetrics().height()
        for block, top, bottom in self._lines_in_view():
            if bottom < event.rect().top() or top > event.rect().bottom():
                continue
            # A line that wraps is numbered on its first row only. The
            # gutter is left blank beside the rows it carries on along.
            number = str(block.blockNumber() + 1)
            painter.drawText(
                0, round(top), width, line_height, Qt.AlignmentFlag.AlignRight, number
            )
            folded = self._is_folded(block)
            if self.folding and (folded or self._can_fold(block)):
                # An arrow that points down at the lines that would fold, or
                # once they are folded, across at where they were.
                reach = line_height / 5
                tips = [(-reach, -reach / 2), (0, reach / 2), (reach, -reach / 2)]
                if folded:
                    tips = [(y, x) for x, y in tips]
                middle = QPointF(width + arrows / 2, top + line_height / 2)
                painter.drawPolyline(
                    QPolygonF([middle + QPointF(x, y) for x, y in tips])
                )

    def _lines_in_view(self) -> Iterator[tuple[QTextBlock, float, float]]:
        """Each line that shows, with how far down the editor its top and its
        bottom are."""
        document = self.document()
        block = self.firstVisibleBlock()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        height = self.viewport().height()
        while block.isValid() and top <= height:
            if block.isVisible():
                bottom = top + self.blockBoundingRect(block).height()
                yield block, top, bottom
                top = bottom
            # On to the next line that shows, however many hidden ones are in
            # between. Qt keeps count of the rows above each line, and a
            # hidden line has no rows.
            row = block.firstLineNumber() + block.lineCount()
            block = document.findBlockByLineNumber(row)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        area = self.contentsRect()
        self._line_numbers.setGeometry(
            QRect(area.left(), area.top(), self.line_number_area_width(), area.height())
        )

    def _update_left_margin(self) -> None:
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

    def _scroll_line_numbers(self, rect: QRect, dy: int) -> None:
        if dy:
            self._line_numbers.scroll(0, dy)
        else:
            self._line_numbers.update(
                0, rect.y(), self._line_numbers.width(), rect.height()
            )

    # Word wrap

    def _follow_word_wrap(self) -> None:
        """Wrap long lines, or let them run off the edge, as the setting says."""
        mode = QPlainTextEdit.LineWrapMode
        # Qt scrolls to the cursor once it has laid the text out again. The
        # line at the top of the view is to stay there instead.
        top = self.firstVisibleBlock()
        self.setLineWrapMode(mode.WidgetWidth if word_wrap.enabled else mode.NoWrap)
        self.verticalScrollBar().setValue(top.firstLineNumber())

    # Code folding

    def fold(self) -> None:
        """Fold away the lines under the cursor's line. If it has none, or
        they are folded already, fold the lines that it is itself among."""
        block = self.textCursor().block()
        while self.folding and block.isValid():
            if not self._is_folded(block) and self._fold_under(block):
                return
            block = self._line_over(block)

    def unfold(self) -> None:
        """Show again the lines folded away under the cursor's line."""
        self._unfold_under(self.textCursor().block())

    def fold_all(self) -> None:
        """Fold away the lines under every line that has any. Unfolding one
        then shows the lines under it with their own still folded."""
        if not self.folding:
            return
        regions = []
        # The lines that the next might be under, each indented further than
        # the one before, and the last line that was not blank.
        over: list[tuple[int, QTextBlock]] = []
        last = block = self.document().firstBlock()
        while block.isValid():
            depth = _indentation(block.text())
            if depth is not None:
                # This line ends what is under every line indented as far.
                while over and over[-1][0] >= depth:
                    line = over.pop()[1]
                    if line != last:
                        regions.append((line, last))
                over.append((depth, block))
                last = block
            block = block.next()
        regions += [(line, last) for _depth, line in over if line != last]
        self.unfold_all()
        self._fold(regions)

    def unfold_all(self) -> None:
        self._unfold(lambda fold: True)

    def click_fold_arrow(self, place: QPointF) -> bool:
        """Fold the lines under the line whose arrow was clicked, or unfold
        them. Returns whether the click, which is somewhere in the gutter, was
        where the arrows are."""
        arrows = self._line_numbers.width() - self._fold_arrow_width()
        if not self.folding or place.x() < arrows:
            return False
        for block, top, bottom in self._lines_in_view():
            if top <= place.y() < bottom:
                if self._is_folded(block):
                    self._unfold_under(block)
                else:
                    self._fold_under(block)
                break
        return True

    def _follow_code_folding(self) -> None:
        """Have this file's lines fold, or not, as the settings say for a file
        of its name."""
        self.folding = code_folding.covers(self.path)
        if not self.folding:
            self.unfold_all()
        self._update_left_margin()
        self._line_numbers.update()

    def _lines_under(self, line: QTextBlock) -> Iterator[QTextBlock]:
        """The lines that fold away under a line: those below it that are
        indented further than it is, as far as the first that is not. The
        blank lines among them fold too, but are left out here."""
        depth = _indentation(line.text())
        block = line.next()
        while depth is not None and block.isValid():
            indent = _indentation(block.text())
            if indent is not None:
                if indent <= depth:
                    return
                yield block
            block = block.next()

    def _can_fold(self, line: QTextBlock) -> bool:
        return next(self._lines_under(line), None) is not None

    @staticmethod
    def _is_folded(line: QTextBlock) -> bool:
        """Whether a line that shows has lines folded away under it."""
        below = line.next()
        return below.isValid() and not below.isVisible()

    def _line_over(self, line: QTextBlock) -> QTextBlock:
        """The line that a line is under: the nearest above it that is
        indented less, or for a blank line, that is not blank. It is not a
        valid one if there is none."""
        depth = _indentation(line.text())
        block = line.previous()
        while block.isValid():
            indent = _indentation(block.text())
            if indent is not None and (depth is None or indent < depth):
                break
            block = block.previous()
        return block

    def _fold_under(self, line: QTextBlock) -> bool:
        """Fold away the lines under a line. Returns whether it has any."""
        under = list(self._lines_under(line))
        if under:
            self._fold([(line, under[-1])])
        return bool(under)

    def _fold(self, regions: list[tuple[QTextBlock, QTextBlock]]) -> None:
        """Fold away the lines under each of some lines, which are given with
        the last of the lines under them."""
        if not regions:
            return
        folds = []
        for line, last in regions:
            fold = QTextCursor(line)
            fold.setPosition(last.position() + last.length() - 1, _KEEP_ANCHOR)
            # Text put in right after the last line is not folded with it.
            fold.setKeepPositionOnInsert(True)
            folds.append(fold)
        self._folds += folds
        self._show_lines_of(folds)
        # A cursor among the lines now hidden has to leave them. The one Qt
        # knows of goes to the end of the line they are folded under, and
        # any other goes away.
        lead = self.textCursor()
        if not all(map(self._shows, [lead, *self._extra_cursors])):
            if not self._shows(lead):
                lead.setPosition(self._past_fold(lead.position(), forward=False))
            self._set_cursors([lead, *filter(self._shows, self._extra_cursors)])

    def _unfold_under(self, line: QTextBlock) -> None:
        document = self.document()
        self._unfold(lambda fold: document.findBlock(fold.selectionStart()) == line)

    def _unfold(self, chosen: Callable[[QTextCursor], bool]) -> None:
        """Do away with the folds that a test picks out, and show the lines
        they hid, but for those that another fold hides as well."""
        opened, kept = [], []
        for fold in self._folds:
            (opened if chosen(fold) else kept).append(fold)
        if opened:
            self._folds = kept
            self._show_lines_of(opened)

    def _hidden_by(self, fold: QTextCursor) -> tuple[int, int]:
        """Where the text that a fold hides starts and ends: at the line
        below its first, and at the end of its last. The start is past the
        end once an edit has left the fold with no lines to hide."""
        line = self.document().findBlock(fold.selectionStart())
        return line.position() + line.length(), fold.selectionEnd()

    def _show_lines_of(self, folds: list[QTextCursor]) -> None:
        self._show_lines(
            min(map(QTextCursor.selectionStart, folds)),
            max(map(QTextCursor.selectionEnd, folds)),
        )

    def _show_lines(self, start: int, end: int) -> None:
        """Show or hide each line of part of the text, as the folds have it."""
        document = self.document()
        hidden = sorted(
            (first, last)
            for first, last in map(self._hidden_by, self._folds)
            if first <= end and start <= last
        )
        top = self.firstVisibleBlock()
        block = document.findBlock(start)
        # How far the hidden text runs on, and how many of the folds that
        # was worked out from.
        reach, passed, changed = -1, 0, False
        while block.isValid() and block.position() <= end:
            while passed < len(hidden) and hidden[passed][0] <= block.position():
                reach = max(reach, hidden[passed][1])
                passed += 1
            visible = block.position() > reach
            if block.isVisible() != visible:
                block.setVisible(visible)
                # Qt goes by how many rows each line takes up, which for a
                # hidden line is none. It counts a line's rows again when it
                # next lays the line out.
                rows = max(1, block.layout().lineCount()) if visible else 0
                block.setLineCount(rows)
                changed = True
            block = block.next()
        if changed:
            # Have Qt draw the text again, and scroll only as far as there
            # are now rows to show.
            layout = document.documentLayout()
            layout.requestUpdate()
            layout.documentSizeChanged.emit(layout.documentSize())
            # The line at the top of the view stays there, however many lines
            # now show above it. If it is hidden, the next to show takes its
            # place.
            self.verticalScrollBar().setValue(top.firstLineNumber())
            self._line_numbers.update()

    def _shows(self, cursor: QTextCursor) -> bool:
        """Whether both ends of a cursor's selection are in lines that show."""
        document = self.document()
        ends = (cursor.anchor(), cursor.position())
        return all(document.findBlock(end).isVisible() for end in ends)

    def _reveal_cursors(self) -> None:
        """Unfold whatever hides a cursor, or either end of its selection."""
        if self._in_undo_step or not self._folds:
            # In an undo step, the cursors are not yet where it is to leave
            # them.
            return
        document = self.document()
        hidden = [cursor for cursor in self.cursors() if not self._shows(cursor)]
        # Where the lines they are in start. A fold hides a line whole, even
        # one that an edit has left it ending part of the way along.
        lines = {
            document.findBlock(end).position()
            for cursor in hidden
            for end in (cursor.anchor(), cursor.position())
        }

        def hides_one(fold: QTextCursor) -> bool:
            first, last = self._hidden_by(fold)
            return any(first <= line <= last for line in lines)

        if hidden:
            self._unfold(hides_one)

    def _past_fold(self, position: int, forward: bool) -> int | None:
        """Where a place among hidden lines comes out of them: at the start
        of the line after them, going forward, and going back, at the end of
        the line they are folded under. None if they run on to the end of the
        text. A place in a line that shows is where it is already."""
        document = self.document()
        block = document.findBlock(position)
        if block.isVisible():
            return position
        # Qt keeps count of the rows above each line. A hidden line has no
        # rows, so the count for it is the row that the next line to show
        # starts on.
        row = block.firstLineNumber()
        block = document.findBlockByLineNumber(row if forward else row - 1)
        if not block.isValid():
            return None
        return block.position() + (0 if forward else block.length() - 1)

    def _keep_cursor_in_view(self) -> None:
        """Keep the cursor out of lines that are folded away.

        A key that moves it in among them takes it on out of their other
        side, as there is nothing there to move through. Anything else that
        puts it among them, as finding text there does, unfolds them.
        """
        cursor = self.textCursor()
        start = self._moving_from
        past = None
        if start is not None and not cursor.block().isVisible():
            # Qt has taken it as far as the last of the hidden lines.
            past = self._past_fold(cursor.position(), cursor.position() > start)
        if past is None:
            self._reveal_cursors()
        else:
            cursor.setPosition(
                past, _KEEP_ANCHOR if cursor.hasSelection() else _MOVE_ANCHOR
            )
            self.setTextCursor(cursor)

    def _note_change(self, position: int, _removed: int, added: int) -> None:
        self._changed = (position, position + added)
        self._moving_from = None

    def _mend_folds(self) -> None:
        """Put the folds right once an edit is done.

        An edit to lines that are folded away unfolds them, so that what it
        did shows. Undo and Replace All make such edits, and Qt may then put
        the cursor in those lines without saying that it has moved.
        """
        if self.folding:
            # Which lines have lines under them to fold may have changed.
            self._line_numbers.update()
        document = self.document()
        changed, self._changed = self._changed, None
        line_count, self._line_count = self._line_count, document.blockCount()
        if changed is None or not self._folds:
            return
        # Qt counts the end of the text as changed when all of it is replaced.
        start, end = (min(place, document.characterCount() - 1) for place in changed)
        first, last = document.findBlock(start), document.findBlock(end)
        if line_count == self._line_count and first == last and first.isVisible():
            # Typing within a line that shows leaves every line where it was.
            return

        def spent_or_edited(fold: QTextCursor) -> bool:
            """Whether a fold has no lines left to hide, or the edit changed
            the text that it hides."""
            hidden_from, hidden_to = self._hidden_by(fold)
            line = document.findBlock(hidden_to)
            return (
                hidden_to < hidden_from
                # A fold ends where a line does, until its last line is added
                # to or cut short. A change that starts right there, such as
                # the next line being cut, leaves the hidden text as it was.
                or hidden_to != line.position() + line.length() - 1
                or (start < hidden_to and hidden_from <= end)
            )

        self._unfold(spent_or_edited)
        self._show_lines(start, end)
        self._reveal_cursors()

    # Keys

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        several = bool(self._extra_cursors)
        selecting = any(cursor.hasSelection() for cursor in self.cursors())
        editable = not self.isReadOnly()
        tab = key == Qt.Key.Key_Tab and _is_plain(event)
        if several and key == Qt.Key.Key_Escape:
            self.clear_extra_cursors()
        elif several and event.matches(_STANDARD_KEY.Copy):
            self._copy_selections()
        elif editable and (key == Qt.Key.Key_Backtab or (tab and selecting)):
            self._shift_selected_lines(indent=tab)
        elif editable and event.matches(_STANDARD_KEY.Cut) and not selecting:
            self._cut_lines()
        elif not several:
            self._press(event)
        elif editable and event.matches(_STANDARD_KEY.Cut):
            self._cut_selections()
        elif editable and event.matches(_STANDARD_KEY.Paste):
            self._paste(event)
        elif event.matches(_STANDARD_KEY.Undo) or event.matches(_STANDARD_KEY.Redo):
            self._undo_or_redo(event)
        else:
            self._press_at_every_cursor(event)

    def _press(self, event: QKeyEvent) -> None:
        """Do what a key does at the one cursor Qt knows of."""
        key = event.key()
        # For `_keep_cursor_in_view`, which is told of it if the key moves
        # the cursor.
        self._moving_from = self.textCursor().position()
        try:
            if self._folds and key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                # Qt pages by stepping a cursor from line to line, through
                # the hidden ones too unless the cursor is one that passes
                # over them.
                cursor = self.textCursor()
                cursor.setVisualNavigation(True)
                self.setTextCursor(cursor)
            line_end = None if self.isReadOnly() else _line_end_move(event)
            if line_end is not None:
                self.moveCursor(*line_end)
            elif self.isReadOnly() or not _is_plain(event):
                super().keyPressEvent(event)
            elif key == Qt.Key.Key_Tab:
                self._indent_to_next_stop()
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._insert_indented_newline()
            else:
                super().keyPressEvent(event)
        finally:
            self._moving_from = None

    # Indentation

    def _indent_to_next_stop(self) -> None:
        cursor = self.textCursor()
        if self._indent == "\t":
            cursor.insertText("\t")
        else:
            width = len(self._indent)
            column = cursor.positionInBlock()
            cursor.insertText(" " * (width - column % width))

    def _insert_indented_newline(self) -> None:
        """Start a new line at the same indentation as the current one."""
        cursor = self.textCursor()
        before_cursor = cursor.block().text()[: cursor.positionInBlock()]
        indentation = re.match(r"[ \t]*", before_cursor).group()
        cursor.insertText("\n" + indentation)
        self.ensureCursorVisible()

    def _shift_selected_lines(self, indent: bool) -> None:
        """Indent or outdent every line the cursors are on, or that their
        selections touch, as one undo step."""
        document = self.document()
        # Outdenting takes off a tab, or as many spaces as lines are indented
        # by. In a file indented with tabs, that is as many as a tab shows as.
        width = INDENT_WIDTH if self._indent == "\t" else len(self._indent)
        with self._one_undo_step():
            for number in self._selected_lines():
                block = document.findBlockByNumber(number)
                line = QTextCursor(block)
                if indent:
                    if block.text().strip():  # Leave blank lines blank.
                        line.insertText(self._indent)
                else:
                    removable = re.match(rf"\t| {{1,{width}}}", block.text())
                    if removable:
                        end = block.position() + removable.end()
                        line.setPosition(end, _KEEP_ANCHOR)
                        line.removeSelectedText()

    # Comments

    def toggle_line_comment(self) -> bool:
        """Comment out every line the cursors are on, or that their
        selections touch, as one undo step. If all of them are comments
        already, they are made code again.

        Blank lines are left as they are, unless there are no others. Returns
        False if Pyde does not know how a comment is written in this file.
        """
        name = self.path.name if self.path else ""
        marks = comment_marks(name, self.toPlainText())
        if marks is None:
            return False
        if self.isReadOnly():
            return True
        before, after = marks
        document = self.document()
        lines = [document.findBlockByNumber(line) for line in self._selected_lines()]
        lines = [line for line in lines if line.text().strip()] or lines

        def is_comment(line: QTextBlock) -> bool:
            code = line.text().strip()
            return (
                len(code) >= len(before) + len(after)
                and code.startswith(before)
                and code.endswith(after)
            )

        def indent(line: QTextBlock) -> str:
            return line.text()[: len(line.text()) - len(line.text().lstrip())]

        uncomment = all(map(is_comment, lines))
        # The marks go in at the same column of every line: as far in as the
        # line that is indented least.
        column = len(os.path.commonprefix([indent(line) for line in lines]))
        with self._one_undo_step():
            for line in lines:
                # What comes after the code is dealt with first, and the
                # line read again, as the two marks may have one space
                # between them and nothing else.
                if uncomment and after:
                    code_end = len(line.text().rstrip())
                    spaced = line.text().endswith(" " + after, 0, code_end)
                    _remove(line, code_end - len(after) - spaced, code_end)
                if uncomment:
                    start = len(indent(line))
                    spaced = line.text().startswith(before + " ", start)
                    _remove(line, start, start + len(before) + spaced)
                    continue
                edit = QTextCursor(line)
                if after:
                    code_end = max(len(line.text().rstrip()), column)
                    edit.setPosition(
                        line.position() + utf16_length(line.text()[:code_end])
                    )
                    edit.insertText(" " + after)
                edit.setPosition(line.position() + column)
                edit.insertText(before + " ")
        return True

    @contextmanager
    def _one_undo_step(self) -> Iterator[None]:
        """Have the changes made to the text meanwhile be undone together.

        Qt notes where its cursor is as the step starts, and undoing the step
        puts the cursor back there, provided that the first change of the step
        is made somewhere else.

        The changes may leave a cursor in a line that is folded away, for
        whatever makes them to move from there. If it does not, it is to call
        `_reveal_cursors` afterward, as `_set_cursors` does.
        """
        cursor = self.textCursor()
        cursor.beginEditBlock()
        self._in_undo_step = True
        try:
            yield
        finally:
            cursor.endEditBlock()
            self._in_undo_step = False

    # Lines

    def move_lines_up(self) -> None:
        self._move_lines(down=False)

    def move_lines_down(self) -> None:
        self._move_lines(down=True)

    def _move_lines(self, down: bool) -> None:
        """Move every line the cursors are on, or that their selections touch,
        up or down by one line, as one undo step.

        Lines next to each other move together. What moves in the text is the
        one line in their way, which goes to their other side, so that the
        cursors stay in the lines they are in.
        """
        if self.isReadOnly():
            return
        document = self.document()
        cursors = self.cursors()
        spans = [self._line_span(cursor) for cursor in cursors]
        # The line and column of each cursor's two ends. Text put in right at
        # a cursor pushes it along, so they are put back by hand.
        places = [
            [self._place_of(end) for end in (cursor.anchor(), cursor.position())]
            for cursor in cursors
        ]
        moved: set[int] = set()
        edit = QTextCursor(document)
        with self._one_undo_step():
            for first, last in _runs(self._selected_lines()):
                in_the_way = document.findBlockByNumber(last + 1 if down else first - 1)
                if not in_the_way.isValid():
                    continue  # Already at that end of the file.
                text = in_the_way.text()
                # The change above the lines is made first, as it is never
                # right at the cursor; see `_one_undo_step`.
                if down:
                    edit.setPosition(self._position_at(first, 0))
                    edit.insertText(text + "\n")
                    edit.setPosition(self._position_at(last + 1, None))
                    edit.setPosition(self._position_at(last + 2, None), _KEEP_ANCHOR)
                    edit.removeSelectedText()
                else:
                    edit.setPosition(self._position_at(first - 1, 0))
                    edit.setPosition(self._position_at(first, 0), _KEEP_ANCHOR)
                    edit.removeSelectedText()
                    edit.setPosition(self._position_at(last - 1, None))
                    edit.insertText("\n" + text)
                moved.update(range(first, last + 1))
        step = 1 if down else -1
        for cursor, span, ends in zip(cursors, spans, places, strict=True):
            if span[0] in moved:
                anchor, position = (
                    self._position_at(line + step, column) for line, column in ends
                )
                cursor.setPosition(anchor)
                cursor.setPosition(position, _KEEP_ANCHOR)
        self._set_cursors(cursors)

    def _cut_lines(self) -> None:
        """Cut the whole of every line a cursor is on, as one undo step."""
        document = self.document()
        cursors = self.cursors()
        places = [self._place_of(cursor.position()) for cursor in cursors]
        numbers = sorted({line for line, _column in places})
        lines = [document.findBlockByNumber(number).text() for number in numbers]
        QGuiApplication.clipboard().setText("".join(f"{line}\n" for line in lines))
        edit = QTextCursor(document)
        with self._one_undo_step():
            # From the bottom up, so that the lines still to go keep their
            # numbers.
            for number in reversed(numbers):
                # A line goes with the line break before it, which keeps the
                # change clear of the cursor; see `_one_undo_step`. The first
                # line has only the one after it.
                if number:
                    edit.setPosition(self._position_at(number - 1, None))
                    edit.setPosition(self._position_at(number, None), _KEEP_ANCHOR)
                else:
                    edit.setPosition(0)
                    edit.setPosition(self._position_at(1, 0), _KEEP_ANCHOR)
                edit.removeSelectedText()
        # Each cursor goes to the line that took its line's place, as far
        # along it as it was along its own.
        last = document.blockCount() - 1
        for cursor, (line, column) in zip(cursors, places, strict=True):
            line = min(line - numbers.index(line), last)
            cursor.setPosition(self._position_at(line, column))
        self._set_cursors(cursors)

    def _line_span(self, cursor: QTextCursor) -> range:
        """The numbers of the lines a cursor is on, or that its selection
        touches."""
        document = self.document()
        first = document.findBlock(cursor.selectionStart())
        last = document.findBlock(cursor.selectionEnd())
        # A selection that ends at the very start of a line does not include it.
        if last != first and cursor.selectionEnd() == last.position():
            last = last.previous()
        return range(first.blockNumber(), last.blockNumber() + 1)

    def _selected_lines(self) -> list[int]:
        """The numbers of the lines that any cursor is on, or that any
        selection touches, in order."""
        spans = [self._line_span(cursor) for cursor in self.cursors()]
        return sorted({number for span in spans for number in span})

    def _place_of(self, position: int) -> tuple[int, int]:
        """The line and column of a position in the text."""
        block = self.document().findBlock(position)
        return block.blockNumber(), position - block.position()

    def _position_at(self, line: int, column: int | None) -> int:
        """The position in the text of a line and column. With no column it is
        the end of the line, and a line past the last is the end of the file."""
        block = self.document().findBlockByNumber(line)
        if not block.isValid():
            return self.document().characterCount() - 1
        end = block.length() - 1
        return block.position() + (end if column is None else min(column, end))

    # Multiple cursors

    def cursors(self) -> list[QTextCursor]:
        """Every cursor, starting with the one Qt knows of."""
        return [self.textCursor(), *self._extra_cursors]

    def clear_extra_cursors(self) -> None:
        """Go back to a single cursor: the one that blinks."""
        if self._extra_cursors:
            self._extra_cursors = []
            self._show_extra_cursors()

    def add_cursor_above(self) -> None:
        self._add_cursors(_MOVE.Up)

    def add_cursor_below(self) -> None:
        self._add_cursors(_MOVE.Down)

    def _add_cursors(self, direction: QTextCursor.MoveOperation) -> None:
        """Give every cursor another on the line above it, or the line below,
        as far along that line as it is along its own."""
        cursors = self.cursors()
        added = []
        for cursor in cursors:
            another = QTextCursor(cursor)
            another.clearSelection()
            if another.movePosition(direction):
                added.append(another)
        if added:
            # The one furthest that way is the one to keep in view.
            furthest = max if direction == _MOVE.Down else min
            lead = furthest(added, key=QTextCursor.position)
            self._set_cursors([*cursors, *added], lead)

    def add_cursors_to_line_ends(self) -> None:
        """Swap each selection for a cursor at the end of every line it
        touches."""
        cursors = self.cursors()
        if not any(cursor.hasSelection() for cursor in cursors):
            return
        ends = []
        for cursor in cursors:
            for number in self._line_span(cursor):
                end = QTextCursor(self.document())
                end.setPosition(self._position_at(number, None))
                ends.append(end)
        # The one kept in view is on the line the cursor was on, or as near to
        # it as there is one: a selection may stop short of its last line.
        line = cursors[0].blockNumber()
        lead = min(ends, key=lambda end: abs(end.blockNumber() - line))
        self._set_cursors(ends, lead)

    def select_next_occurrence(self) -> None:
        """Select the word at each cursor. Once the latest cursor has a
        selection, select as well the next place that the same text appears."""
        cursors = self.cursors()
        latest = cursors[0]
        if latest.hasSelection():
            found = self._next_occurrence(latest, cursors)
            if found is not None:
                self._set_cursors([found, *cursors])
            return
        for cursor in cursors:
            if not cursor.hasSelection():
                start, end = self._word_at(cursor.position())
                cursor.setPosition(start)
                cursor.setPosition(end, _KEEP_ANCHOR)
        self._set_cursors(cursors)

    def _next_occurrence(
        self, selection: QTextCursor, taken: list[QTextCursor]
    ) -> QTextCursor | None:
        """The next place after a selection that its text appears, going round
        to the top of the file, and passing over what is already selected.

        Capitals have to match. A selection that is a whole word matches only
        whole words, so that `id` is not found inside `width`.
        """
        document = self.document()
        text = selection.selectedText()
        match_case = QTextDocument.FindFlag.FindCaseSensitively
        start, end = selection.selectionStart(), selection.selectionEnd()
        whole_word = self._word_at(start) == (start, end)
        for search_from in (end, 0):
            found = document.find(text, search_from, match_case)
            while not found.isNull():
                start, end = found.selectionStart(), found.selectionEnd()
                free = all(
                    cursor.selectionEnd() <= start or end <= cursor.selectionStart()
                    for cursor in taken
                )
                if free and (not whole_word or self._word_at(start) == (start, end)):
                    return found
                found = document.find(text, end, match_case)
        return None

    def _word_at(self, position: int) -> tuple[int, int]:
        """Where the word that a position is in, or at either end of, starts
        and ends. Both are the position itself if it is at no word."""
        document = self.document()
        start = end = position
        while _is_word_character(document.characterAt(start - 1)):
            start -= 1
        while _is_word_character(document.characterAt(end)):
            end += 1
        return start, end

    def _set_cursors(
        self, cursors: list[QTextCursor], lead: QTextCursor | None = None
    ) -> None:
        """Make these the cursors. Those that meet become one.

        `lead` is the one of them to be the cursor Qt knows of, which blinks
        and is kept in view. Left out, it is the first.
        """
        if lead is None:
            lead = cursors[0]
        apart: list[QTextCursor] = []
        for cursor in sorted(cursors, key=QTextCursor.selectionStart):
            if apart and _meet(apart[-1], cursor):
                both = _spanning(apart[-1], cursor)
                if lead is cursor or lead is apart[-1]:
                    lead = both
                apart[-1] = both
            else:
                apart.append(cursor)
        self._extra_cursors = [cursor for cursor in apart if cursor is not lead]
        self.setTextCursor(lead)
        self._reveal_cursors()
        self._show_extra_cursors()

    def _show_extra_cursors(self) -> None:
        """Have the extra cursors drawn where they now are: their selections
        by Qt, and their carets by `paintEvent`."""
        palette = self.palette()
        highlight = QTextCharFormat()
        highlight.setBackground(palette.brush(QPalette.ColorRole.Highlight))
        highlight.setForeground(palette.brush(QPalette.ColorRole.HighlightedText))
        selections = []
        for cursor in self._extra_cursors:
            if cursor.hasSelection():
                selection = QTextEdit.ExtraSelection()
                selection.cursor = cursor
                selection.format = highlight
                selections.append(selection)
        self.setExtraSelections(selections)
        self.viewport().update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if not (self._extra_cursors or self._folds):
            return
        painter = QPainter(self.viewport())
        palette = self.palette()
        for cursor in self._extra_cursors:
            painter.fillRect(
                self.cursorRect(cursor), palette.color(QPalette.ColorRole.Text)
            )
        if self._folds:
            self._paint_fold_marks(painter)

    def _paint_fold_marks(self, painter: QPainter) -> None:
        """Draw three dots in a box after each line that has lines folded
        away under it, where the first of them would have started."""
        color = self.palette().color(QPalette.ColorRole.PlaceholderText)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        space = self.fontMetrics().horizontalAdvance(" ")
        end = QTextCursor(self.document())
        for block, _top, _bottom in self._lines_in_view():
            if not self._is_folded(block):
                continue
            end.setPosition(block.position() + block.length() - 1)
            line_end = QRectF(self.cursorRect(end))
            inset = line_end.height() / 6
            box = QRectF(
                line_end.right() + space,
                line_end.top() + inset,
                3 * space,
                line_end.height() - 2 * inset,
            )
            painter.setPen(color)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box, inset, inset)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            for dot in (-1, 0, 1):
                middle = box.center() + QPointF(dot * 0.8 * space, 0)
                painter.drawEllipse(middle, inset / 2, inset / 2)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
        elif event.modifiers() == Qt.KeyboardModifier.AltModifier:
            # Qt moves its cursor to the click, and a drag from there selects
            # with it. The cursor it had becomes one of the extra ones.
            others = self.cursors()
            super().mousePressEvent(event)
            self._set_cursors([self.textCursor(), *others])
        else:
            self.clear_extra_cursors()
            super().mousePressEvent(event)

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:
        """Type what was composed, such as an accented letter, at every
        cursor. Qt shows it being composed at its own cursor only."""
        text = event.commitString()
        if not (text and self._extra_cursors) or self.isReadOnly():
            super().inputMethodEvent(event)
            return
        with self._one_undo_step():
            for cursor in self._extra_cursors:
                if event.replacementLength():
                    # The text takes the place of some that is already there.
                    start = cursor.position() + event.replacementStart()
                    end = start + event.replacementLength()
                    cursor.setPosition(start)
                    cursor.setPosition(end, _KEEP_ANCHOR)
                cursor.insertText(text)
            self._hand_to_qt(self.textCursor())
            super().inputMethodEvent(event)
        self._set_cursors(self.cursors())

    def _press_at_every_cursor(self, event: QKeyEvent) -> None:
        """Do what a key does at each cursor, as one undo step.

        Qt works with one cursor, so each of the others takes its place for a
        moment.
        """

        def state(cursors: list[QTextCursor]) -> tuple:
            """All that a key may change: the text, and where the cursors are."""
            places = [(cursor.anchor(), cursor.position()) for cursor in cursors]
            return self.document().availableUndoSteps(), places

        before = state(self.cursors())
        lead = self.textCursor()
        put_view_back = self._note_view()
        others = []
        with self._one_undo_step():
            for cursor in self._extra_cursors:
                self._hand_to_qt(cursor)
                self._press(event)
                others.append(self.textCursor())
            # Qt scrolled to each cursor in passing. From where the view was,
            # it now moves only as far as the cursor to keep in view needs.
            self._update_scroll_range()
            put_view_back()
            self._hand_to_qt(lead)
            self._press(event)
        cursors = [self.textCursor(), *others]
        if state(cursors) == before:
            # A key that does nothing here, as shift does by itself, is not to
            # bring that cursor into view either.
            put_view_back()
        else:
            self._set_cursors(cursors)

    def _hand_to_qt(self, cursor: QTextCursor) -> None:
        """Make a cursor Qt's own, for Qt to do at it what a key does, part of
        the way through an undo step.

        Qt is told that lines have changed only when the step ends. Until
        then it goes by how it last laid them out, and to bring its cursor
        into view it looks the cursor up in its line's layout, which crashes
        if the line has since grown past where the cursor is. So Qt is kept
        from looking in a layout that a change has left behind.
        """
        self._update_scroll_range()
        document = self.document()
        first = document.findBlock(cursor.selectionStart())
        last = document.findBlock(cursor.selectionEnd())
        # Qt lays a line out afresh if it has no layout for it. An earlier
        # cursor's key may have changed the lines that this cursor is in.
        first.clearLayout()
        last.clearLayout()
        self.setTextCursor(cursor)
        # The key may leave the cursor in the line that its selection starts
        # in, by deleting the selection, or in the line above, as Backspace
        # does from the start of a line. Qt lays the first out just before
        # the key changes it, and the second too if it shows. So the top of
        # the line is put in view now, where Qt would bring it anyway, and Qt
        # then has no need to look. That is the line above if it shows only
        # in part, as a line that wraps can.
        above = first.previous()
        top = above if above == self.firstVisibleBlock() else first
        bar = self.verticalScrollBar()
        bar.setValue(min(bar.value(), top.firstLineNumber()))
        # Out of view, the line above is not laid out until the key is done.
        above.clearLayout()

    def _update_scroll_range(self) -> None:
        """Have Qt work out again how far there is to scroll, part of the way
        through an undo step. It is not told until the step ends that there
        are more lines or fewer, and scrolling to a line past the last there
        now is takes it all but forever."""
        layout = self.document().documentLayout()
        layout.documentSizeChanged.emit(layout.documentSize())

    def _undo_or_redo(self, event: QKeyEvent) -> None:
        """Undo or redo, keeping every cursor.

        Qt puts its cursor where the text changed, which for a change made at
        several cursors is at one of the others. Each cursor has followed the
        text it was in, so they are left where that has taken them.
        """
        lead = self.textCursor()
        put_view_back = self._note_view()
        super().keyPressEvent(event)
        put_view_back()
        self._set_cursors([lead, *self._extra_cursors])

    def _note_view(self) -> Callable[[], None]:
        """Note where the view is scrolled to, and return what puts it back."""
        bars = (self.horizontalScrollBar(), self.verticalScrollBar())
        values = [bar.value() for bar in bars]

        def put_back() -> None:
            for bar, value in zip(bars, values, strict=True):
                bar.setValue(value)

        return put_back

    # The clipboard, with several cursors

    def _copy_selections(self) -> None:
        """Copy what each cursor has selected, as a line each, from the top of
        the file down."""
        cursors = sorted(self.cursors(), key=QTextCursor.selectionStart)
        selected = [
            cursor.selectedText().replace(PARAGRAPH_SEPARATOR, "\n")
            for cursor in cursors
            if cursor.hasSelection()
        ]
        if selected:
            QGuiApplication.clipboard().setText("\n".join(selected))

    def _cut_selections(self) -> None:
        """Cut what each cursor has selected, as one undo step."""
        self._copy_selections()
        cursors = self.cursors()
        with self._one_undo_step():
            for cursor in cursors:
                cursor.removeSelectedText()
        self._set_cursors(cursors)

    def _paste(self, event: QKeyEvent) -> None:
        """Paste at every cursor, as one undo step.

        Text of as many lines as there are cursors, which is what copying
        from them gives, is shared out: a line to each, from the top of the
        file down. Anything else is pasted whole at each.
        """
        lines = QGuiApplication.clipboard().text().splitlines()
        cursors = self.cursors()
        if len(lines) != len(cursors):
            self._press_at_every_cursor(event)
            return
        in_order = sorted(cursors, key=QTextCursor.selectionStart)
        with self._one_undo_step():
            for cursor, line in zip(in_order, lines, strict=True):
                cursor.insertText(line)
        self._set_cursors(cursors)
