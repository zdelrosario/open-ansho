import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent, QTextCursor
from PySide6.QtTest import QTest

from openansho.ui.vim_viewer import VimTextViewer


def _make_viewer(qtbot, text="Hello frustrating world.\nSecond line here."):
    viewer = VimTextViewer()
    qtbot.addWidget(viewer)
    viewer.setPlainText(text)
    viewer.moveCursor(QTextCursor.Start)
    viewer.show()
    return viewer


def test_starts_in_normal_mode_with_no_selection(qtbot):
    viewer = _make_viewer(qtbot)
    assert viewer.mode == VimTextViewer.NORMAL
    assert not viewer.textCursor().hasSelection()


def test_l_moves_cursor_right_without_selecting(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_L)

    assert viewer.textCursor().position() == 1
    assert not viewer.textCursor().hasSelection()


def test_h_moves_cursor_left(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QTest.keyClick(viewer, Qt.Key_L)
    QTest.keyClick(viewer, Qt.Key_L)
    QTest.keyClick(viewer, Qt.Key_H)

    assert viewer.textCursor().position() == 1


def test_j_moves_cursor_down_a_line(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_J)

    cursor = viewer.textCursor()
    assert cursor.blockNumber() == 1


def test_dollar_moves_to_end_of_line(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_Dollar)

    cursor = viewer.textCursor()
    assert cursor.atBlockEnd()


def test_e_moves_to_end_of_word(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_E)

    assert viewer.textCursor().position() == 4  # rests on "o", the last letter of "Hello"
    assert not viewer.textCursor().hasSelection()


def test_visual_mode_e_extends_selection_to_end_of_word(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)
    QTest.keyClick(viewer, Qt.Key_E)

    assert viewer.textCursor().selectedText() == "Hello"


def test_e_skips_trailing_punctuation(qtbot):
    viewer = _make_viewer(qtbot, "Hello, world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_E)
    assert viewer.toPlainText()[viewer.textCursor().position()] == "o"  # "Hello", not ","

    QTest.keyClick(viewer, Qt.Key_E)
    assert viewer.toPlainText()[viewer.textCursor().position()] == "d"  # "world", not "."

    # No further word after the trailing period: pressing e again is a no-op.
    position_before = viewer.textCursor().position()
    QTest.keyClick(viewer, Qt.Key_E)
    assert viewer.textCursor().position() == position_before


def test_e_crosses_multiple_spaces_in_one_press(qtbot):
    viewer = _make_viewer(qtbot, "foo    bar")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_E)
    assert viewer.toPlainText()[viewer.textCursor().position()] == "o"  # end of "foo"

    QTest.keyClick(viewer, Qt.Key_E)
    assert viewer.toPlainText()[viewer.textCursor().position()] == "r"  # end of "bar", not stuck in spaces


def test_capital_g_moves_to_document_end(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_G, Qt.ShiftModifier)

    assert viewer.textCursor().atEnd()
    assert not viewer.textCursor().hasSelection()


def test_capital_h_moves_to_first_visible_line(qtbot):
    text = "\n".join(f"Line {i}" for i in range(50))
    viewer = _make_viewer(qtbot, text)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_J)
    QTest.keyClick(viewer, Qt.Key_J)
    assert viewer.textCursor().blockNumber() == 2

    QTest.keyClick(viewer, Qt.Key_H, Qt.ShiftModifier)

    assert viewer.textCursor().position() == 0
    assert not viewer.textCursor().hasSelection()


def test_capital_l_moves_to_last_visible_line(qtbot):
    text = "\n".join(f"Line {i}" for i in range(50))
    viewer = _make_viewer(qtbot, text)
    viewer.setFocus()

    lines = viewer._visible_lines()
    assert len(lines) >= 2  # sanity: the viewport shows multiple lines
    expected_position = lines[-1][0]

    QTest.keyClick(viewer, Qt.Key_L, Qt.ShiftModifier)

    assert viewer.textCursor().position() == expected_position
    assert not viewer.textCursor().hasSelection()


def _assert_cursor_line_fully_visible(viewer):
    rect = viewer.cursorRect()
    assert rect.top() >= 0
    assert rect.bottom() < viewer.viewport().height()


def _tall_viewer_with_a_partial_last_line(qtbot, text):
    viewer = _make_viewer(qtbot, text)
    line_height = viewer.fontMetrics().lineSpacing()
    # A viewport that ends partway through a line, so there's a line only
    # partly on screen for H/L/M to wrongly land on.
    viewer.resize(300, int(line_height * 10.5) + viewer.frameWidth() * 2)
    viewer.setFocus()
    return viewer


def test_capital_l_does_not_scroll(qtbot):
    text = "\n".join(f"Line {i}" for i in range(50))
    viewer = _tall_viewer_with_a_partial_last_line(qtbot, text)
    scroll_before = viewer.verticalScrollBar().value()

    QTest.keyClick(viewer, Qt.Key_L, Qt.ShiftModifier)

    assert viewer.verticalScrollBar().value() == scroll_before
    _assert_cursor_line_fully_visible(viewer)
    # ... and it is the *last* fully visible line.
    below = QTextCursor(viewer.textCursor())
    below.movePosition(QTextCursor.Down)
    assert viewer.cursorRect(below).bottom() >= viewer.viewport().height()


