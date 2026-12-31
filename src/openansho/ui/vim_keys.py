"""The vim keybindings, shared by the two panes that have a text cursor.

`VimTextViewer` (plain text) and `PdfViewer` (a PDF's pages) are different
widgets drawing different things, but a cursor behaves identically in both —
so the motions, the modes and the search live here, once, and each pane
supplies only the parts that depend on what it is showing.

A host must be a QWidget that provides:

- `textCursor()` / `setTextCursor(cursor)` / `toPlainText()` / `document()`,
  with QPlainTextEdit's meaning. A pane that isn't a text widget can back
  these with a QTextDocument of its own, as `PdfViewer` does.
- `ensureCursorVisible()` and `centerCursor()`.
- `_visible_lines()` (each fully visible display line as
  `(start position, top, bottom)` in viewport pixels), `_scroll_current_line_to_top()`,
  `_scroll_current_line_to_bottom()` and `_scroll_viewport_lines(delta)` —
  the motions whose meaning depends on how the pane lays its content out.
- `_cursor_rect(position=None)` (the viewport rectangle of the character at
  `position`, the cursor's by default) and `_position_at(point)` (the
  position of the character under a viewport point, or None) — what keeps
  the cursor on screen as Ctrl+E/Ctrl+Y scroll it away.
- `modeChanged`, `searchTextChanged` and `searchMatchChanged` signals. They are declared on each
  host rather than here because PySide only registers a Signal declared on a
  QObject subclass.
- `_on_insert_mode_changed(entering)`, called when the mode changes, for
  whatever the pane has to switch over (the text pane swaps its block cursor
  for a real one). Panes that set `supports_insert_mode = False`, as
  `PdfViewer` does, never see it: a PDF's text is a rendering of the page, so
  editing it would make the two disagree.

`_init_vim_state()` must be called from the host's `__init__`.
"""

from __future__ import annotations

import re

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QGuiApplication, QTextCursor

from openansho import text_offsets


