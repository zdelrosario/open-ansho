"""Undo and redo: the history log in the project file, and the window's use of it."""

import dataclasses

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from openansho import db, pdf_extract
from openansho.ui.main_window import (
    HISTORY_LIMIT_KEY,
    SETTINGS_APPLICATION,
    SETTINGS_ORGANIZATION,
    MainWindow,
)
from openansho.ui.preferences_dialog import PreferencesDialog
from openansho.ui.shortcuts_dialog import SHORTCUT_SECTIONS
from openansho.ui.vim_viewer import VimTextViewer
from test_pdf_viewer import open_pdf


@pytest.fixture(autouse=True)
def _reset_history_limit(qapp):
    """The limit is application-wide state stored in QSettings."""
    settings = QSettings(SETTINGS_ORGANIZATION, SETTINGS_APPLICATION)
    settings.remove(HISTORY_LIMIT_KEY)
    yield
    settings.remove(HISTORY_LIMIT_KEY)


def _step(conn, label, action):
    db.begin_history_step(conn, label)
    try:
        return action()
    finally:
        db.end_history_step(conn)


# -- The database log --------------------------------------------------------


def test_undo_and_redo_a_new_code():
    conn = db.connect(":memory:")
    code = _step(conn, "Add Code", lambda: db.create_code(conn, "Theme"))

    assert db.undo(conn).label == "Add Code"
    assert db.list_codes(conn) == []
    assert db.redo(conn).label == "Add Code"
    assert db.list_codes(conn) == [code]


def test_nothing_to_undo_or_redo_returns_none():
    conn = db.connect(":memory:")
    assert db.undo(conn) is None
    assert db.redo(conn) is None


def test_changes_outside_a_step_are_not_recorded():
    conn = db.connect(":memory:")
    db.create_code(conn, "Housekeeping")
    assert db.peek_undo(conn) is None


def test_a_step_that_changes_nothing_is_dropped_and_keeps_redo():
    conn = db.connect(":memory:")
    _step(conn, "Add Code", lambda: db.create_code(conn, "Theme"))
    db.undo(conn)

    _step(conn, "Nothing", lambda: None)

    assert db.peek_undo(conn) is None
    assert db.peek_redo(conn).label == "Add Code"


def test_a_new_change_clears_redo():
    conn = db.connect(":memory:")
    _step(conn, "Add A", lambda: db.create_code(conn, "A"))
    db.undo(conn)
    _step(conn, "Add B", lambda: db.create_code(conn, "B"))

    assert db.peek_redo(conn) is None
    assert [c.name for c in db.list_codes(conn)] == ["B"]


def test_undoing_a_document_delete_restores_its_cascaded_segments_and_regions():
    conn = db.connect(":memory:")
    doc = db.create_document(
        conn, "doc.pdf", "text\n▭\n", kind=db.DOCUMENT_KIND_PDF, source_data=b"%PDF bytes"
    )
    code = db.create_code(conn, "Theme")
    segment = db.create_segment(conn, doc.id, code.id, 0, 4, created_by="ana")
    region = db.create_region(conn, doc.id, 0, 5, [(0.1, 0.2), (0.3, 0.2), (0.3, 0.4)])

    _step(conn, "Delete Document", lambda: db.delete_document(conn, doc.id))
    assert db.list_all_segments(conn) == []

    db.undo(conn)
    # Restoring the document's codings counts as an edit, so only its last
    # edit date may differ.
    restored = db.get_document(conn, doc.id)
    assert dataclasses.replace(restored, updated_at=None) == dataclasses.replace(
        doc, updated_at=None
    )
    assert db.list_all_segments(conn) == [segment]
    assert db.list_regions_for_document(conn, doc.id) == [region]


def test_undoing_a_code_delete_restores_its_place_children_and_segments():
    conn = db.connect(":memory:")
    doc = db.create_document(conn, "doc.txt", "hello world")
    parent = db.create_code(conn, "Parent")
    child = db.create_code(conn, "Child", parent_id=parent.id)
    segment = db.create_segment(conn, doc.id, parent.id, 0, 5)

    _step(conn, "Delete Code", lambda: db.delete_code(conn, parent.id))
    assert db.get_code(conn, child.id).parent_id is None

    db.undo(conn)
    assert db.list_codes(conn) == [parent, child]
    assert db.list_all_segments(conn) == [segment]