def test_capital_l_does_not_scroll_after_scrolling_down(qtbot):
    text = "\n".join(f"Line {i}" for i in range(50))
    viewer = _tall_viewer_with_a_partial_last_line(qtbot, text)
    viewer.verticalScrollBar().setValue(7)

    QTest.keyClick(viewer, Qt.Key_L, Qt.ShiftModifier)

    assert viewer.verticalScrollBar().value() == 7
    _assert_cursor_line_fully_visible(viewer)


def test_capital_m_lands_on_the_line_at_the_middle_of_the_viewport(qtbot):
    # Wrapped paragraphs of different lengths: counting paragraphs would put
    # "the middle one" nowhere near the middle of the viewport.
    paragraphs = ["word " * 120, "short", "short", "short", "word " * 120]
    viewer = _tall_viewer_with_a_partial_last_line(qtbot, "\n".join(paragraphs))
    scroll_before = viewer.verticalScrollBar().value()

    QTest.keyClick(viewer, Qt.Key_M, Qt.ShiftModifier)

    assert viewer.verticalScrollBar().value() == scroll_before
    rect = viewer.cursorRect()
    middle = viewer.viewport().height() / 2
    assert abs(rect.center().y() - middle) <= viewer.fontMetrics().lineSpacing() / 2 + 1


def test_capital_h_lands_on_the_first_wrapped_line_on_screen(qtbot):
    viewer = _tall_viewer_with_a_partial_last_line(qtbot, "word " * 400)
    viewer.verticalScrollBar().setValue(3)
    scroll_before = viewer.verticalScrollBar().value()

    QTest.keyClick(viewer, Qt.Key_H, Qt.ShiftModifier)

    assert viewer.verticalScrollBar().value() == scroll_before
    assert viewer.textCursor().position() > 0  # not the paragraph's start, off-screen
    _assert_cursor_line_fully_visible(viewer)


def test_capital_l_falls_back_to_the_only_visible_line(qtbot):
    viewer = _make_viewer(qtbot, "Just one line of text.")
    # Wide enough not to wrap: the default size differs by platform, and on
    # Windows it's narrow enough to wrap this onto two screen lines.
    viewer.resize(600, 200)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_L, Qt.ShiftModifier)

    assert viewer.textCursor().position() == 0


def test_capital_l_lands_on_the_last_wrapped_line_of_a_paragraph(qtbot):
    viewer = _make_viewer(qtbot, "Just one line of text, wrapped onto several screen lines.")
    viewer.resize(120, 200)
    viewer.setFocus()
    layout = viewer.document().firstBlock().layout()
    assert layout.lineCount() >= 2  # sanity: it really does wrap
    last_line_start = layout.lineAt(layout.lineCount() - 1).textStart()

    QTest.keyClick(viewer, Qt.Key_L, Qt.ShiftModifier)

    assert viewer.textCursor().position() == last_line_start


