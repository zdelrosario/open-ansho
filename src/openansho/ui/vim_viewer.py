from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit

from openansho.ui.highlight_paint import paint_diagonal_stripes
from openansho.ui.overscroll import Overscroll
from openansho.ui.vim_keys import VimTextNavigation

STRIPE_WIDTH_IN_CHARS = 2

CONFLICT_OUTLINE_COLOR = QColor("red")
CONFLICT_OUTLINE_WIDTH = 2


@dataclass(frozen=True)
class CodeHighlight:
    """One coded span to paint, plus its vertical band among selected users.

    `band_index`/`band_count` divide the highlighted line height into
    `band_count` equal horizontal stripes and pick stripe `band_index`
    (0 = top), so segments from different users stack instead of
    overlapping when more than one user is selected.

    `outlined` marks a segment that overlaps another selected segment
    coded with a different code, so its band gets a red border.

    `stripe_colors`, when set (2+ entries), means multiple codes share this
    exact span; the band is painted as alternating diagonal stripes cycling
    through every color instead of a solid fill of `color`.
    """

    start: int
    end: int
    color: QColor
    band_index: int
    band_count: int
    outlined: bool = False
    stripe_colors: tuple[QColor, ...] | None = None


class VimTextViewer(VimTextNavigation, QPlainTextEdit):
    """A read-only text viewer navigable with vim-style keybindings.

    The keybindings themselves — the modes, the motions and the search —
    live in `vim_keys.VimTextNavigation`, shared with the PDF pane. What is
    here is everything that depends on this being a plain-text widget: the
    viewport-relative motions (H/L/M, zz/zt/zb, Ctrl+E/Ctrl+Y) measured in
    document blocks, the painting of coded spans and of the block cursor,
    and insert mode.

    It disables the native blinking cursor (`setCursorWidth(0)`) and renders
    its own block-cursor highlight as an `ExtraSelection`, layered alongside
    the per-code highlight selections from `MainWindow` — except in insert
    mode, which swaps back to a real blinking I-beam and makes the widget
    writable. Every edit made while in insert mode is reported via
    `contentEdited` (position, charsRemoved, charsAdded) so a listener can
    shift or truncate coded segments' offsets to match; programmatic content
    changes (`setPlainText`/`clear`/`replace_text`) are not reported, since
    those aren't edits to reconcile offsets against.
    """

    modeChanged = Signal(str)
    searchTextChanged = Signal(str)
    searchMatchChanged = Signal(int, int)  # 1-based match index, match total
    contentEdited = Signal(int, int, int)  # position, charsRemoved, charsAdded

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setCursorWidth(0)  # we render our own block cursor instead

        self._init_vim_state()
        self._overscroll = Overscroll(self.verticalScrollBar())
        self._code_highlights: list[CodeHighlight] = []
        self._suspend_edit_tracking = False

        self.set_theme(dark_mode=False)

        self.cursorPositionChanged.connect(self._refresh_extra_selections)
        self.document().contentsChange.connect(self._on_contents_change)
        self._refresh_extra_selections()

    def setPlainText(self, text: str) -> None:
        """Load `text` without reporting it through `contentEdited`.

        Used to load a different document's content, which isn't an edit
        that existing segment offsets need to be reconciled against.
        """
        self._suspend_edit_tracking = True
        try:
            super().setPlainText(text)
        finally:
            self._suspend_edit_tracking = False

    def clear(self) -> None:
        self._suspend_edit_tracking = True
        try:
            super().clear()
        finally:
            self._suspend_edit_tracking = False

    def replace_text(self, position: int, length: int, text: str) -> None:
        """Splice `text` in over `length` characters at `position`.

        Not reported through `contentEdited`, unlike a user's insert-mode
        edit: this is for edits the caller is reconciling the database
        against itself with offsets it already knows (the PDF region
        markers in `MainWindow.create_region`/`delete_region`). Editing in
        place rather than reloading the whole document keeps the viewer's
        scroll position.
        """
        cursor = QTextCursor(self.document())
        cursor.setPosition(position)
        if length:
            cursor.setPosition(position + length, QTextCursor.KeepAnchor)
        self._suspend_edit_tracking = True
        try:
            cursor.insertText(text)  # replaces the selection, if any
        finally:
            self._suspend_edit_tracking = False


    def _on_insert_mode_changed(self, entering: bool) -> None:
        """Swap the hand-rolled block cursor for a real one, and allow editing."""
        self.setReadOnly(not entering)
        self.setCursorWidth(1 if entering else 0)
        self._refresh_extra_selections()

    def _on_contents_change(self, position: int, chars_removed: int, chars_added: int) -> None:
        if self._suspend_edit_tracking:
            return
        self.contentEdited.emit(position, chars_removed, chars_added)

    def set_theme(self, dark_mode: bool) -> None:
        """Set the block cursor colors for the given theme.

        Should read as inverted relative to the surrounding pane, so the
        cursor stays visible against either a black (dark mode) or white
        (light mode) background.

        Visual-mode selection color is set via QSS (`selection-background-color`/
        `selection-color` on #viewerPane in main_window.py), not QPalette here:
        a QPalette::Highlight set before the widget's first show gets silently
        discarded by the stylesheet's first polish pass, which otherwise
        defaults the native selection to the same colors as ordinary text —
        making visual-mode selections invisible.
        """
        if dark_mode:
            self._cursor_bg = QColor(255, 255, 255)
            self._cursor_fg = QColor(0, 0, 0)
        else:
            self._cursor_bg = QColor(0, 0, 0)
            self._cursor_fg = QColor(255, 255, 255)

        self._refresh_extra_selections()

    def set_code_highlights(self, highlights: list[CodeHighlight]) -> None:
        self._code_highlights = list(highlights)
        self.viewport().update()

    def _visible_lines(self) -> list[tuple[int, float, float]]:
        """Each display line wholly inside the viewport, as `(start, top, bottom)`.

        A display line is a line as wrapped on screen, not a paragraph, so a
        long wrapped paragraph contributes each of its lines. A line cut off
        by either edge is left out, since putting the cursor there would
        scroll the pane — unless nothing fits wholly, when the partly
        visible lines are better than none.
        """
        height = self.viewport().height()
        offset = self.contentOffset()
        whole, partial = [], []
        block = self.firstVisibleBlock()
        while block.isValid():
            geometry = self.blockBoundingGeometry(block).translated(offset)
            if geometry.top() >= height:
                break
            if block.isVisible():
                layout = block.layout()
                for index in range(layout.lineCount()):
                    line = layout.lineAt(index)
                    top = geometry.top() + line.y()
                    bottom = top + line.height()
                    if bottom <= 0 or top >= height:
                        continue
                    entry = (block.position() + line.textStart(), top, bottom)
                    (whole if top >= 0 and bottom <= height else partial).append(entry)
            block = block.next()
        return whole or partial

    
    def _cursor_rect(self, position: int | None = None) -> QRectF:
        """Viewport rectangle of the character at `position` (the cursor's by default)."""
        if position is None:
            return QRectF(self.cursorRect())
        cursor = QTextCursor(self.document())
        cursor.setPosition(position)
        return QRectF(self.cursorRect(cursor))

    def _position_at(self, point: QPointF) -> int | None:
        """Position of the character under viewport `point`."""
        return self.cursorForPosition(point.toPoint()).position()

    def _cursor_display_line(self) -> int:
        """The scrollbar value that puts the cursor's display line at the top.

        The scrollbar counts display lines (a wrapped paragraph is several),
        not blocks, so this is the block's first line number plus the
        cursor's line within the block.
        """
        cursor = self.textCursor()
        block = cursor.block()
        line = block.layout().lineForTextPosition(cursor.position() - block.position())
        return block.firstLineNumber() + max(line.lineNumber(), 0)

    def _scroll_current_line_to_top(self) -> None:
        """Handle zt: scroll the viewport so the cursor's line is at the top, without moving the cursor."""
        scrollbar = self.verticalScrollBar()
        # Scrolling lays out blocks that come into view, which can change the
        # line count above the cursor (blocks never shown count as one line),
        # so settle on a value that still holds once the layout catches up.
        # One of the last few lines needs room past the end of the document.
        for _ in range(3):
            target = self._cursor_display_line()
            if scrollbar.value() == target:
                break
            self._overscroll.allow(target)
            scrollbar.setValue(target)

    def _scroll_current_line_to_bottom(self) -> None:
        """Handle zb: scroll the viewport so the cursor's line is at the bottom, without moving the cursor."""
        self._scroll_current_line_to_top()
        scrollbar = self.verticalScrollBar()
        height = self.viewport().height()
        line_height = max(self.fontMetrics().lineSpacing(), 1)
        # Each scrollbar step is one display line; lines above that were never
        # shown may turn out taller once laid out, so nudge until it fits.
        scrollbar.setValue(scrollbar.value() - int((height - self.cursorRect().bottom()) // line_height))
        for _ in range(50):
            if self.cursorRect().bottom() > height and scrollbar.value() < scrollbar.maximum():
                scrollbar.setValue(scrollbar.value() + 1)
            elif (
                self.cursorRect().bottom() + line_height <= height
                and scrollbar.value() > 0
                and self.cursorRect().top() > 0
            ):
                scrollbar.setValue(scrollbar.value() - 1)
                if self.cursorRect().bottom() > height:
                    scrollbar.setValue(scrollbar.value() + 1)
                    break
            else:
                break

    def center_range(self, start: int, end: int) -> None:
        """Scroll so the span [start, end) sits in the vertical middle of the pane.

        A span taller than the pane goes to the top instead, so its start
        stays in sight. The scrollbar counts lines rather than pixels, so the
        span lands on the nearest line to the middle.
        """
        start_cursor = QTextCursor(self.document())
        start_cursor.setPosition(start)
        end_cursor = QTextCursor(self.document())
        end_cursor.setPosition(max(end, start))
        # Measure from the span's first line at the top: QPlainTextEdit only
        # measures a short way above the viewport, and wrongly beyond that.
        block = start_cursor.block()
        line = block.layout().lineForTextPosition(start - block.position())
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(block.firstLineNumber() + max(line.lineNumber(), 0))
        top = self.cursorRect(start_cursor).top()
        bottom = self.cursorRect(end_cursor).bottom()
        height = self.viewport().height()
        if bottom - top > height:
            shift = top
        else:
            shift = (top + bottom) / 2 - height / 2
        line_height = max(self.fontMetrics().lineSpacing(), 1)
        scrollbar.setValue(scrollbar.value() + round(shift / line_height))

    def _scroll_viewport_lines(self, delta: int) -> None:
        """Handle Ctrl+E/Ctrl+Y: scroll the viewport by one line without moving the cursor."""
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(scrollbar.value() + delta)

    

    def paintEvent(self, event) -> None:
        painter = QPainter(self.viewport())
        for highlight in self._code_highlights:
            self._paint_code_highlight(painter, highlight)
        painter.end()
        super().paintEvent(event)

    def _paint_code_highlight(self, painter: QPainter, highlight: CodeHighlight) -> None:
        for rect in self._line_rects_for_range(highlight.start, highlight.end):
            band_height = rect.height() / highlight.band_count
            band_top = rect.top() + highlight.band_index * band_height
            band_rect = QRectF(rect.left(), band_top, rect.width(), band_height)

            if highlight.stripe_colors:
                self._paint_diagonal_stripes(painter, band_rect, highlight.stripe_colors)
            else:
                painter.fillRect(band_rect, highlight.color)
            if highlight.outlined:
                # Outline the full coded-text rect (not the smaller per-user
                # band) so the border marks the original text, not just this
                # user's stripe of it.
                pen = QPen(CONFLICT_OUTLINE_COLOR)
                pen.setWidth(CONFLICT_OUTLINE_WIDTH)
                painter.setPen(pen)
                painter.drawRect(rect)
                painter.setPen(Qt.NoPen)

    def _paint_diagonal_stripes(
        self, painter: QPainter, rect: QRectF, colors: tuple[QColor, ...]
    ) -> None:
        """Stripe `rect` through `colors`, each stripe roughly two characters wide."""
        paint_diagonal_stripes(
            painter,
            rect,
            colors,
            self.fontMetrics().averageCharWidth() * STRIPE_WIDTH_IN_CHARS,
        )

    def _line_rects_for_range(self, start: int, end: int) -> list[QRect]:
        """Viewport rects covering [start, end), one per visual line it spans.

        Mirrors what a full-height ExtraSelection would cover, so callers
        can subdivide each line's rect into per-user bands. Uses
        `cursorRect()` (viewport coordinates) rather than QTextLayout
        internals so soft-wrapped lines are handled the same as hard
        paragraph breaks.
        """
        if end <= start:
            return []

        doc = self.document()
        rects = []
        pos = start
        while pos < end:
            line_end_cursor = QTextCursor(doc)
            line_end_cursor.setPosition(pos)
            line_end_cursor.movePosition(QTextCursor.EndOfLine)
            hit_block_end = line_end_cursor.atBlockEnd()
            line_end_pos = min(line_end_cursor.position(), end)

            left_cursor = QTextCursor(doc)
            left_cursor.setPosition(pos)
            right_cursor = QTextCursor(doc)
            right_cursor.setPosition(line_end_pos)

            left_rect = self.cursorRect(left_cursor)
            right_rect = self.cursorRect(right_cursor)
            left = min(left_rect.left(), right_rect.left())
            right = max(left_rect.left(), right_rect.left())
            if right <= left:
                right = left + 1
            rects.append(QRect(left, left_rect.top(), right - left, left_rect.height()))

            if line_end_pos >= end:
                break
            next_pos = line_end_pos + 1 if hit_block_end else line_end_pos
            pos = next_pos if next_pos > pos else pos + 1
        return rects

    def _refresh_extra_selections(self) -> None:
        if self.mode == self.INSERT:
            # A normal blinking cursor is visible instead; no block to highlight.
            super().setExtraSelections([])
            return
        super().setExtraSelections([self._cursor_highlight_selection()])

    def _cursor_highlight_selection(self) -> QTextEdit.ExtraSelection:
        text_cursor = self.textCursor()
        block_cursor = QTextCursor(text_cursor)
        block_cursor.clearSelection()
        if text_cursor.hasSelection() and text_cursor.position() == text_cursor.selectionEnd():
            # A selection extended rightward ends just before the cursor, so
            # the character ahead of it is not part of what would be coded;
            # sit on the last selected character so the highlight shows the
            # selection exactly.
            block_cursor.movePosition(QTextCursor.PreviousCharacter, QTextCursor.KeepAnchor)
        elif block_cursor.atEnd():
            # No character to highlight ahead of the cursor; fall back to the
            # character behind it so the block cursor stays visible at the
            # very end of the document instead of disappearing.
            if not block_cursor.atStart():
                block_cursor.movePosition(QTextCursor.PreviousCharacter, QTextCursor.KeepAnchor)
        else:
            block_cursor.movePosition(QTextCursor.NextCharacter, QTextCursor.KeepAnchor)

        fmt = QTextCharFormat()
        fmt.setBackground(self._cursor_bg)
        fmt.setForeground(self._cursor_fg)

        selection = QTextEdit.ExtraSelection()
        selection.cursor = block_cursor
        selection.format = fmt
        return selection
