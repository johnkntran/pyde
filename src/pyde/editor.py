"""The text editing widget: one per open file."""

import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QMimeData, QObject, QRect, QSize, Qt, Signal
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
    QResizeEvent,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit, QWidget

from pyde.highlighter import SyntaxHighlighter, lexer_for, utf16_length

INDENT_WIDTH = 4
FONT_SIZE = 13
# Space between the line numbers and the edges of their gutter.
GUTTER_PADDING = 8

# Qt puts this character, not "\n", between the lines of a multi-line selection.
PARAGRAPH_SEPARATOR = "\u2029"

_KEEP_ANCHOR = QTextCursor.MoveMode.KeepAnchor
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


def dropped_paths(data: QMimeData) -> list[Path]:
    """The files and folders among what is being dragged, or was dropped."""
    return [Path(url.toLocalFile()) for url in data.urls() if url.isLocalFile()]


def _is_plain(event: QKeyEvent) -> bool:
    """Whether a key was pressed on its own, with no modifier held."""
    return event.modifiers() in (
        Qt.KeyboardModifier.NoModifier,
        Qt.KeyboardModifier.KeypadModifier,
    )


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


class CodeEditor(QPlainTextEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # The file this editor holds; None until a new file is first saved.
        self.path: Path | None = None
        # How the file on disk ends its lines and indents, so that saving and
        # typing keep to the file's own style.
        self._newline = "\n"
        self._indent = " " * INDENT_WIDTH
        # Colors the text; None while the file's language is unknown.
        self._highlighter: SyntaxHighlighter | None = None
        # The cursors there are besides the one Qt gives a text widget. That
        # one is the last to have been placed: it blinks, and is kept in view.
        self._extra_cursors: list[QTextCursor] = []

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

    @property
    def title(self) -> str:
        return self.path.name if self.path else "Untitled"

    def load(self, path: Path) -> None:
        """Replace the contents with a file's text.

        Raises OSError if the file cannot be read, and UnicodeDecodeError if it
        is not UTF-8 text.
        """
        text = self._read(path)
        self.clear_extra_cursors()
        self.setPlainText(text)
        self.path = path
        self._highlight_for_path()

    def reload(self) -> None:
        """Show the file's text as it now is, after something else changed it.

        Only the part that differs is replaced, so that the view and the
        cursors stay where they are, and undo still works. Raises as `load`
        does.
        """
        old, new = self.toPlainText(), self._read(self.path)
        # How much the two have in common at the start, and after that at
        # the end.
        start = len(os.path.commonprefix([old, new]))
        end = len(os.path.commonprefix([old[start:][::-1], new[start:][::-1]]))
        cursor = QTextCursor(self.document())
        cursor.setPosition(utf16_length(old[:start]))
        cursor.setPosition(utf16_length(old[: len(old) - end]), _KEEP_ANCHOR)
        cursor.insertText(new[start : len(new) - end])
        self.document().setModified(False)

    def _read(self, path: Path) -> str:
        """A file's text, with every line ending as Qt has them. How the file
        ends its lines and indents is noted, for typing and saving."""
        # newline="" keeps the file's line endings, so they can be detected.
        with open(path, encoding="utf-8", newline="") as file:
            text = file.read()
        self._newline = "\r\n" if "\r\n" in text else "\n"
        uses_tabs = re.search(r"^\t", text, re.MULTILINE)
        self._indent = "\t" if uses_tabs else " " * INDENT_WIDTH
        return text.replace("\r\n", "\n")

    def save(self, path: Path | None = None) -> None:
        """Write the contents to the file, or to a new path. Raises OSError."""
        path = path or self.path
        text = self.toPlainText().replace("\n", self._newline)
        with open(path, "w", encoding="utf-8", newline="") as file:
            file.write(text)
        renamed = path != self.path
        self.path = path
        self.document().setModified(False)
        if renamed:
            self._highlight_for_path()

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
        return 2 * GUTTER_PADDING + digits * self.fontMetrics().horizontalAdvance("9")

    def paint_line_numbers(self, event: QPaintEvent) -> None:
        painter = QPainter(self._line_numbers)
        palette = self.palette()
        painter.fillRect(event.rect(), palette.color(QPalette.ColorRole.Window))
        painter.setPen(palette.color(QPalette.ColorRole.PlaceholderText))
        painter.setFont(self.font())

        width = self._line_numbers.width() - GUTTER_PADDING
        line_height = self.fontMetrics().height()
        block = self.firstVisibleBlock()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        while block.isValid() and top <= event.rect().bottom():
            bottom = top + self.blockBoundingRect(block).height()
            if block.isVisible() and bottom >= event.rect().top():
                # A line that wraps is numbered on its first row only. The
                # gutter is left blank beside the rows it carries on along.
                number = str(block.blockNumber() + 1)
                painter.drawText(
                    0,
                    round(top),
                    width,
                    line_height,
                    Qt.AlignmentFlag.AlignRight,
                    number,
                )
            block, top = block.next(), bottom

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
        if self.isReadOnly() or not _is_plain(event):
            super().keyPressEvent(event)
        elif key == Qt.Key.Key_Tab:
            self._indent_to_next_stop()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._insert_indented_newline()
        else:
            super().keyPressEvent(event)

    # Indentation

    def _indent_to_next_stop(self) -> None:
        cursor = self.textCursor()
        if self._indent == "\t":
            cursor.insertText("\t")
        else:
            column = cursor.positionInBlock()
            cursor.insertText(" " * (INDENT_WIDTH - column % INDENT_WIDTH))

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
        with self._one_undo_step():
            for number in self._selected_lines():
                block = document.findBlockByNumber(number)
                line = QTextCursor(block)
                if indent:
                    if block.text().strip():  # Leave blank lines blank.
                        line.insertText(self._indent)
                else:
                    removable = re.match(rf"\t| {{1,{INDENT_WIDTH}}}", block.text())
                    if removable:
                        end = block.position() + removable.end()
                        line.setPosition(end, _KEEP_ANCHOR)
                        line.removeSelectedText()

    @contextmanager
    def _one_undo_step(self) -> Iterator[None]:
        """Have the changes made to the text meanwhile be undone together.

        Qt notes where its cursor is as the step starts, and undoing the step
        puts the cursor back there, provided that the first change of the step
        is made somewhere else.
        """
        cursor = self.textCursor()
        cursor.beginEditBlock()
        try:
            yield
        finally:
            cursor.endEditBlock()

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
        if self._extra_cursors:
            painter = QPainter(self.viewport())
            color = self.palette().color(QPalette.ColorRole.Text)
            for cursor in self._extra_cursors:
                painter.fillRect(self.cursorRect(cursor), color)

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