def test_gg_moves_to_document_start(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QTest.keyClick(viewer, Qt.Key_G, Qt.ShiftModifier)  # go to end first
    assert viewer.textCursor().atEnd()

    QTest.keyClick(viewer, Qt.Key_G)
    QTest.keyClick(viewer, Qt.Key_G)

    assert viewer.textCursor().position() == 0


def test_zz_centers_viewport_without_moving_cursor(qtbot, monkeypatch):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QTest.keyClick(viewer, Qt.Key_L)
    position_before = viewer.textCursor().position()

    calls = []
    monkeypatch.setattr(viewer, "centerCursor", lambda: calls.append(True))

    QTest.keyClick(viewer, Qt.Key_Z)
    assert calls == []  # a single z does not center yet

    QTest.keyClick(viewer, Qt.Key_Z)
    assert calls == [True]
    assert viewer.textCursor().position() == position_before


def test_zt_scrolls_current_line_to_top_without_moving_cursor(qtbot, monkeypatch):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QTest.keyClick(viewer, Qt.Key_L)
    position_before = viewer.textCursor().position()

    calls = []
    monkeypatch.setattr(viewer, "_scroll_current_line_to_top", lambda: calls.append(True))

    QTest.keyClick(viewer, Qt.Key_Z)
    assert calls == []  # a lone z does not scroll yet

    QTest.keyClick(viewer, Qt.Key_T)
    assert calls == [True]
    assert viewer.textCursor().position() == position_before


def test_zb_scrolls_current_line_to_bottom_without_moving_cursor(qtbot, monkeypatch):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QTest.keyClick(viewer, Qt.Key_L)
    position_before = viewer.textCursor().position()

    calls = []
    monkeypatch.setattr(viewer, "_scroll_current_line_to_bottom", lambda: calls.append(True))

    QTest.keyClick(viewer, Qt.Key_Z)
    QTest.keyClick(viewer, Qt.Key_B)
    assert calls == [True]
    assert viewer.textCursor().position() == position_before


def test_z_then_other_key_does_not_scroll(qtbot, monkeypatch):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    top_calls = []
    bottom_calls = []
    monkeypatch.setattr(viewer, "_scroll_current_line_to_top", lambda: top_calls.append(True))
    monkeypatch.setattr(viewer, "_scroll_current_line_to_bottom", lambda: bottom_calls.append(True))

    QTest.keyClick(viewer, Qt.Key_Z)
    QTest.keyClick(viewer, Qt.Key_L)

    assert top_calls == []
    assert bottom_calls == []
    assert viewer.textCursor().position() == 1


def test_ctrl_e_scrolls_viewport_down_one_line(qtbot, monkeypatch):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    position_before = viewer.textCursor().position()

    calls = []
    monkeypatch.setattr(viewer, "_scroll_viewport_lines", lambda delta: calls.append(delta))

    QTest.keyClick(viewer, Qt.Key_E, Qt.ControlModifier)

    assert calls == [1]
    assert viewer.textCursor().position() == position_before


def test_ctrl_y_scrolls_viewport_up_one_line(qtbot, monkeypatch):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    position_before = viewer.textCursor().position()

    calls = []
    monkeypatch.setattr(viewer, "_scroll_viewport_lines", lambda delta: calls.append(delta))

    QTest.keyClick(viewer, Qt.Key_Y, Qt.ControlModifier)

    assert calls == [-1]
    assert viewer.textCursor().position() == position_before


def test_cursor_highlight_stays_visible_at_document_end(qtbot):
    viewer = _make_viewer(qtbot, "Hi")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_G, Qt.ShiftModifier)
    assert viewer.textCursor().atEnd()

    selections = viewer.extraSelections()
    assert len(selections) == 1
    assert selections[0].cursor.hasSelection()


def test_v_enters_visual_mode(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)

    assert viewer.mode == VimTextViewer.VISUAL


def test_visual_mode_motions_extend_selection(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)
    for _ in range(5):
        QTest.keyClick(viewer, Qt.Key_L)

    cursor = viewer.textCursor()
    assert cursor.hasSelection()
    assert cursor.selectedText() == "Hello"


def test_shift_v_enters_visual_mode_and_selects_current_line(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QTest.keyClick(viewer, Qt.Key_L)
    QTest.keyClick(viewer, Qt.Key_L)

    QTest.keyClick(viewer, Qt.Key_V, Qt.ShiftModifier)

    assert viewer.mode == VimTextViewer.VISUAL
    cursor = viewer.textCursor()
    assert cursor.hasSelection()
    assert cursor.selectedText() == "Hello frustrating world."


def test_shift_v_selects_current_line_on_second_line(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QTest.keyClick(viewer, Qt.Key_G, Qt.ShiftModifier)

    QTest.keyClick(viewer, Qt.Key_V, Qt.ShiftModifier)

    cursor = viewer.textCursor()
    assert cursor.hasSelection()
    assert cursor.selectedText() == "Second line here."


def test_v_again_exits_visual_mode_and_clears_selection(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)
    QTest.keyClick(viewer, Qt.Key_L)
    assert viewer.textCursor().hasSelection()

    QTest.keyClick(viewer, Qt.Key_V)

    assert viewer.mode == VimTextViewer.NORMAL
    assert not viewer.textCursor().hasSelection()


def test_y_in_visual_mode_copies_selection_and_returns_to_normal(qtbot):
    from PySide6.QtGui import QGuiApplication

    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QGuiApplication.clipboard().setText("")

    QTest.keyClick(viewer, Qt.Key_W)
    QTest.keyClick(viewer, Qt.Key_V)
    QTest.keyClick(viewer, Qt.Key_J)  # spans the newline
    QTest.keyClick(viewer, Qt.Key_Y)

    assert QGuiApplication.clipboard().text() == "frustrating world.\nSecond"
    assert viewer.mode == VimTextViewer.NORMAL
    assert not viewer.textCursor().hasSelection()
    assert viewer.textCursor().position() == 6


def test_y_in_normal_mode_leaves_clipboard_alone(qtbot):
    from PySide6.QtGui import QGuiApplication

    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QGuiApplication.clipboard().setText("untouched")

    QTest.keyClick(viewer, Qt.Key_Y)

    assert QGuiApplication.clipboard().text() == "untouched"
    assert viewer.mode == VimTextViewer.NORMAL


def test_escape_exits_visual_mode_and_clears_selection(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)
    QTest.keyClick(viewer, Qt.Key_L)
    assert viewer.textCursor().hasSelection()

    QTest.keyClick(viewer, Qt.Key_Escape)

    assert viewer.mode == VimTextViewer.NORMAL
    assert not viewer.textCursor().hasSelection()


def test_visual_mode_preserves_an_existing_mouse_style_selection(qtbot):
    viewer = _make_viewer(qtbot)
    cursor = viewer.textCursor()
    cursor.setPosition(6)
    cursor.setPosition(17, QTextCursor.KeepAnchor)
    viewer.setTextCursor(cursor)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)

    assert viewer.textCursor().selectedText() == "frustrating"
    assert viewer.mode == VimTextViewer.VISUAL


def test_code_highlights_and_cursor_block_coexist(qtbot):
    from PySide6.QtGui import QColor

    from openansho.ui.vim_viewer import CodeHighlight

    viewer = _make_viewer(qtbot)
    viewer.set_code_highlights(
        [CodeHighlight(start=0, end=5, color=QColor("#ffff00"), band_index=0, band_count=1)]
    )

    # Code highlights are painted separately, not via QPlainTextEdit's
    # extraSelections mechanism, so only the vim block cursor lives there.
    assert len(viewer.extraSelections()) == 1
    assert viewer._code_highlights[0].start == 0
    assert viewer._code_highlights[0].end == 5


def test_shift_w_treats_attached_punctuation_as_part_of_the_word(qtbot):
    viewer = _make_viewer(qtbot, "Hello, world. Next")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_W, Qt.ShiftModifier)
    assert viewer.textCursor().position() == 7  # start of "world.", "Hello," skipped whole

    QTest.keyClick(viewer, Qt.Key_W, Qt.ShiftModifier)
    assert viewer.textCursor().position() == 14  # start of "Next", "world." skipped whole