def test_undoing_a_merge_of_codes_restores_both():
    conn = db.connect(":memory:")
    doc = db.create_document(conn, "doc.txt", "hello world")
    keep = db.create_code(conn, "Keep")
    gone = db.create_code(conn, "Gone")
    db.create_segment(conn, doc.id, gone.id, 0, 5)
    before = db.list_all_segments(conn)

    _step(conn, "Merge Codes", lambda: db.merge_codes(conn, keep.id, gone.id))
    db.undo(conn)

    assert db.list_codes(conn) == [keep, gone]
    assert db.list_all_segments(conn) == before


def test_a_burst_of_edits_keeps_only_the_first_old_value():
    conn = db.connect(":memory:")
    doc = db.create_document(conn, "doc.txt", "a")

    def type_letters():
        for content in ("ab", "abc", "abcd"):
            db.update_document_content(conn, doc.id, content)

    _step(conn, "Edit Text", type_letters)
    entries = conn.execute("SELECT COUNT(*) FROM history_entries").fetchone()[0]
    assert entries == 1

    db.undo(conn)
    assert db.get_document(conn, doc.id).content == "a"
    db.redo(conn)
    assert db.get_document(conn, doc.id).content == "abcd"


def test_history_is_limited_to_the_newest_steps():
    conn = db.connect(":memory:")
    for name in "ABCDE":
        db.begin_history_step(conn, f"Add {name}")
        db.create_code(conn, name)
        db.end_history_step(conn, limit=3)

    assert db.count_history_steps(conn, db.HISTORY_UNDO) == 3
    while db.undo(conn):
        pass
    assert [c.name for c in db.list_codes(conn)] == ["A", "B"]


def test_history_persists_in_the_project_file(tmp_path):
    path = tmp_path / "project.sqlite"
    conn = db.connect(path)
    _step(conn, "Add Code", lambda: db.create_code(conn, "Theme"))
    conn.close()

    conn = db.connect(path)
    assert db.peek_undo(conn).label == "Add Code"
    db.undo(conn)
    conn.close()

    conn = db.connect(path)
    assert db.list_codes(conn) == []
    assert db.peek_redo(conn).label == "Add Code"


def test_a_step_left_open_by_a_crash_stops_recording_on_reopen(tmp_path):
    path = tmp_path / "project.sqlite"
    conn = db.connect(path)
    db.begin_history_step(conn, "Interrupted")
    db.create_code(conn, "Theme")
    conn.close()

    conn = db.connect(path)
    assert db.history_recording_step(conn) is None
    db.create_code(conn, "Unrecorded")
    db.undo(conn)
    assert [c.name for c in db.list_codes(conn)] == ["Unrecorded"]


def test_undo_survives_a_column_added_after_the_step(tmp_path):
    """Logged inserts name their columns, so a later migration can't break them."""
    conn = db.connect(":memory:")
    code = db.create_code(conn, "Theme")
    _step(conn, "Delete Code", lambda: db.delete_code(conn, code.id))
    conn.execute("ALTER TABLE codes ADD COLUMN extra TEXT")
    db.init_db(conn)

    db.undo(conn)
    assert conn.execute("SELECT name FROM codes WHERE id = ?", (code.id,)).fetchone()[0] == "Theme"


# -- The window --------------------------------------------------------------


def _window_with_document(qtbot, tmp_path, content="Hello frustrating world."):
    window = MainWindow()
    qtbot.addWidget(window)
    window.create_project(tmp_path / "project.sqlite")
    doc_path = tmp_path / "doc.txt"
    doc_path.write_text(content, encoding="utf-8")
    window.import_document(doc_path)
    window.document_list.setCurrentRow(0)
    return window


def _segments(window):
    return db.list_segments_for_document(window.conn, window._current_document_id)


def test_undo_and_redo_applying_a_code(qtbot, tmp_path):
    window = _window_with_document(qtbot, tmp_path)
    code = window.add_code("Frustration")
    window.apply_segment(code.id, 6, 17)

    assert window.undo_action.text() == "&Undo Apply Code"
    window.undo()
    assert _segments(window) == []
    assert window.redo_action.text() == "&Redo Apply Code"
    assert window.viewer.extraSelections()[-1:] != []  # highlights refreshed

    window.redo()
    assert [(s.start_offset, s.end_offset) for s in _segments(window)] == [(6, 17)]


def test_adding_and_applying_a_new_code_undoes_as_one(qtbot, tmp_path):
    window = _window_with_document(qtbot, tmp_path)
    window.viewer.select_range(6, 17)

    window._create_and_apply_new_code("Frustration")
    assert len(_segments(window)) == 1

    window.undo()
    assert _segments(window) == []
    assert db.list_codes(window.conn) == []
    assert window.code_tree.topLevelItemCount() == 0


