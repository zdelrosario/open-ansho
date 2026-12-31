"""Edit > Show Edit History: the step list and its readable summaries."""

import subprocess
import sys

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest

from openansho import db, history_summary
from openansho.ui.history_dialog import UNDONE_TEXT_COLOR, EditHistoryDialog, EditHistoryRow
from openansho.ui.main_window import (
    HISTORY_LIMIT_KEY,
    SETTINGS_APPLICATION,
    SETTINGS_ORGANIZATION,
    MainWindow,
)
from test_pdf_viewer import open_pdf

FIGURE = [(0.1, 0.3), (0.4, 0.3), (0.4, 0.45), (0.1, 0.45)]


@pytest.fixture(autouse=True)
def _reset_history_limit(qapp):
    settings = QSettings(SETTINGS_ORGANIZATION, SETTINGS_APPLICATION)
    settings.remove(HISTORY_LIMIT_KEY)
    yield
    settings.remove(HISTORY_LIMIT_KEY)


def _window(qtbot, tmp_path, content="Hello frustrating world."):
    window = MainWindow()
    qtbot.addWidget(window)
    window.create_project(tmp_path / "project.sqlite")
    (tmp_path / "doc.txt").write_text(content, encoding="utf-8")
    window.import_document(tmp_path / "doc.txt")
    window.document_list.setCurrentRow(0)
    return window


def _latest(window) -> str:
    return window.edit_history()[0].summary


# -- Ordering ------------------------------------------------------------------


def test_steps_list_newest_first_with_undone_edits_leading():
    conn = db.connect(":memory:")
    for name in "ABCD":
        db.begin_history_step(conn, f"Add {name}")
        db.create_code(conn, name)
        db.end_history_step(conn)
    db.undo(conn)  # D
    db.undo(conn)  # C

    steps = db.list_history_steps(conn)
    assert [(s.label, s.stack) for s in steps] == [
        ("Add D", db.HISTORY_REDO),
        ("Add C", db.HISTORY_REDO),
        ("Add B", db.HISTORY_UNDO),
        ("Add A", db.HISTORY_UNDO),
    ]


def test_undo_and_redo_keep_the_time_of_the_edit():
    conn = db.connect(":memory:")
    db.begin_history_step(conn, "Add")
    db.create_code(conn, "A")
    db.end_history_step(conn)
    made_at = db.peek_undo(conn).created_at

    db.undo(conn)
    assert db.peek_redo(conn).created_at == made_at
    db.redo(conn)
    assert db.peek_undo(conn).created_at == made_at


def test_edit_history_rows_mark_undone_edits(qtbot, tmp_path):
    window = _window(qtbot, tmp_path)
    window.add_code("Theme")
    window.undo()

    rows = window.edit_history()
    assert [(r.label, r.undone) for r in rows] == [
        ("Add Code", True),
        ("Import Document", False),
    ]
    # The summary still describes the edit, not its undoing.
    assert rows[0].summary == "Added code “Theme”"


# -- Summaries -----------------------------------------------------------------


def test_summary_of_importing_and_coding(qtbot, tmp_path):
    window = _window(qtbot, tmp_path)
    assert _latest(window) == "Imported “doc.txt”"

    code = window.add_code("Frustration")
    assert _latest(window) == "Added code “Frustration”"

    window.apply_segment(code.id, 6, 17)
    assert _latest(window) == "Applied “Frustration” to “frustrating” in “doc.txt”"

    window.viewer.select_range(6, 17)
    window._delete_segments_in_viewer_selection()
    assert _latest(window) == "Removed “Frustration” from “frustrating” in “doc.txt”"


def test_summary_of_adding_and_applying_a_new_code(qtbot, tmp_path):
    window = _window(qtbot, tmp_path)
    window.viewer.select_range(18, 23)
    window._create_and_apply_new_code("Place")
    assert _latest(window) == "Added code “Place”; applied “Place” to “world” in “doc.txt”"


def test_summary_of_codebook_edits(qtbot, tmp_path):
    window = _window(qtbot, tmp_path)
    parent = window.add_code("Emotion")
    child = window.add_code("Anger", parent_id=parent.id)
    assert _latest(window) == "Added code “Anger” under “Emotion”"

    window.rename_code(child.id, "Fury")
    assert _latest(window) == "Renamed “Anger” to “Fury”"

    window.reparent_code(child.id, None)
    assert _latest(window) == "Moved “Fury” to the top level"

    window.reparent_code(child.id, parent.id)
    assert _latest(window) == "Moved “Fury” under “Emotion”"

    window.edit_code_description(parent.id, "Feelings")
    assert _latest(window) == "Edited the description of “Emotion”"

    window.set_code_base_color(parent.id, "#757575")
    assert _latest(window) == "Changed the color of “Emotion”"