def test_shift_b_treats_attached_punctuation_as_part_of_the_word(qtbot):
    viewer = _make_viewer(qtbot, "Hello, world. Next")
    cursor = viewer.textCursor()
    cursor.setPosition(14)
    viewer.setTextCursor(cursor)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_B, Qt.ShiftModifier)
    assert viewer.textCursor().position() == 7  # back to start of "world."

    QTest.keyClick(viewer, Qt.Key_B, Qt.ShiftModifier)
    assert viewer.textCursor().position() == 0  # back to start of "Hello,"


def test_shift_e_includes_trailing_punctuation_in_the_word(qtbot):
    viewer = _make_viewer(qtbot, "Hello, world. Next")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_E, Qt.ShiftModifier)
    assert viewer.toPlainText()[viewer.textCursor().position()] == ","

    QTest.keyClick(viewer, Qt.Key_E, Qt.ShiftModifier)
    assert viewer.toPlainText()[viewer.textCursor().position()] == "."


def test_visual_mode_shift_e_selects_through_punctuation(qtbot):
    viewer = _make_viewer(qtbot, "Hello, world. Next")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)
    QTest.keyClick(viewer, Qt.Key_E, Qt.ShiftModifier)

    assert viewer.textCursor().selectedText() == "Hello,"


def test_lowercase_e_still_stops_before_punctuation_unlike_shift_e(qtbot):
    viewer = _make_viewer(qtbot, "Hello, world. Next")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_E)

    assert viewer.toPlainText()[viewer.textCursor().position()] == "o"  # end of "Hello", no comma


def test_slash_enters_search_mode_and_jumps_progressively_to_first_match(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_Slash)
    assert viewer.mode == VimTextViewer.SEARCH

    QTest.keyClicks(viewer, "wor")

    assert viewer.textCursor().selectedText() == "wor"
    assert viewer.textCursor().selectionStart() == 18


def test_search_pattern_is_a_regular_expression(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_Slash)
    QTest.keyClicks(viewer, "w.rld")

    assert viewer.textCursor().selectedText() == "world"


def test_enter_commits_search_and_leaves_cursor_on_match_without_selection(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_Slash)
    QTest.keyClicks(viewer, "wor")
    QTest.keyClick(viewer, Qt.Key_Return)

    assert viewer.mode == VimTextViewer.NORMAL
    assert not viewer.textCursor().hasSelection()
    assert viewer.textCursor().position() == 18


def test_escape_during_search_cancels_and_restores_cursor_position(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()
    cursor = viewer.textCursor()
    cursor.setPosition(6)
    viewer.setTextCursor(cursor)

    QTest.keyClick(viewer, Qt.Key_Slash)
    QTest.keyClicks(viewer, "wor")
    assert viewer.textCursor().hasSelection()

    QTest.keyClick(viewer, Qt.Key_Escape)

    assert viewer.mode == VimTextViewer.NORMAL
    assert not viewer.textCursor().hasSelection()
    assert viewer.textCursor().position() == 6


def test_n_and_shift_n_cycle_forward_and_backward_through_matches(qtbot):
    viewer = _make_viewer(qtbot, "cat hat cat mat cat")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_Slash)
    QTest.keyClicks(viewer, "cat")
    QTest.keyClick(viewer, Qt.Key_Return)
    assert viewer.mode == VimTextViewer.NORMAL
    assert not viewer.textCursor().hasSelection()
    assert viewer.textCursor().position() == 0

    QTest.keyClick(viewer, Qt.Key_N)
    assert viewer.mode == VimTextViewer.VISUAL
    assert (viewer.textCursor().selectionStart(), viewer.textCursor().selectionEnd()) == (8, 11)

    QTest.keyClick(viewer, Qt.Key_N)
    assert (viewer.textCursor().selectionStart(), viewer.textCursor().selectionEnd()) == (16, 19)

    QTest.keyClick(viewer, Qt.Key_N)  # wraps back to the first match
    assert (viewer.textCursor().selectionStart(), viewer.textCursor().selectionEnd()) == (0, 3)

    QTest.keyClick(viewer, Qt.Key_N, Qt.ShiftModifier)  # wraps backward to the last match
    assert (viewer.textCursor().selectionStart(), viewer.textCursor().selectionEnd()) == (16, 19)

    QTest.keyClick(viewer, Qt.Key_N, Qt.ShiftModifier)
    assert (viewer.textCursor().selectionStart(), viewer.textCursor().selectionEnd()) == (8, 11)
    assert viewer.mode == VimTextViewer.VISUAL