def test_undo_import_removes_the_document_and_redo_brings_it_back(qtbot, tmp_path):
    window = _window_with_document(qtbot, tmp_path)
    assert window.undo_action.text() == "&Undo Import Document"

    window.undo()
    assert window.document_list.count() == 0
    assert window.viewer.toPlainText() == ""

    window.redo()
    assert window.document_list.count() == 1


def test_undo_reimport_restores_the_old_text_and_its_codes(qtbot, tmp_path):
    window = _window_with_document(qtbot, tmp_path, "Old text here.")
    code = window.add_code("Theme")
    window.apply_segment(code.id, 0, 3)
    (tmp_path / "doc.txt").write_text("New text.", encoding="utf-8")
    window.import_document(tmp_path / "doc.txt", overwrite=True)

    window.undo()

    assert window.document_list.count() == 1
    window.document_list.setCurrentRow(0)
    assert window.viewer.toPlainText() == "Old text here."
    assert [(s.start_offset, s.end_offset) for s in _segments(window)] == [(0, 3)]


def test_undo_delete_document_brings_back_its_segments(qtbot, tmp_path):
    window = _window_with_document(qtbot, tmp_path)
    code = window.add_code("Theme")
    window.apply_segment(code.id, 0, 5)
    doc_id = window._current_document_id

    window.delete_document(doc_id)
    window.undo()

    assert db.get_document(window.conn, doc_id) is not None
    assert len(db.list_segments_for_document(window.conn, doc_id)) == 1


def test_undo_codebook_edits(qtbot, tmp_path):
    window = _window_with_document(qtbot, tmp_path)
    parent = window.add_code("Parent")
    child = window.add_code("Child")
    window.reparent_code(child.id, parent.id)
    window.rename_code(child.id, "Renamed")

    window.undo()
    assert db.get_code(window.conn, child.id).name == "Child"
    window.undo()
    assert db.get_code(window.conn, child.id).parent_id is None
    # The move's recolor is undone with it.
    assert db.get_code(window.conn, child.id).color == child.color


def test_an_insert_mode_session_undoes_as_one_step(qtbot, tmp_path):
    window = _window_with_document(qtbot, tmp_path, "Hello world.")
    window.show()
    code = window.add_code("Theme")
    window.apply_segment(code.id, 6, 11)  # "world"
    window.viewer.setFocus()
    qtbot.waitUntil(lambda: window.viewer.hasFocus())
    cursor = window.viewer.textCursor()
    cursor.setPosition(0)
    window.viewer.setTextCursor(cursor)

    window.viewer.enter_insert_mode()
    QTest.keyClicks(window.viewer, "Oh, ")
    window.viewer.exit_insert_mode()
    assert window.viewer.toPlainText() == "Oh, Hello world."
    assert [(s.start_offset, s.end_offset) for s in _segments(window)] == [(10, 15)]

    window.undo()
    assert window.viewer.toPlainText() == "Hello world."
    assert db.get_document(window.conn, window._current_document_id).content == "Hello world."
    assert [(s.start_offset, s.end_offset) for s in _segments(window)] == [(6, 11)]
    assert window.undo_action.text() == "&Undo Apply Code"


def test_u_and_ctrl_r_undo_and_redo_from_the_document_pane(qtbot, tmp_path):
    window = _window_with_document(qtbot, tmp_path)
    window.show()
    code = window.add_code("Theme")
    window.apply_segment(code.id, 0, 5)
    window.viewer.setFocus()
    qtbot.waitUntil(lambda: window.viewer.hasFocus())

    QTest.keyClick(window.viewer, Qt.Key_U)
    assert _segments(window) == []

    QTest.keyClick(window.viewer, Qt.Key_R, Qt.ControlModifier)
    assert len(_segments(window)) == 1

    # The physical Ctrl key on macOS arrives as MetaModifier.
    QTest.keyClick(window.viewer, Qt.Key_U)
    QTest.keyClick(window.viewer, Qt.Key_R, Qt.MetaModifier)
    assert len(_segments(window)) == 1


def test_u_types_a_letter_in_insert_mode(qtbot, tmp_path):
    window = _window_with_document(qtbot, tmp_path, "")
    window.show()
    window.viewer.setFocus()
    qtbot.waitUntil(lambda: window.viewer.hasFocus())

    window.viewer.enter_insert_mode()
    QTest.keyClicks(window.viewer, "u")

    assert window.viewer.mode == VimTextViewer.INSERT
    assert window.viewer.toPlainText() == "u"