def test_summary_of_deleting_a_code_counts_its_codings(qtbot, tmp_path):
    window = _window(qtbot, tmp_path)
    code = window.add_code("Theme")
    window.apply_segment(code.id, 0, 5)
    window.apply_segment(code.id, 6, 17)

    window.delete_code(code.id)
    assert _latest(window) == "Deleted code “Theme” and its 2 codings"


def test_summary_of_merging_codes(qtbot, tmp_path):
    window = _window(qtbot, tmp_path)
    keep = window.add_code("Keep")
    gone = window.add_code("Gone")
    window.apply_segment(gone.id, 0, 5)

    window.merge_codes(keep.id, gone.id)
    assert _latest(window) == "Merged “Gone” into “Keep”"


def test_summary_names_a_parent_deleted_since(qtbot, tmp_path):
    window = _window(qtbot, tmp_path)
    parent = window.add_code("Emotion")
    child = window.add_code("Anger")
    window.reparent_code(child.id, parent.id)
    window.delete_code(parent.id)

    summaries = [row.summary for row in window.edit_history()]
    assert "Moved “Anger” under “Emotion”" in summaries


def test_summary_of_reimporting_and_deleting_documents(qtbot, tmp_path):
    window = _window(qtbot, tmp_path)
    code = window.add_code("Theme")
    window.apply_segment(code.id, 0, 5)

    (tmp_path / "doc.txt").write_text("New text.", encoding="utf-8")
    window.import_document(tmp_path / "doc.txt", overwrite=True)
    assert _latest(window) == "Re-imported “doc.txt”, dropping its 1 coding"

    window.apply_segment(code.id, 0, 3)
    window.delete_document(window._current_document_id)
    assert _latest(window) == "Deleted document “doc.txt” and its 1 coding"


def test_summary_of_an_insert_mode_session(qtbot, tmp_path):
    window = _window(qtbot, tmp_path, "Hello world.")
    window.viewer.enter_insert_mode()
    cursor = window.viewer.textCursor()
    cursor.setPosition(5)
    window.viewer.setTextCursor(cursor)
    for letter in ", dear":
        window.viewer.textCursor().insertText(letter)
    window.viewer.exit_insert_mode()

    assert _latest(window) == "Typed 6 characters into “doc.txt”"