def test_n_without_a_committed_search_does_nothing(qtbot):
    viewer = _make_viewer(qtbot, "cat hat cat")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_N)

    assert viewer.textCursor().position() == 0
    assert viewer.mode == VimTextViewer.NORMAL


def test_lowercase_search_pattern_matches_either_case(qtbot):
    viewer = _make_viewer(qtbot, "Hello World")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_Slash)
    QTest.keyClicks(viewer, "world")

    assert viewer.textCursor().selectedText() == "World"


def test_uppercase_letter_in_pattern_matches_only_uppercase(qtbot):
    viewer = _make_viewer(qtbot, "hello World")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_Slash)
    QTest.keyClicks(viewer, "World")

    assert viewer.textCursor().selectedText() == "World"


def test_uppercase_letter_in_pattern_does_not_match_lowercase(qtbot):
    viewer = _make_viewer(qtbot, "hello world")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_Slash)
    QTest.keyClicks(viewer, "World")

    assert not viewer.textCursor().hasSelection()
    assert viewer.textCursor().position() == 0


def test_f_moves_cursor_forward_to_next_occurrence_of_char(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "w")

    assert viewer.textCursor().position() == 18
    assert not viewer.textCursor().hasSelection()


def test_capital_f_moves_cursor_backward_to_previous_occurrence(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()
    cursor = viewer.textCursor()
    cursor.setPosition(20)
    viewer.setTextCursor(cursor)

    QTest.keyClick(viewer, Qt.Key_F, Qt.ShiftModifier)
    QTest.keyClicks(viewer, "r")

    assert viewer.textCursor().position() == 11


def test_f_crosses_line_boundary(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.\nSecond line here.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "S")

    assert viewer.textCursor().position() == 25
    assert not viewer.textCursor().hasSelection()


def test_f_is_case_sensitive(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "W")

    assert viewer.textCursor().position() == 0
    assert not viewer.textCursor().hasSelection()


def test_f_capital_letter_search_survives_a_leading_bare_shift_keypress(qtbot):
    # Qt delivers holding Shift as its own keypress (Key_Shift, no text)
    # before the shifted letter arrives. That bare press must not consume
    # the pending f/F state, or the real target character falls through to
    # ordinary key handling instead of being searched for.
    viewer = _make_viewer(qtbot, "Hello frustrating World.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_F)
    viewer.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Shift, Qt.ShiftModifier, ""))
    viewer.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_W, Qt.ShiftModifier, "W"))

    assert viewer.textCursor().position() == 18
    assert not viewer.textCursor().hasSelection()


def test_f_with_no_match_does_not_move_cursor(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "z")

    assert viewer.textCursor().position() == 0
    assert not viewer.textCursor().hasSelection()


def test_i_enters_insert_mode(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_I)

    assert viewer.mode == VimTextViewer.INSERT
    assert not viewer.isReadOnly()