def test_undo_creating_a_pdf_region_removes_its_marker(qtbot, tmp_path, write_pdf):
    window = open_pdf(qtbot, tmp_path, write_pdf, pages=[["First page."]])
    before = window.pdf_viewer.toPlainText()
    region = window.create_region(0, [(0.1, 0.3), (0.4, 0.3), (0.4, 0.45), (0.1, 0.45)])
    assert pdf_extract.REGION_MARKER in window.pdf_viewer.toPlainText()

    window.undo()
    assert window.pdf_viewer.toPlainText() == before
    assert db.get_region(window.conn, region.id) is None

    window.redo()
    assert pdf_extract.REGION_MARKER in window.pdf_viewer.toPlainText()
    assert db.get_region(window.conn, region.id) is not None


def test_undo_actions_disabled_without_history(qtbot, tmp_path):
    window = MainWindow()
    qtbot.addWidget(window)
    assert not window.undo_action.isEnabled()
    window.create_project(tmp_path / "project.sqlite")
    assert not window.undo_action.isEnabled()
    assert not window.redo_action.isEnabled()
    window.add_code("Theme")
    assert window.undo_action.isEnabled()


def test_history_limit_is_a_saved_preference(qtbot, tmp_path):
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.history_limit == db.DEFAULT_HISTORY_LIMIT

    window.set_history_limit(2)
    window.create_project(tmp_path / "project.sqlite")
    for name in "ABC":
        window.add_code(name)
    assert db.count_history_steps(window.conn, db.HISTORY_UNDO) == 2

    other = MainWindow()
    qtbot.addWidget(other)
    assert other.history_limit == 2


def test_preferences_dialog_reports_the_history_limit(qtbot):
    dialog = PreferencesDialog(dark_mode=False, font_scale_percent=100, history_limit=40)
    qtbot.addWidget(dialog)
    assert dialog.history_limit_spinbox.value() == 40
    with qtbot.waitSignal(dialog.historyLimitChanged) as signal:
        dialog.history_limit_spinbox.setValue(25)
    assert signal.args == [25]


def test_undo_history_reopens_with_the_project(qtbot, tmp_path):
    window = _window_with_document(qtbot, tmp_path)
    window.add_code("Theme")
    path = window.project_path
    window.close_project()

    window.open_project(path)
    assert window.undo_action.text() == "&Undo Add Code"
    window.undo()
    assert db.list_codes(window.conn) == []


def test_undo_shortcuts_are_documented():
    keys = {key for _section, shortcuts in SHORTCUT_SECTIONS for key, _ in shortcuts}
    assert {"u", "Ctrl+R", "Ctrl+Z", "Ctrl+Shift+Z"} <= keys


def _scrolled_window(qtbot, tmp_path):
    """A long document, scrolled down, with the cursor partway through it."""
    content = "".join(f"Line {n} of a long document.\n" for n in range(300))
    window = _window_with_document(qtbot, tmp_path, content)
    window.show()
    window.resize(800, 400)
    window.viewer.setFocus()
    qtbot.waitUntil(lambda: window.viewer.hasFocus())
    position = content.index("Line 150 ")
    cursor = window.viewer.textCursor()
    cursor.setPosition(position + 3)
    window.viewer.setTextCursor(cursor)
    window.viewer.centerCursor()
    assert window.viewer.verticalScrollBar().value() > 0
    return window, position


def test_u_moves_neither_the_cursor_nor_the_viewport(qtbot, tmp_path):
    window, position = _scrolled_window(qtbot, tmp_path)
    code = window.add_code("Theme")
    window.apply_segment(code.id, position, position + 8)
    scroll = window.viewer.verticalScrollBar().value()
    cursor_position = window.viewer.textCursor().position()

    QTest.keyClick(window.viewer, Qt.Key_U)

    assert _segments(window) == []
    assert window.viewer.textCursor().position() == cursor_position
    assert window.viewer.verticalScrollBar().value() == scroll

    QTest.keyClick(window.viewer, Qt.Key_R, Qt.ControlModifier)

    assert len(_segments(window)) == 1
    assert window.viewer.textCursor().position() == cursor_position
    assert window.viewer.verticalScrollBar().value() == scroll


def test_undoing_typed_text_moves_neither_the_cursor_nor_the_viewport(qtbot, tmp_path):
    window, position = _scrolled_window(qtbot, tmp_path)
    window.viewer.enter_insert_mode()
    QTest.keyClicks(window.viewer, "XYZ")
    window.viewer.exit_insert_mode()
    scroll = window.viewer.verticalScrollBar().value()
    cursor_position = window.viewer.textCursor().position()

    QTest.keyClick(window.viewer, Qt.Key_U)

    assert "XYZ" not in window.viewer.toPlainText()
    assert window.viewer.textCursor().position() == cursor_position
    assert window.viewer.verticalScrollBar().value() == scroll