def test_summary_of_deleting_coded_text(qtbot, tmp_path):
    window = _window(qtbot, tmp_path, "Hello world.")
    code = window.add_code("Theme")
    window.apply_segment(code.id, 6, 11)
    window.viewer.enter_insert_mode()
    cursor = window.viewer.textCursor()
    cursor.setPosition(6)
    cursor.setPosition(11, cursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()
    window.viewer.exit_insert_mode()

    assert _latest(window) == "Deleted 5 characters from “doc.txt”, removing 1 coding"


def test_summary_of_drawing_and_deleting_a_region(qtbot, tmp_path, write_pdf):
    window = open_pdf(qtbot, tmp_path, write_pdf, pages=[["First page."], ["Second page."]])
    region = window.create_region(1, FIGURE)
    assert _latest(window) == "Drew a region on page 2 of “doc.pdf”"

    code = window.add_code("Figure")
    window.select_region(region.id)
    window._apply_code_to_viewer_selection(code.id)
    assert _latest(window) == "Applied “Figure” to a region in “doc.pdf”"

    window.delete_region(region.id)
    assert _latest(window) == "Deleted a region on page 2 of “doc.pdf” and its 1 coding"


def test_summary_of_many_codings_becomes_a_count():
    step = db.HistoryStep(1, db.HISTORY_UNDO, "Merge Project", None, "2026-01-01T00:00:00+00:00")
    entries = [
        db.HistoryEntry(
            seq=n,
            operation="insert",
            table_name="segments",
            row_id=n,
            detail={"row": {"code_id": n, "document_id": 1, "code_name": f"C{n}", "text": "x"}},
        )
        for n in range(5)
    ]
    assert history_summary.describe_step(step, entries) == "Added 5 codings"


def test_a_step_recorded_before_descriptions_existed():
    step = db.HistoryStep(1, db.HISTORY_UNDO, "Apply Code", None, "2026-01-01T00:00:00+00:00")
    entries = [db.HistoryEntry(seq=1, operation=None, table_name=None, row_id=None, detail=None)]
    assert history_summary.describe_step(step, entries) == "No details recorded"


def test_history_summary_imports_no_qt():
    code = (
        "import sys, openansho.history_summary; "
        "assert not [m for m in sys.modules if m.startswith('PySide6')]"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


# -- The dialog and menu ---------------------------------------------------------


def test_dialog_lists_rows_and_greys_undone_ones(qtbot):
    rows = [
        EditHistoryRow("2026-12-31 10:01", "Add Code", "Added code “B”", True),
        EditHistoryRow("2026-12-31 10:00", "Add Code", "Added code “A”", False),
    ]
    dialog = EditHistoryDialog(rows)
    qtbot.addWidget(dialog)

    assert dialog.tree.topLevelItemCount() == 2
    first = dialog.tree.topLevelItem(0)
    assert first.text(1) == "Add Code (undone)"
    assert first.text(2) == "Added code “B”"
    assert first.font(0).italic()
    assert not dialog.tree.topLevelItem(1).font(0).italic()


def test_show_edit_history_menu_item_needs_a_project(qtbot, tmp_path):
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.show_edit_history_action.isEnabled() is False
    window.create_project(tmp_path / "project.sqlite")
    assert window.show_edit_history_action.isEnabled()
    assert window.show_edit_history_action in window.undo_action.associatedObjects()[0].actions()


def _greyed(dialog) -> list[bool]:
    return [
        dialog.tree.topLevelItem(i).font(0).italic()
        and dialog.tree.topLevelItem(i).foreground(0).color() == UNDONE_TEXT_COLOR
        for i in range(dialog.tree.topLevelItemCount())
    ]


def _open_history_dialog(window, monkeypatch) -> EditHistoryDialog:
    """Run Edit > Show Edit History, keeping hold of the dialog instead of
    letting its modal loop block the test."""
    opened = []
    monkeypatch.setattr(EditHistoryDialog, "exec", lambda self: opened.append(self))
    window._on_show_edit_history()
    return opened[0]


def test_dialog_buttons_undo_and_redo_and_regrey_the_list(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path)
    window.add_code("A")
    window.add_code("B")
    dialog = _open_history_dialog(window, monkeypatch)
    # Newest first: Add B, Add A, Import Document.
    assert _greyed(dialog) == [False, False, False]
    assert dialog.undo_button.text() == "Undo Add Code"
    assert not dialog.redo_button.isEnabled()

    dialog.undo_button.click()
    assert [c.name for c in db.list_codes(window.conn)] == ["A"]
    assert _greyed(dialog) == [True, False, False]

    dialog.undo_button.click()
    assert _greyed(dialog) == [True, True, False]
    assert dialog.redo_button.isEnabled()

    dialog.redo_button.click()
    assert [c.name for c in db.list_codes(window.conn)] == ["A"]
    assert _greyed(dialog) == [True, False, False]
    # The main window followed along.
    assert window.undo_action.text() == "&Undo Add Code"
    assert window.code_tree.topLevelItemCount() == 1


def test_dialog_buttons_track_what_is_left(qtbot):
    dialog = EditHistoryDialog(
        [
            EditHistoryRow("10:02", "Delete Code", "…", True),
            EditHistoryRow("10:01", "Rename Code", "…", True),
            EditHistoryRow("10:00", "Add Code", "…", False),
        ]
    )
    qtbot.addWidget(dialog)
    # The next redo is the oldest undone edit; the next undo the newest kept.
    assert dialog.redo_button.text() == "Redo Rename Code"
    assert dialog.undo_button.text() == "Undo Add Code"

    dialog.set_rows([EditHistoryRow("10:00", "Add Code", "…", True)])
    assert not dialog.undo_button.isEnabled()
    assert dialog.undo_button.text() == "Undo"

    dialog.set_rows([])
    assert not dialog.redo_button.isEnabled()
    assert dialog.intro_label.text() == "No edits recorded yet."


def test_dialog_buttons_keep_their_shortcuts_through_relabeling(qtbot):
    dialog = EditHistoryDialog([EditHistoryRow("10:00", "Add Code", "…", False)])
    qtbot.addWidget(dialog)
    dialog.set_rows([EditHistoryRow("10:00", "Rename Code", "…", True)])

    assert dialog.undo_button.shortcut() == QKeySequence("Ctrl+Z")
    assert dialog.redo_button.shortcut() == QKeySequence("Ctrl+Shift+Z")


def test_ctrl_z_and_ctrl_shift_z_in_the_dialog(qtbot, tmp_path, monkeypatch):
    """The main window's Edit menu carries the same keys; with the dialog in
    front, the dialog's buttons must be the ones that answer (once each).
    Keys go through the window handle, as in test_font_scale: QTest's
    widget-level delivery skips the shortcut map."""
    window = _window(qtbot, tmp_path)
    window.show()
    window.add_code("A")
    window.add_code("B")
    dialog = _open_history_dialog(window, monkeypatch)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.activateWindow()
    qtbot.waitUntil(dialog.isActiveWindow)
    handle = dialog.windowHandle()

    def names():
        return [c.name for c in db.list_codes(window.conn)]

    # A button's shortcut animates a click, which lands a moment later.
    QTest.keyClick(handle, Qt.Key_Z, Qt.ControlModifier)
    qtbot.waitUntil(lambda: names() == ["A"])
    assert _greyed(dialog) == [True, False, False]

    QTest.keyClick(handle, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    qtbot.waitUntil(lambda: names() == ["A", "B"])
    assert _greyed(dialog) == [False, False, False]
    # And only once each: nothing further was undone or redone behind it.
    qtbot.wait(300)
    assert names() == ["A", "B"]
    assert window.undo_action.text() == "&Undo Add Code"
    assert not window.redo_action.isEnabled()