def test_escape_in_insert_mode_returns_to_normal_mode(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QTest.keyClick(viewer, Qt.Key_I)

    QTest.keyClick(viewer, Qt.Key_Escape)

    assert viewer.mode == VimTextViewer.NORMAL
    assert viewer.isReadOnly()


def test_i_in_visual_mode_does_not_enter_insert_mode(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()
    QTest.keyClick(viewer, Qt.Key_V)

    QTest.keyClick(viewer, Qt.Key_I)

    assert viewer.mode == VimTextViewer.VISUAL


def test_insert_mode_hides_the_block_cursor_highlight(qtbot):
    viewer = _make_viewer(qtbot)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_I)

    assert viewer.extraSelections() == []


def test_typing_in_insert_mode_edits_the_document_and_emits_content_edited(qtbot):
    viewer = _make_viewer(qtbot, "Hello world.")
    viewer.setFocus()
    QTest.keyClick(viewer, Qt.Key_I)

    edits = []
    viewer.contentEdited.connect(lambda pos, removed, added: edits.append((pos, removed, added)))

    QTest.keyClicks(viewer, "X")

    assert viewer.toPlainText() == "XHello world."
    assert edits == [(0, 0, 1)]


def test_backspace_in_insert_mode_emits_content_edited_with_removal(qtbot):
    viewer = _make_viewer(qtbot, "Hello world.")
    viewer.setFocus()
    cursor = viewer.textCursor()
    cursor.setPosition(5)
    viewer.setTextCursor(cursor)
    QTest.keyClick(viewer, Qt.Key_I)

    edits = []
    viewer.contentEdited.connect(lambda pos, removed, added: edits.append((pos, removed, added)))

    QTest.keyClick(viewer, Qt.Key_Backspace)

    assert viewer.toPlainText() == "Hell world."
    assert edits == [(4, 1, 0)]


def test_set_plain_text_does_not_emit_content_edited(qtbot):
    viewer = _make_viewer(qtbot, "Hello world.")

    edits = []
    viewer.contentEdited.connect(lambda pos, removed, added: edits.append((pos, removed, added)))

    viewer.setPlainText("Different text.")

    assert edits == []


def test_clear_does_not_emit_content_edited(qtbot):
    viewer = _make_viewer(qtbot, "Hello world.")

    edits = []
    viewer.contentEdited.connect(lambda pos, removed, added: edits.append((pos, removed, added)))

    viewer.clear()

    assert edits == []


def test_visual_mode_f_extends_selection(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)
    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "w")

    assert viewer.mode == VimTextViewer.VISUAL
    assert viewer.textCursor().selectedText() == "Hello frustrating w"


def test_escape_after_visual_f_leaves_cursor_on_the_match(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)
    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "w")
    QTest.keyClick(viewer, Qt.Key_Escape)

    assert viewer.mode == VimTextViewer.NORMAL
    assert not viewer.textCursor().hasSelection()
    assert viewer.textCursor().position() == 18  # the "w"
    assert _highlighted_span(viewer) == (18, 19)

    # A fresh selection starts from the matched character, including it.
    QTest.keyClick(viewer, Qt.Key_V)
    for _ in range(3):
        QTest.keyClick(viewer, Qt.Key_L)
    assert viewer.textCursor().selectedText() == "wor"


def test_visual_mode_repeated_f_does_not_skip_an_adjacent_match(qtbot):
    viewer = _make_viewer(qtbot, "a bb c")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)
    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "b")
    assert viewer.textCursor().selectedText() == "a b"
    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "b")
    assert viewer.textCursor().selectedText() == "a bb"


def test_visual_mode_capital_f_includes_the_match(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()
    cursor = viewer.textCursor()
    cursor.setPosition(20)
    viewer.setTextCursor(cursor)

    QTest.keyClick(viewer, Qt.Key_V)
    QTest.keyClick(viewer, Qt.Key_F, Qt.ShiftModifier)
    QTest.keyClicks(viewer, "r")

    assert viewer.textCursor().selectedText() == "rating wo"


def test_visual_mode_capital_f_after_f_steps_back_to_the_previous_match(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)
    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "r")
    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "r")
    assert viewer.textCursor().selectedText() == "Hello frustr"

    QTest.keyClick(viewer, Qt.Key_F, Qt.ShiftModifier)
    QTest.keyClicks(viewer, "r")
    assert viewer.textCursor().selectedText() == "Hello fr"


# Qt counts an emoji as two cursor positions where Python counts one index,
# so every motion that searches the text has to convert between the two.
EMOJI_TEXT = "😀😀 hello world 😀 world"


def test_search_after_emoji_selects_the_match(qtbot):
    viewer = _make_viewer(qtbot, EMOJI_TEXT)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_Slash)
    QTest.keyClicks(viewer, "world")
    assert viewer.textCursor().selectedText() == "world"

    QTest.keyClick(viewer, Qt.Key_Return)
    QTest.keyClick(viewer, Qt.Key_N)
    assert viewer.textCursor().selectedText() == "world"
    assert viewer.textCursor().selectionStart() == len("😀😀 hello world 😀 ") + 3


def test_f_after_emoji_lands_on_the_character(qtbot):
    viewer = _make_viewer(qtbot, EMOJI_TEXT)
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "w")
    cursor = viewer.textCursor()
    cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor)
    assert cursor.selectedText() == "w"
    first_w = cursor.selectionStart()

    QTest.keyClick(viewer, Qt.Key_F)
    QTest.keyClicks(viewer, "w")
    QTest.keyClick(viewer, Qt.Key_F, Qt.ShiftModifier)
    QTest.keyClicks(viewer, "w")
    assert viewer.textCursor().position() == first_w


def test_word_motions_after_emoji_land_on_word_boundaries(qtbot):
    viewer = _make_viewer(qtbot, EMOJI_TEXT)
    viewer.setFocus()
    hello = len("😀😀 ") + 2  # Qt position of "hello"

    QTest.keyClick(viewer, Qt.Key_W)
    assert viewer.textCursor().position() == hello
    QTest.keyClick(viewer, Qt.Key_E)
    assert viewer.textCursor().position() == hello + 4
    QTest.keyClick(viewer, Qt.Key_W)
    QTest.keyClick(viewer, Qt.Key_B)
    assert viewer.textCursor().position() == hello


