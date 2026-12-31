"""The document pane's columns (name, last edit, segment count) and its sorting."""

import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView

from openansho import db
from openansho.ui.document_list import (
    COLUMN_NAME,
    COLUMN_SEGMENTS,
    COLUMN_UPDATED,
    DocumentList,
    DocumentRow,
    format_updated,
)
from openansho.ui.main_window import MainWindow


def _names(document_list) -> list[str]:
    return [document_list.item(row).text() for row in range(document_list.count())]


# -- Database -----------------------------------------------------------------


def test_new_document_is_last_edited_when_imported():
    conn = db.connect(":memory:")
    doc = db.create_document(conn, "a.txt", "text")
    assert doc.updated_at == doc.created_at


def _backdate(conn, doc_id):
    conn.execute("UPDATE documents SET updated_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (doc_id,))


def test_coding_and_uncoding_bump_last_edited():
    conn = db.connect(":memory:")
    doc = db.create_document(conn, "a.txt", "some text")
    code = db.create_code(conn, "Theme")

    _backdate(conn, doc.id)
    segment = db.create_segment(conn, doc.id, code.id, 0, 4)
    assert db.get_document(conn, doc.id).updated_at > "2001"

    _backdate(conn, doc.id)
    db.delete_segment(conn, segment.id)
    assert db.get_document(conn, doc.id).updated_at > "2001"


def test_editing_text_bumps_last_edited_but_other_documents_stay():
    conn = db.connect(":memory:")
    doc = db.create_document(conn, "a.txt", "some text")
    other = db.create_document(conn, "b.txt", "other text")
    _backdate(conn, doc.id)
    _backdate(conn, other.id)

    db.update_document_content(conn, doc.id, "changed text")

    assert db.get_document(conn, doc.id).updated_at > "2001"
    assert db.get_document(conn, other.id).updated_at == "2000-01-01T00:00:00+00:00"


def test_last_edited_is_not_an_undo_step_of_its_own():
    conn = db.connect(":memory:")
    doc = db.create_document(conn, "a.txt", "some text")
    db.begin_history_step(conn, "Touch")
    _backdate(conn, doc.id)
    db.end_history_step(conn)
    assert db.peek_undo(conn) is None


def test_count_segments_by_document_counts_every_coder():
    conn = db.connect(":memory:")
    a = db.create_document(conn, "a.txt", "some text")
    b = db.create_document(conn, "b.txt", "some text")
    db.create_document(conn, "c.txt", "some text")
    code = db.create_code(conn, "Theme")
    db.create_segment(conn, a.id, code.id, 0, 4, created_by="ana")
    db.create_segment(conn, a.id, code.id, 5, 9, created_by="ben")
    db.create_segment(conn, b.id, code.id, 0, 4, created_by="ana")

    assert db.count_segments_by_document(conn) == {a.id: 2, b.id: 1}


def test_old_project_gets_last_edited_from_its_newest_coding(tmp_path):
    path = tmp_path / "old.sqlite"
    raw = sqlite3.connect(path)
    raw.executescript(
        """
        CREATE TABLE documents (id INTEGER PRIMARY KEY, name TEXT NOT NULL,
            content TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE codes (id INTEGER PRIMARY KEY, name TEXT NOT NULL,
            parent_id INTEGER REFERENCES codes(id) ON DELETE CASCADE,
            color TEXT, created_at TEXT NOT NULL);
        CREATE TABLE segments (id INTEGER PRIMARY KEY,
            document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            code_id INTEGER NOT NULL REFERENCES codes(id) ON DELETE CASCADE,
            start_offset INTEGER NOT NULL, end_offset INTEGER NOT NULL, memo TEXT,
            created_at TEXT NOT NULL);
        INSERT INTO documents VALUES (1, 'coded.txt', 'text', '2020-01-01T00:00:00+00:00');
        INSERT INTO documents VALUES (2, 'plain.txt', 'text', '2020-02-01T00:00:00+00:00');
        INSERT INTO codes VALUES (1, 'Theme', NULL, NULL, '2020-01-01T00:00:00+00:00');
        INSERT INTO segments VALUES (1, 1, 1, 0, 2, NULL, '2021-06-01T00:00:00+00:00');
        """
    )
    raw.commit()
    raw.close()

    conn = db.connect(path)

    assert db.get_document(conn, 1).updated_at == "2021-06-01T00:00:00+00:00"
    assert db.get_document(conn, 2).updated_at == "2020-02-01T00:00:00+00:00"


# -- Widget -------------------------------------------------------------------


def _rows():
    return [
        DocumentRow(1, "beta.txt", "2024-03-01T00:00:00+00:00", 5),
        DocumentRow(2, "Alpha.txt", "2024-01-01T00:00:00+00:00", 9),
        DocumentRow(3, "gamma.txt", "2024-02-01T00:00:00+00:00", 0),
    ]


def test_rows_show_three_columns_in_import_order(qtbot):
    document_list = DocumentList()
    qtbot.addWidget(document_list)
    document_list.set_documents(_rows())

    assert document_list.columnCount() == 3
    assert _names(document_list) == ["beta.txt", "Alpha.txt", "gamma.txt"]
    first = document_list.item(0)
    assert first.text(COLUMN_UPDATED) == format_updated("2024-03-01T00:00:00+00:00")
    assert first.text(COLUMN_SEGMENTS) == "5"


def test_clicking_a_header_sorts_and_clicking_again_reverses(qtbot):
    document_list = DocumentList()
    qtbot.addWidget(document_list)
    document_list.set_documents(_rows())

    document_list.header().sectionClicked.emit(COLUMN_NAME)
    assert _names(document_list) == ["Alpha.txt", "beta.txt", "gamma.txt"]
    document_list.header().sectionClicked.emit(COLUMN_NAME)
    assert _names(document_list) == ["gamma.txt", "beta.txt", "Alpha.txt"]

    # Dates and counts start with the newest / the most.
    document_list.header().sectionClicked.emit(COLUMN_UPDATED)
    assert _names(document_list) == ["beta.txt", "gamma.txt", "Alpha.txt"]
    document_list.header().sectionClicked.emit(COLUMN_UPDATED)
    assert _names(document_list) == ["Alpha.txt", "gamma.txt", "beta.txt"]

    document_list.header().sectionClicked.emit(COLUMN_SEGMENTS)
    assert _names(document_list) == ["Alpha.txt", "beta.txt", "gamma.txt"]
    document_list.header().sectionClicked.emit(COLUMN_SEGMENTS)
    assert _names(document_list) == ["gamma.txt", "beta.txt", "Alpha.txt"]
    assert document_list.header().sortIndicatorSection() == COLUMN_SEGMENTS
    assert document_list.header().sortIndicatorOrder() == Qt.AscendingOrder


def test_sort_holds_when_rows_are_updated_and_selection_stays(qtbot):
    document_list = DocumentList()
    qtbot.addWidget(document_list)
    document_list.set_documents(_rows())
    document_list.sort_by(COLUMN_SEGMENTS)
    document_list.setCurrentRow(2)  # gamma.txt, with no segments
    changes = []
    document_list.currentItemChanged.connect(lambda *_: changes.append(1))

    rows = _rows()
    rows[2] = DocumentRow(3, "gamma.txt", rows[2].updated_at, 20)
    document_list.update_documents(rows)

    assert _names(document_list) == ["gamma.txt", "Alpha.txt", "beta.txt"]
    assert document_list.currentItem().text() == "gamma.txt"
    assert changes == []


# -- Window -------------------------------------------------------------------


def test_applying_a_code_updates_the_open_documents_count(qtbot, tmp_path):
    window = MainWindow()
    qtbot.addWidget(window)
    window.create_project(tmp_path / "project.sqlite")
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text("Hello frustrating world.", encoding="utf-8")
        window.import_document(tmp_path / name)
    window.document_list.setCurrentRow(0)
    code = window.add_code("Theme")

    window.apply_segment(code.id, 6, 17)
    window.apply_segment(code.id, 0, 5)

    assert window.document_list.item(0).text(COLUMN_SEGMENTS) == "2"
    assert window.document_list.item(1).text(COLUMN_SEGMENTS) == "0"

    # Sorting by count puts the open document's row wherever it belongs,
    # without unloading it.
    window.document_list.sort_by(COLUMN_SEGMENTS, Qt.AscendingOrder)
    assert _names(window.document_list) == ["b.txt", "a.txt"]
    assert window.document_list.currentItem().text() == "a.txt"
    assert window.viewer.toPlainText() == "Hello frustrating world."

    window.undo()
    assert window.document_list.item(1).text(COLUMN_SEGMENTS) == "1"


def _layout_list() -> DocumentList:
    """A `DocumentList` whose columns measure text by its length.

    The widths it fits come from font metrics, and CI's Windows runner has
    no fonts: every name measures 0px there, so a longer name wouldn't widen
    anything. Counting characters keeps the layout rules under test the same
    on every machine.
    """
    document_list = DocumentList()

    def width_by_length(column: int) -> int:
        items = document_list.items()
        return 8 * max((len(item.text(column)) for item in items), default=0)

    document_list.sizeHintForColumn = width_by_length
    return document_list


def _right_edge(document_list, column):
    header = document_list.header()
    return header.sectionPosition(column) + header.sectionSize(column)


def test_segments_sits_against_the_right_edge_and_nothing_scrolls_sideways(qtbot):
    document_list = _layout_list()
    qtbot.addWidget(document_list)
    document_list.resize(400, 300)
    document_list.show()
    document_list.set_documents(_rows())
    header = document_list.header()

    assert document_list.horizontalScrollBarPolicy() == Qt.ScrollBarAlwaysOff
    assert header.sectionResizeMode(COLUMN_NAME) == QHeaderView.Interactive
    assert header.sectionResizeMode(COLUMN_UPDATED) == QHeaderView.Interactive
    assert header.sectionResizeMode(COLUMN_SEGMENTS) == QHeaderView.Fixed
    for width in (400, 250, 600):
        document_list.resize(width, 300)
        qtbot.wait(1)
        assert _right_edge(document_list, COLUMN_SEGMENTS) == document_list.viewport().width()
        assert header.sectionSize(COLUMN_UPDATED) >= header.minimumSectionSize()


def test_name_fits_the_names_until_dragged_and_gives_way_to_a_narrow_pane(qtbot):
    document_list = _layout_list()
    qtbot.addWidget(document_list)
    document_list.resize(600, 300)
    document_list.show()
    header = document_list.header()

    document_list.set_documents(_rows())
    fitted = header.sectionSize(COLUMN_NAME)
    rows = _rows() + [DocumentRow(4, "a much, much longer document name.txt", None, 0)]
    document_list.set_documents(rows)
    assert header.sectionSize(COLUMN_NAME) > fitted
    assert document_list.fits_column_widths

    # What dragging the Name | Last Edited separator does.
    header.resizeSection(COLUMN_NAME, 90)
    assert not document_list.fits_column_widths
    document_list.set_documents(rows)
    document_list.update_documents(rows)
    assert header.sectionSize(COLUMN_NAME) == 90

    # Dragged past the edge, Name stops short of pushing the other columns off.
    header.resizeSection(COLUMN_NAME, 2000)
    assert _right_edge(document_list, COLUMN_SEGMENTS) == document_list.viewport().width()
    assert header.sectionSize(COLUMN_UPDATED) >= header.minimumSectionSize()

    # A pane too narrow for the dragged width squeezes Name, not Segments.
    header.resizeSection(COLUMN_NAME, 200)
    document_list.resize(220, 300)
    qtbot.wait(1)
    assert header.sectionSize(COLUMN_NAME) < 200
    assert _right_edge(document_list, COLUMN_SEGMENTS) == document_list.viewport().width()


def test_dragging_segments_left_edge_widens_it_against_the_right_edge(qtbot):
    document_list = _layout_list()
    qtbot.addWidget(document_list)
    document_list.resize(500, 300)
    document_list.show()
    document_list.set_documents(_rows())
    header = document_list.header()
    name = header.sectionSize(COLUMN_NAME)
    segments = header.sectionSize(COLUMN_SEGMENTS)

    # What dragging the Last Edited | Segments separator 40px left does.
    header.resizeSection(COLUMN_UPDATED, header.sectionSize(COLUMN_UPDATED) - 40)

    assert header.sectionSize(COLUMN_SEGMENTS) == segments + 40
    assert header.sectionSize(COLUMN_NAME) == name
    assert _right_edge(document_list, COLUMN_SEGMENTS) == document_list.viewport().width()
    assert not document_list.fits_column_widths

    # The width holds through refreshes and a wider pane.
    document_list.set_documents(_rows())
    document_list.resize(700, 300)
    qtbot.wait(1)
    assert header.sectionSize(COLUMN_SEGMENTS) == segments + 40
    assert _right_edge(document_list, COLUMN_SEGMENTS) == document_list.viewport().width()

    # Dragged all the way left, it stops before Last Edited vanishes or Name shrinks.
    header.resizeSection(COLUMN_UPDATED, 1)
    assert header.sectionSize(COLUMN_UPDATED) == header.minimumSectionSize()
    assert header.sectionSize(COLUMN_NAME) == name
    assert _right_edge(document_list, COLUMN_SEGMENTS) == document_list.viewport().width()