class VimTextNavigation:
    """Vim-style modes, motions and search for a widget with a text cursor."""

    NORMAL = "normal"
    VISUAL = "visual"
    SEARCH = "search"
    INSERT = "insert"

    # Hosts that render something other than the text itself turn this off:
    # see the module docstring.
    supports_insert_mode = True

    # Keyed by key code (not text) so Shift-based case doesn't matter here;
    # shifted letters (W/B/E, G) are disambiguated via the Shift modifier.
    #
    # j/k and 0/$ are deliberately *not* here: Qt's QTextCursor.Down/Up and
    # Start/EndOfLine move by visual (soft-wrapped) line, but vim's plain
    # j/k/0/$ move by logical line regardless of wrapping (that's what
    # gj/gk are for in real vim) — see _move_down_line/_move_up_line/
    # _move_to_line_start/_move_to_line_end. Using the visual-line ops here
    # made these motions' behavior depend on widget width and font metrics,
    # which differed enough across platforms to flip test outcomes in CI.
    _MOTION_KEYS = {
        Qt.Key_Left: QTextCursor.Left,  # alias, doesn't conflict with code-cycling (Up/Down only)
        Qt.Key_Right: QTextCursor.Right,
    }

    def _init_vim_state(self) -> None:
        self.mode = self.NORMAL
        self._pending_g = False
        self._pending_z = False
        self._pending_find: int | None = None
        self._search_pattern = ""
        self._search_buffer = ""
        self._search_origin = 0

    @property
    def awaiting_find_char(self) -> bool:
        """True right after f/F, while the next keypress is still owed as its target char."""
        return self._pending_find is not None

    def exit_visual_mode(self, onto_last_selected: bool = False) -> None:
        """Leave visual mode, dropping the selection.

        By default the cursor stays where it is. With `onto_last_selected`
        (what Esc and `v` pass), a selection extended rightward instead
        leaves the cursor on its last character: such a selection ends just
        before the cursor, and the block cursor is drawn on that last
        character (an `f` target, say). Landing there, as vim does, means a
        fresh `v` starts from the character the user saw the cursor on,
        rather than silently from the one after it.
        """
        if self.mode != self.VISUAL:
            return
        self.mode = self.NORMAL
        cursor = self.textCursor()
        rightward = cursor.hasSelection() and cursor.position() == cursor.selectionEnd()
        cursor.clearSelection()
        if onto_last_selected and rightward:
            cursor.movePosition(QTextCursor.PreviousCharacter)  # a whole emoji
        self.setTextCursor(cursor)
        self.modeChanged.emit(self.mode)

    def select_range(self, start: int, end: int) -> None:
        """Select [start, end) and enter visual mode.

        Leaves the pane exactly as if the user had made the selection with
        `v`, so the ordinary coding shortcuts (Enter, the code filter, the
        Apply button) act on it.
        """
        self._enter_visual_mode()
        cursor = self.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def yank_selection(self) -> None:
        """Copy the visual selection to the clipboard and return to normal
        mode with the cursor at the selection's start, as vim's `y` does.

        The text is sliced from `toPlainText()` rather than taken from
        `QTextCursor.selectedText()`, which would hand back U+2029 paragraph
        separators where the document has newlines.
        """
        if self.mode != self.VISUAL:
            return
        cursor = self.textCursor()
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        QGuiApplication.clipboard().setText(self.toPlainText()[start:end])
        self.exit_visual_mode()
        cursor = self.textCursor()
        cursor.setPosition(start)
        self.setTextCursor(cursor)

    def enter_insert_mode(self) -> None:
        if self.mode == self.INSERT or not self.supports_insert_mode:
            return
        if self.mode == self.SEARCH:
            self._cancel_search()
        self.mode = self.INSERT
        self._on_insert_mode_changed(True)
        self.modeChanged.emit(self.mode)

    def exit_insert_mode(self) -> None:
        if self.mode != self.INSERT:
            return
        self.mode = self.NORMAL
        self._on_insert_mode_changed(False)
        self.modeChanged.emit(self.mode)

    def _on_insert_mode_changed(self, entering: bool) -> None:
        """Hook: whatever the pane has to switch when insert mode toggles."""

    def keyPressEvent(self, event) -> None:
        if self.mode == self.SEARCH:
            self._handle_search_key(event)
            return

        if self.mode == self.INSERT:
            if event.key() == Qt.Key_Escape:
                self.exit_insert_mode()
                event.accept()
                return
            super().keyPressEvent(event)
            return

        key = event.key()
        text = event.text()
        shift = bool(event.modifiers() & Qt.ShiftModifier)

        if self._pending_find is not None:
            if key in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta):
                # A bare modifier press (e.g. Shift held down before "W" arrives)
                # is delivered as its own keypress first; it must not consume
                # the pending f/F state before the actual target character.
                event.accept()
                return
            direction = self._pending_find
            self._pending_find = None
            if key != Qt.Key_Escape and text:
                self._find_char(text, direction)
            event.accept()
            return

        if key == Qt.Key_Escape:
            self._pending_g = False
            self._pending_z = False
            self.exit_visual_mode(onto_last_selected=True)
            event.accept()
            return

        if key == Qt.Key_V:
            self._pending_g = False
            self._pending_z = False
            if shift:
                self._select_current_line()
            else:
                self._toggle_visual_mode()
            event.accept()
            return

        if key == Qt.Key_I:
            if self.mode == self.NORMAL:
                self._pending_g = False
                self._pending_z = False
                self.enter_insert_mode()
            event.accept()
            return

        if key == Qt.Key_G:
            self._pending_z = False
            if shift:
                self._pending_g = False
                self._move_to_document_end()
            elif self._pending_g:
                self._pending_g = False
                self._move_to_document_start()
            else:
                self._pending_g = True
            event.accept()
            return

        if key == Qt.Key_Z and not shift:
            self._pending_g = False
            if self._pending_z:
                self._pending_z = False
                self.centerCursor()
            else:
                self._pending_z = True
            event.accept()
            return

        if self._pending_z and key in (Qt.Key_T, Qt.Key_B) and not shift:
            self._pending_z = False
            if key == Qt.Key_T:
                self._scroll_current_line_to_top()
            else:
                self._scroll_current_line_to_bottom()
            event.accept()
            return

        self._pending_g = False
        self._pending_z = False

        # On macOS Qt reports the physical Ctrl key as MetaModifier (and Cmd as
        # ControlModifier), so accept either, or Ctrl+E would fall through to
        # the plain `e` motion and move the cursor instead of scrolling.
        control = bool(event.modifiers() & (Qt.ControlModifier | Qt.MetaModifier))

        if key == Qt.Key_E and control:
            self._scroll_viewport_lines(1)
            self._keep_cursor_in_viewport()
            event.accept()
            return

        if key == Qt.Key_Y and control:
            self._scroll_viewport_lines(-1)
            self._keep_cursor_in_viewport()
            event.accept()
            return

        if key == Qt.Key_Y and not shift:
            if self.mode == self.VISUAL:
                self.yank_selection()
            event.accept()
            return

        if key == Qt.Key_H:
            if shift:
                self._jump_to_first_visible_line()
            else:
                self._move(QTextCursor.Left)
            event.accept()
            return

        if key == Qt.Key_L:
            if shift:
                self._jump_to_last_visible_line()
            else:
                self._move(QTextCursor.Right)
            event.accept()
            return

        if key == Qt.Key_M and shift:
            self._jump_to_middle_visible_line()
            event.accept()
            return

        if key == Qt.Key_E:
            self._move_to_word_end(self._is_big_word_char if shift else self._is_word_char)
            event.accept()
            return

        if key == Qt.Key_W:
            if shift:
                self._move_to_next_word_start(self._is_big_word_char)
            else:
                self._move(QTextCursor.NextWord)
            event.accept()
            return

        if key == Qt.Key_B:
            if shift:
                self._move_to_previous_word_start(self._is_big_word_char)
            else:
                self._move(QTextCursor.PreviousWord)
            event.accept()
            return

        if key == Qt.Key_Slash:
            self._enter_search_mode()
            event.accept()
            return

        if key == Qt.Key_N:
            self._jump_to_search_match(-1 if shift else 1)
            event.accept()
            return

        if key == Qt.Key_F:
            self._pending_find = -1 if shift else 1
            event.accept()
            return

        if key == Qt.Key_J:
            self._move_down_line()
            event.accept()
            return

        if key == Qt.Key_K:
            self._move_up_line()
            event.accept()
            return

        if key == Qt.Key_Dollar:
            self._move_to_line_end()
            event.accept()
            return

        if text == "0":
            self._move_to_line_start()
            event.accept()
            return

        operation = self._MOTION_KEYS.get(key)
        if operation is not None:
            self._move(operation)
            event.accept()
            return

        event.ignore()

    def _toggle_visual_mode(self) -> None:
        if self.mode == self.VISUAL:
            self.exit_visual_mode(onto_last_selected=True)
        else:
            self._enter_visual_mode()

    def _enter_visual_mode(self) -> None:
        if self.mode != self.VISUAL:
            self.mode = self.VISUAL
            self.modeChanged.emit(self.mode)

    def _select_current_line(self) -> None:
        self._enter_visual_mode()
        block = self.textCursor().block()
        cursor = self.textCursor()
        cursor.setPosition(block.position())
        cursor.setPosition(block.position() + block.length() - 1, QTextCursor.KeepAnchor)
        self.setTextCursor(cursor)

    def _enter_search_mode(self) -> None:
        self.mode = self.SEARCH
        self._search_buffer = ""
        self._search_origin = self.textCursor().position()
        self.modeChanged.emit(self.mode)

    def _handle_search_key(self, event) -> None:
        key = event.key()
        if key == Qt.Key_Escape:
            self._cancel_search()
            event.accept()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self._commit_search()
            event.accept()
            return
        if key == Qt.Key_Backspace:
            self._search_buffer = self._search_buffer[:-1]
            self._update_search_preview()
            event.accept()
            return

        text = event.text()
        if text and text.isprintable():
            self._search_buffer += text
            self._update_search_preview()
        event.accept()

    def _update_search_preview(self) -> None:
        self.searchTextChanged.emit(self._search_buffer)
        regex = self._compile_search_pattern(self._search_buffer)
        match = self._find_match(regex, self._search_origin, forward=True) if regex else None
        if match is not None:
            self._select_match(match)
        else:
            cursor = self.textCursor()
            cursor.setPosition(self._search_origin)
            self.setTextCursor(cursor)
        self._report_search_match(self._search_buffer, match)

    def _commit_search(self) -> None:
        regex = self._compile_search_pattern(self._search_buffer)
        if regex is not None:
            self._search_pattern = self._search_buffer
            match = self._find_match(regex, self._search_origin, forward=True)
            if match is not None:
                cursor = self.textCursor()
                cursor.setPosition(text_offsets.to_qt_position(match.string, match.start()))
                self.setTextCursor(cursor)
                self.ensureCursorVisible()
            self._report_search_match(self._search_pattern, match)
        else:
            self._report_search_match(self._search_pattern, None)
        # Re-emit the actually-committed pattern, discarding an empty or
        # invalid-regex draft rather than leaving it displayed as if saved.
        self.searchTextChanged.emit(self._search_pattern)
        self._exit_search_mode()

    def _cancel_search(self) -> None:
        cursor = self.textCursor()
        cursor.setPosition(self._search_origin)
        self.setTextCursor(cursor)
        self.searchTextChanged.emit(self._search_pattern)
        self._report_search_match(self._search_pattern, None)
        self._exit_search_mode()

    def _exit_search_mode(self) -> None:
        self.mode = self.NORMAL
        self._search_buffer = ""
        self.modeChanged.emit(self.mode)

    def _jump_to_search_match(self, direction: int) -> None:
        regex = self._compile_search_pattern(self._search_pattern)
        if regex is None:
            return
        cursor = self.textCursor()
        if cursor.hasSelection():
            # Already sitting on a match (from a previous n/N): search from its
            # far edge so repeated presses advance instead of re-matching it.
            from_pos = cursor.selectionEnd() if direction > 0 else cursor.selectionStart()
        else:
            from_pos = cursor.position() + 1 if direction > 0 else cursor.position()
        match = self._find_match(regex, from_pos, forward=direction > 0)
        if match is None:
            return
        self._enter_visual_mode()
        self._select_match(match)
        self._report_search_match(self._search_pattern, match)

    def refresh_search_status(self) -> None:
        """Re-announce the committed search and its match count, for a host
        whose content was just replaced (a new document)."""
        self.searchTextChanged.emit(self._search_pattern)
        self._report_search_match(self._search_pattern, None)

    def _report_search_match(self, pattern: str, match: re.Match | None) -> None:
        """Emit `searchMatchChanged(index, total)` for `match` among all of
        `pattern`'s matches. index is 1-based, and 0 when the cursor isn't on
        one of them; `(-1, -1)` means there is no pattern, so no count at all.
        An invalid regex counts as a pattern with no matches.
        """
        if not pattern:
            self.searchMatchChanged.emit(-1, -1)
            return
        regex = self._compile_search_pattern(pattern)
        starts = [m.start() for m in regex.finditer(self.toPlainText())] if regex else []
        index = starts.index(match.start()) + 1 if match is not None else 0
        self.searchMatchChanged.emit(index, len(starts))

    def _select_match(self, match: re.Match) -> None:
        cursor = self.textCursor()
        cursor.setPosition(text_offsets.to_qt_position(match.string, match.start()))
        cursor.setPosition(
            text_offsets.to_qt_position(match.string, match.end()), QTextCursor.KeepAnchor
        )
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    @staticmethod
    def _compile_search_pattern(pattern: str) -> re.Pattern | None:
        """Compile `pattern`, smartcase-style: an all-lowercase pattern matches
        either case, but any uppercase letter in it makes the match case-sensitive.
        """
        if not pattern:
            return None
        flags = 0 if any(ch.isupper() for ch in pattern) else re.IGNORECASE
        try:
            return re.compile(pattern, flags)
        except re.error:
            return None

    def _find_match(self, regex: re.Pattern, from_pos: int, forward: bool) -> re.Match | None:
        """Nearest match to cursor position `from_pos`, wrapping around the document if needed."""
        text = self.toPlainText()
        matches = list(regex.finditer(text))
        if not matches:
            return None
        from_index = text_offsets.from_qt_position(text, from_pos)
        if forward:
            for match in matches:
                if match.start() >= from_index:
                    return match
            return matches[0]
        for match in reversed(matches):
            if match.start() < from_index:
                return match
        return matches[-1]

    def _move(self, operation) -> None:
        cursor = self.textCursor()
        move_mode = QTextCursor.KeepAnchor if self.mode == self.VISUAL else QTextCursor.MoveAnchor
        cursor.movePosition(operation, move_mode)
        self.setTextCursor(cursor)

    # The line motions below read the content's lines in order, which is
    # also the order they are shown in the text pane. `PdfViewer` overrides
    # them: a PDF's text can come out in an order other than the page's.

    def _move_to_document_start(self) -> None:
        self._move(QTextCursor.Start)

    def _move_to_document_end(self) -> None:
        self._move(QTextCursor.End)

    def _move_to_line_start(self) -> None:
        self._set_position(self.textCursor().block().position())

    def _move_to_line_end(self) -> None:
        block = self.textCursor().block()
        self._set_position(block.position() + block.length() - 1)

    def _move_down_line(self) -> None:
        cursor = self.textCursor()
        block = cursor.block()
        next_block = block.next()
        if not next_block.isValid():
            return
        column = cursor.position() - block.position()
        self._set_position(next_block.position() + min(column, next_block.length() - 1))

    def _move_up_line(self) -> None:
        cursor = self.textCursor()
        block = cursor.block()
        previous_block = block.previous()
        if not previous_block.isValid():
            return
        column = cursor.position() - block.position()
        self._set_position(previous_block.position() + min(column, previous_block.length() - 1))

    def _move_to_word_end(self, is_token_char) -> None:
        """Handle the `e`/`E` motions.

        Vim's `e` is documented as an *inclusive* motion (unlike most
        others, which are exclusive): in visual mode the target character
        itself is part of the selection. So in normal mode the cursor
        rests directly on the last token character, while in visual mode
        the selection is extended one further, to include it.
        """
        last_char_index = self._end_of_token_index(is_token_char)
        if last_char_index is None:
            return
        cursor = self.textCursor()
        if self.mode == self.VISUAL:
            cursor.setPosition(self._qt_position(last_char_index + 1), QTextCursor.KeepAnchor)
        else:
            cursor.setPosition(self._qt_position(last_char_index), QTextCursor.MoveAnchor)
        self.setTextCursor(cursor)

    def _move_to_next_word_start(self, is_token_char) -> None:
        new_index = self._next_token_start_index(is_token_char)
        if new_index is not None:
            self._set_position(self._qt_position(new_index))

    def _move_to_previous_word_start(self, is_token_char) -> None:
        new_index = self._previous_token_start_index(is_token_char)
        if new_index is not None:
            self._set_position(self._qt_position(new_index))

    def _text_and_cursor_index(self) -> tuple[str, int]:
        """The host's text, and the cursor's index into it as a Python `str`.

        Qt positions count an emoji as two characters; see `text_offsets`.
        """
        text = self.toPlainText()
        return text, text_offsets.from_qt_position(text, self.textCursor().position())

    def _qt_position(self, index: int) -> int:
        """The cursor position of Python index `index` into the host's text."""
        return text_offsets.to_qt_position(self.toPlainText(), index)

    def _set_position(self, position: int) -> None:
        cursor = self.textCursor()
        move_mode = QTextCursor.KeepAnchor if self.mode == self.VISUAL else QTextCursor.MoveAnchor
        cursor.setPosition(position, move_mode)
        self.setTextCursor(cursor)


    # H/L/M pick by geometry rather than by position in the list: a host's
    # lines need not be evenly spaced (a PDF's line heights vary, and pages
    # have gaps between them), so "the middle entry" isn't the middle of the
    # viewport. Only *fully* visible lines are offered, so landing on one
    # never makes the pane scroll to show the cursor.

    def _jump_to_first_visible_line(self) -> None:
        lines = self._visible_lines()
        if lines:
            self._set_position(min(lines, key=lambda line: line[1])[0])

    def _jump_to_last_visible_line(self) -> None:
        lines = self._visible_lines()
        if lines:
            self._set_position(max(lines, key=lambda line: line[2])[0])

    def _jump_to_middle_visible_line(self) -> None:
        lines = self._visible_lines()
        if lines:
            middle = self.viewport().height() / 2
            closest = min(lines, key=lambda line: abs((line[1] + line[2]) / 2 - middle))
            self._set_position(closest[0])


    def _keep_cursor_in_viewport(self) -> None:
        """After Ctrl+E/Ctrl+Y: if the scroll took the cursor's line out of view,
        move the cursor onto the nearest edge line that is still wholly shown.

        As in vim, the cursor stays put while its line is on screen, and is
        only pushed along once the line would leave it. It keeps its
        horizontal place where the edge line reaches that far, and otherwise
        lands on the line's start.
        """
        height = self.viewport().height()
        rect = self._cursor_rect()
        if rect.height() <= 0 or (rect.top() >= 0 and rect.bottom() <= height):
            return
        lines = self._visible_lines()
        if not lines:
            return
        if rect.top() < 0:
            start, top, bottom = min(lines, key=lambda line: line[1])
        else:
            start, top, bottom = max(lines, key=lambda line: line[2])
        target = self._position_at(QPointF(rect.left(), (top + bottom) / 2))
        if target is not None:
            landed = self._cursor_rect(target)
            # A point past the end of a short line can resolve to a character
            # on another line; only keep it if it is on the edge line itself.
            if not (landed.top() < bottom and landed.bottom() > top):
                target = None
        self._set_position(start if target is None else target)

    def _find_char(self, char: str, direction: int) -> None:
        """Handle the `f`/`F` motions: jump to the next/previous occurrence
        of `char` anywhere in the document (case-sensitive), crossing line
        boundaries freely.

        In visual mode the matched character is always part of the
        selection, in either direction (vim treats `f`/`F` as inclusive).
        Selections are half-open `[anchor, position)`, so a match at or
        after the anchor puts the cursor one past it, and a match before
        the anchor puts the cursor on it. Likewise, a selection extending
        forward already includes the character just before the cursor, so
        that character is where the search starts from — otherwise a
        repeated `f` would skip an adjacent match, and an `F` would just
        re-find the character it is sitting on.
        """
        text, position = self._text_and_cursor_index()
        cursor = self.textCursor()
        visual = self.mode == self.VISUAL
        anchor = text_offsets.from_qt_position(text, cursor.anchor())
        if visual and position > anchor:
            position -= 1  # the character the cursor is visually "on"

        if direction > 0:
            index = text.find(char, position + 1)
        else:
            index = text.rfind(char, 0, position)
        if index == -1:
            return
        target = index + 1 if visual and index >= anchor else index
        self._set_position(text_offsets.to_qt_position(text, target))

    def _end_of_token_index(self, is_token_char) -> int | None:
        """String index of the last character of the current/next token.

        Unlike Qt's built-in EndOfWord, this never lands on whitespace (or,
        for the plain-word predicate, punctuation either): runs of
        non-token characters are always crossed in one step rather than
        stopping partway through, whether that's a single space or a run
        of punctuation and whitespace together.
        """
        text, index = self._text_and_cursor_index()
        length = len(text)
        if length == 0:
            return None

        index += 1
        while index < length and not is_token_char(text[index]):
            index += 1
        if index >= length:
            return None  # no further token in the document

        while index + 1 < length and is_token_char(text[index + 1]):
            index += 1
        return index

    def _next_token_start_index(self, is_token_char) -> int | None:
        """String index of the start of the next token (vim's w/W)."""
        text, index = self._text_and_cursor_index()
        length = len(text)
        if length == 0:
            return None

        if index < length and is_token_char(text[index]):
            while index < length and is_token_char(text[index]):
                index += 1
        while index < length and text[index].isspace():
            index += 1
        if index >= length:
            return None
        return index

    def _previous_token_start_index(self, is_token_char) -> int | None:
        """String index of the start of the previous token (vim's b/B)."""
        text, index = self._text_and_cursor_index()
        index -= 1
        if index < 0:
            return None

        while index >= 0 and text[index].isspace():
            index -= 1
        if index < 0:
            return None

        while index > 0 and is_token_char(text[index - 1]):
            index -= 1
        return index

    @staticmethod
    def _is_word_char(char: str) -> bool:
        return char.isalnum() or char == "_"

    @staticmethod
    def _is_big_word_char(char: str) -> bool:
        return not char.isspace()