def test_dollar_reaches_the_end_of_a_line_with_emoji(qtbot):
    viewer = _make_viewer(qtbot, "😀 hi 😀\nnext")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_Dollar)

    assert viewer.textCursor().position() == viewer.textCursor().block().length() - 1


def _highlighted_span(viewer):
    """Characters covered by the selection or the block cursor, together."""
    cursor = viewer.textCursor()
    selections = viewer.extraSelections()  # keeps the cursor below alive
    block = selections[0].cursor
    return (
        min(cursor.selectionStart(), block.selectionStart()),
        max(cursor.selectionEnd(), block.selectionEnd()),
    )


def test_block_cursor_stays_inside_a_rightward_visual_selection(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()

    QTest.keyClick(viewer, Qt.Key_V)
    for _ in range(3):
        QTest.keyClick(viewer, Qt.Key_L)

    cursor = viewer.textCursor()
    assert (cursor.selectionStart(), cursor.selectionEnd()) == (0, 3)
    assert _highlighted_span(viewer) == (0, 3)


def test_block_cursor_stays_inside_a_leftward_visual_selection(qtbot):
    viewer = _make_viewer(qtbot, "Hello frustrating world.")
    viewer.setFocus()
    cursor = viewer.textCursor()
    cursor.setPosition(5)
    viewer.setTextCursor(cursor)

    QTest.keyClick(viewer, Qt.Key_V)
    for _ in range(3):
        QTest.keyClick(viewer, Qt.Key_H)

    cursor = viewer.textCursor()
    assert (cursor.selectionStart(), cursor.selectionEnd()) == (2, 5)
    assert _highlighted_span(viewer) == (2, 5)


def _make_wrapped_viewer(qtbot):
    """A short pane over paragraphs that each wrap to several display lines."""
    words = " ".join(["word"] * 80)
    viewer = VimTextViewer()
    qtbot.addWidget(viewer)
    viewer.resize(300, 200)
    viewer.setPlainText("\n".join(f"P{i} {words}" for i in range(60)))
    viewer.show()
    qtbot.waitExposed(viewer)
    viewer.setFocus()
    return viewer


def _put_cursor_in_paragraph(viewer, paragraph, offset=20):
    cursor = viewer.textCursor()
    cursor.setPosition(viewer.document().findBlockByNumber(paragraph).position() + offset)
    viewer.setTextCursor(cursor)
    viewer.centerCursor()


def _cursor_line_start(viewer):
    cursor = viewer.textCursor()
    block = cursor.block()
    line = block.layout().lineForTextPosition(cursor.position() - block.position())
    return block.position() + line.textStart()


def test_zt_puts_cursor_line_at_top_when_paragraphs_wrap(qtbot):
    # The scrollbar counts wrapped display lines, not paragraphs, so a zt that
    # scrolled to the paragraph number left the cursor far below the top.
    viewer = _make_wrapped_viewer(qtbot)
    for paragraph in (10, 30, 59):
        _put_cursor_in_paragraph(viewer, paragraph)
        position_before = viewer.textCursor().position()

        QTest.keyClick(viewer, Qt.Key_Z)
        QTest.keyClick(viewer, Qt.Key_T)

        assert viewer._visible_lines()[0][0] == _cursor_line_start(viewer)
        assert viewer.textCursor().position() == position_before


def test_zt_puts_a_later_wrapped_line_of_a_paragraph_at_top(qtbot):
    viewer = _make_wrapped_viewer(qtbot)
    _put_cursor_in_paragraph(viewer, 20, offset=200)  # a few lines into the paragraph

    QTest.keyClick(viewer, Qt.Key_Z)
    QTest.keyClick(viewer, Qt.Key_T)

    assert viewer._visible_lines()[0][0] == _cursor_line_start(viewer)


def test_zb_puts_cursor_line_at_bottom_when_paragraphs_wrap(qtbot):
    viewer = _make_wrapped_viewer(qtbot)
    _put_cursor_in_paragraph(viewer, 30)

    QTest.keyClick(viewer, Qt.Key_Z)
    QTest.keyClick(viewer, Qt.Key_B)

    assert viewer._visible_lines()[-1][0] == _cursor_line_start(viewer)


@pytest.mark.parametrize("modifier", [Qt.ControlModifier, Qt.MetaModifier])
def test_ctrl_e_and_ctrl_y_scroll_one_line_without_moving_cursor(qtbot, modifier):
    # Qt on macOS reports the physical Ctrl key as MetaModifier, so both count.
    viewer = _make_wrapped_viewer(qtbot)
    _put_cursor_in_paragraph(viewer, 30)
    scrollbar = viewer.verticalScrollBar()
    position_before = viewer.textCursor().position()
    value_before = scrollbar.value()

    QTest.keyClick(viewer, Qt.Key_E, modifier)
    assert scrollbar.value() == value_before + 1
    assert viewer.textCursor().position() == position_before

    QTest.keyClick(viewer, Qt.Key_Y, modifier)
    QTest.keyClick(viewer, Qt.Key_Y, modifier)
    assert scrollbar.value() == value_before - 1
    assert viewer.textCursor().position() == position_before
    assert not viewer.textCursor().hasSelection()


def _press_until(viewer, key, done, limit=200):
    for _ in range(limit):
        if done():
            return
        QTest.keyClick(viewer, key, Qt.ControlModifier)
    raise AssertionError("never reached the expected state")


def test_ctrl_e_pushes_the_cursor_down_once_its_line_reaches_the_top(qtbot):
    viewer = _make_wrapped_viewer(qtbot)
    _put_cursor_in_paragraph(viewer, 30, offset=17)
    position_before = viewer.textCursor().position()
    column_x = viewer.cursorRect().left()

    # The cursor stays where it is while its line is still on screen...
    _press_until(viewer, Qt.Key_E, lambda: viewer.cursorRect().top() <= 1)
    assert viewer.textCursor().position() == position_before

    # ...then rides the top edge, keeping its column, as scrolling continues.
    for _ in range(3):
        QTest.keyClick(viewer, Qt.Key_E, Qt.ControlModifier)
        lines = viewer._visible_lines()
        assert _cursor_line_start(viewer) == lines[0][0]
        assert abs(viewer.cursorRect().left() - column_x) <= viewer.fontMetrics().horizontalAdvance("w")
    assert viewer.textCursor().position() > position_before


def test_ctrl_y_pushes_the_cursor_up_once_its_line_reaches_the_bottom(qtbot):
    viewer = _make_wrapped_viewer(qtbot)
    _put_cursor_in_paragraph(viewer, 30, offset=17)
    position_before = viewer.textCursor().position()
    height = viewer.viewport().height()
    line_height = viewer.fontMetrics().lineSpacing()

    _press_until(
        viewer, Qt.Key_Y, lambda: viewer.cursorRect().bottom() + line_height > height
    )
    assert viewer.textCursor().position() == position_before

    for _ in range(3):
        QTest.keyClick(viewer, Qt.Key_Y, Qt.ControlModifier)
        assert _cursor_line_start(viewer) == viewer._visible_lines()[-1][0]
    assert viewer.textCursor().position() < position_before


def test_ctrl_e_in_visual_mode_extends_the_selection_with_the_pushed_cursor(qtbot):
    viewer = _make_wrapped_viewer(qtbot)
    _put_cursor_in_paragraph(viewer, 30, offset=17)
    QTest.keyClick(viewer, Qt.Key_Z)
    QTest.keyClick(viewer, Qt.Key_T)
    QTest.keyClick(viewer, Qt.Key_V)
    anchor = viewer.textCursor().anchor()

    QTest.keyClick(viewer, Qt.Key_E, Qt.ControlModifier)

    assert viewer.textCursor().anchor() == anchor
    assert viewer.textCursor().position() > anchor


def _make_short_lines_viewer(qtbot):
    viewer = VimTextViewer()
    qtbot.addWidget(viewer)
    viewer.resize(300, 200)
    viewer.setPlainText("\n".join(f"line {i}" for i in range(60)))
    viewer.show()
    qtbot.waitExposed(viewer)
    viewer.setFocus()
    return viewer


def test_zt_reaches_the_top_for_the_last_lines_of_the_document(qtbot):
    # The last few lines sit below where the scroll range normally ends, so
    # zt has to scroll past it (as vim does) to put one of them at the top.
    viewer = _make_short_lines_viewer(qtbot)
    for line in (55, 59):
        cursor = viewer.textCursor()
        cursor.setPosition(viewer.document().findBlockByNumber(line).position())
        viewer.setTextCursor(cursor)

        QTest.keyClick(viewer, Qt.Key_Z)
        QTest.keyClick(viewer, Qt.Key_T)

        assert viewer.firstVisibleBlock().blockNumber() == line
        assert viewer._visible_lines()[0][0] == _cursor_line_start(viewer)


def test_the_room_past_the_end_goes_away_once_scrolled_back(qtbot):
    viewer = _make_short_lines_viewer(qtbot)
    scrollbar = viewer.verticalScrollBar()
    natural_maximum = scrollbar.maximum()
    cursor = viewer.textCursor()
    cursor.setPosition(viewer.document().findBlockByNumber(57).position())
    viewer.setTextCursor(cursor)
    QTest.keyClick(viewer, Qt.Key_Z)
    QTest.keyClick(viewer, Qt.Key_T)
    assert scrollbar.maximum() > natural_maximum

    # A resize recomputes the range; the overscrolled view stays put.
    viewer.resize(300, 210)
    assert viewer.firstVisibleBlock().blockNumber() == 57

    scrollbar.setValue(0)
    assert scrollbar.maximum() <= natural_maximum + 1
    scrollbar.setValue(scrollbar.maximum() + 100)
    assert scrollbar.value() == scrollbar.maximum()
    assert viewer.firstVisibleBlock().blockNumber() < 57
