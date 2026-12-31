"""SQLite-backed data access layer for OpenAnsho projects.

A project is a single .sqlite file containing documents, a codebook
(codes, possibly nested), and the coded segments linking the two.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DOCUMENT_KIND_TEXT = "text"
DOCUMENT_KIND_PDF = "pdf"

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    kind TEXT,
    source_data BLOB,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS codes (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    parent_id INTEGER REFERENCES codes(id) ON DELETE CASCADE,
    color TEXT,
    color_class TEXT,
    description TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    code_id INTEGER NOT NULL REFERENCES codes(id) ON DELETE CASCADE,
    start_offset INTEGER NOT NULL,
    end_offset INTEGER NOT NULL,
    memo TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS regions (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    text_offset INTEGER NOT NULL,
    x REAL NOT NULL,
    y REAL NOT NULL,
    width REAL NOT NULL,
    height REAL NOT NULL,
    points TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL
);

-- Undo/redo history; see the "Undo history" section below.
CREATE TABLE IF NOT EXISTS history_steps (
    id INTEGER PRIMARY KEY,
    stack TEXT NOT NULL,
    label TEXT NOT NULL,
    document_id INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS history_entries (
    seq INTEGER PRIMARY KEY,
    step_id INTEGER NOT NULL,
    target TEXT,
    statement TEXT NOT NULL,
    operation TEXT,
    table_name TEXT,
    row_id INTEGER,
    detail TEXT
);

CREATE INDEX IF NOT EXISTS history_entries_step ON history_entries (step_id);

CREATE TABLE IF NOT EXISTS history_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    recording_step INTEGER
);

INSERT OR IGNORE INTO history_state (id) VALUES (1);
"""


@dataclass(frozen=True)
class Document:
    id: int
    name: str
    content: str
    created_at: str
    # Both default so a row from a project created before PDF support (where
    # `_migrate` adds the columns as NULL) still builds a Document.
    kind: str | None = None
    source_data: bytes | None = None
    # When the document's text or its coding last changed; kept current by
    # the triggers `_install_touch_triggers` creates, not by Python.
    updated_at: str | None = None

    @property
    def is_pdf(self) -> bool:
        return self.kind == DOCUMENT_KIND_PDF


@dataclass(frozen=True)
class Region:
    """An area of one PDF page, coded like a span of text.

    `text_offset` points at this region's marker character in the owning
    document's `content` (see `pdf_extract.REGION_MARKER`): coding a region
    is an ordinary `segments` row covering that single character, so
    highlights, multi-code stripes, counts and exports need no special case.

    `points` is the region's outline — `[[x, y], ...]` as JSON — and `x`/`y`/
    `width`/`height` its bounding box. Both are fractions of the page's width
    and height, so they survive being rendered at any zoom. A rectangle is
    stored as its four corners, so the rectangle and freehand tools produce
    the same kind of shape and only differ in how the user draws it; use
    `outline()` rather than reading `points` directly, since it falls back to
    the bounding box for a region stored before freehand existed.
    """

    id: int
    document_id: int
    page: int
    text_offset: int
    x: float
    y: float
    width: float
    height: float
    points: str | None
    created_by: str | None
    created_at: str

    def outline(self) -> list[tuple[float, float]]:
        """The region's outline in page fractions, corners included."""
        if self.points:
            return [(float(x), float(y)) for x, y in json.loads(self.points)]
        return [
            (self.x, self.y),
            (self.x + self.width, self.y),
            (self.x + self.width, self.y + self.height),
            (self.x, self.y + self.height),
        ]


@dataclass(frozen=True)
class Code:
    id: int
    name: str
    parent_id: int | None
    color: str | None
    color_class: str | None
    description: str | None
    created_at: str


@dataclass(frozen=True)
class Segment:
    id: int
    document_id: int
    code_id: int
    start_offset: int
    end_offset: int
    memo: str | None
    created_by: str | None
    created_at: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    return conn


def connect_copy(path: str | Path) -> sqlite3.Connection:
    """Open an in-memory copy of the project at `path`.

    `connect` migrates the file it opens, which is a write; reading another
    project (to merge it, say) shouldn't change that project's file, so the
    copy is migrated instead and the original is only ever opened read-only.
    """
    source = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    conn = sqlite3.connect(":memory:")
    try:
        source.backup(conn)
    finally:
        source.close()
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _migrate(conn)
    # Rebuilding the triggers is ~80 DROP/CREATE statements, and Python's
    # sqlite3 runs DDL outside any transaction unless one is open, so each
    # would be its own commit to disk. On Windows that cost about 2 seconds
    # per project opened; one transaction makes it a single commit.
    if not conn.in_transaction:
        conn.execute("BEGIN")
    _install_history_triggers(conn)
    _install_touch_triggers(conn)
    # A step left open by a crash would otherwise keep recording into itself
    # forever; what it already recorded stays undoable.
    conn.execute("UPDATE history_state SET recording_step = NULL")
    conn.commit()


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after a project's initial creation."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(segments)")}
    if "created_by" not in columns:
        conn.execute("ALTER TABLE segments ADD COLUMN created_by TEXT")

    code_columns = {row["name"] for row in conn.execute("PRAGMA table_info(codes)")}
    if "color_class" not in code_columns:
        conn.execute("ALTER TABLE codes ADD COLUMN color_class TEXT")
    if "description" not in code_columns:
        conn.execute("ALTER TABLE codes ADD COLUMN description TEXT")

    region_columns = {row["name"] for row in conn.execute("PRAGMA table_info(regions)")}
    if region_columns and "points" not in region_columns:
        conn.execute("ALTER TABLE regions ADD COLUMN points TEXT")

    history_columns = {row["name"] for row in conn.execute("PRAGMA table_info(history_entries)")}
    for column, kind in (
        ("operation", "TEXT"), ("table_name", "TEXT"), ("row_id", "INTEGER"), ("detail", "TEXT")
    ):
        if column not in history_columns:
            conn.execute(f"ALTER TABLE history_entries ADD COLUMN {column} {kind}")

    document_columns = {row["name"] for row in conn.execute("PRAGMA table_info(documents)")}
    if "kind" not in document_columns:
        conn.execute("ALTER TABLE documents ADD COLUMN kind TEXT")
    if "source_data" not in document_columns:
        conn.execute("ALTER TABLE documents ADD COLUMN source_data BLOB")
    if "updated_at" not in document_columns:
        conn.execute("ALTER TABLE documents ADD COLUMN updated_at TEXT")
        # The best guess at a last edit a project predating the column has:
        # its newest coding, else the import itself.
        conn.execute(
            "UPDATE documents SET updated_at = COALESCE("
            "(SELECT MAX(created_at) FROM segments WHERE document_id = documents.id), "
            "created_at)"
        )


# The same shape `_now()` gives, computed inside SQLite for the triggers below.
_SQL_NOW = "strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now')"


def _install_touch_triggers(conn: sqlite3.Connection) -> None:
    """(Re)create the triggers that keep `documents.updated_at` current.

    A document counts as edited when its text changes or a segment of it is
    added, changed or removed. Region changes always come with an edit to the
    text (their marker character), so they need no trigger of their own.
    Done in SQLite rather than in the write functions so that every path —
    the UI, a merge, an undo replaying raw SQL — keeps the date honest.
    """
    for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'touch\\_%' ESCAPE '\\'"
    ).fetchall():
        conn.execute(f'DROP TRIGGER "{row["name"]}"')
    touch = f"UPDATE documents SET updated_at = {_SQL_NOW} WHERE id = {{r}}.document_id;"
    conn.execute(
        f"""
        CREATE TRIGGER touch_documents_content AFTER UPDATE OF content ON documents
        WHEN old.content IS NOT new.content
        BEGIN
            UPDATE documents SET updated_at = {_SQL_NOW} WHERE id = new.id;
        END
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER touch_segments_insert AFTER INSERT ON segments
        BEGIN {touch.format(r="new")} END
        """
    )
    conn.execute(
        f"""
        CREATE TRIGGER touch_segments_delete AFTER DELETE ON segments
        BEGIN {touch.format(r="old")} END
        """
    )
    # Offsets alone move with every key typed in insert mode, and the edit to
    # the text that moved them has already touched the document.
    conn.execute(
        f"""
        CREATE TRIGGER touch_segments_update
        AFTER UPDATE OF document_id, code_id, memo ON segments
        BEGIN {touch.format(r="old")} {touch.format(r="new")} END
        """
    )


def create_document(
    conn: sqlite3.Connection,
    name: str,
    content: str,
    kind: str = DOCUMENT_KIND_TEXT,
    source_data: bytes | None = None,
) -> Document:
    """Insert a document.

    `source_data` holds the bytes of the file the content was extracted from,
    and is only stored for kinds that need the original to render (PDFs), so
    a project file stays self-contained rather than depending on the imported
    file staying where it was.
    """
    now = _now()
    cur = conn.execute(
        "INSERT INTO documents (name, content, created_at, updated_at, kind, source_data) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (name, content, now, now, kind, source_data),
    )
    conn.commit()
    return get_document(conn, cur.lastrowid)


def get_document(conn: sqlite3.Connection, document_id: int) -> Document | None:
    row = conn.execute(
        "SELECT * FROM documents WHERE id = ?", (document_id,)
    ).fetchone()
    return Document(**row) if row else None


def list_documents(conn: sqlite3.Connection) -> list[Document]:
    rows = conn.execute("SELECT * FROM documents ORDER BY id").fetchall()
    return [Document(**row) for row in rows]


def count_segments_by_document(conn: sqlite3.Connection) -> dict[int, int]:
    """How many segments each document has, every coder's together.

    Documents with none are left out.
    """
    rows = conn.execute(
        "SELECT document_id, COUNT(*) AS n FROM segments GROUP BY document_id"
    ).fetchall()
    return {row["document_id"]: row["n"] for row in rows}


def get_document_by_name(conn: sqlite3.Connection, name: str) -> Document | None:
    row = conn.execute(
        "SELECT * FROM documents WHERE name = ?", (name,)
    ).fetchone()
    return Document(**row) if row else None


def delete_document(conn: sqlite3.Connection, document_id: int) -> None:
    conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))
    conn.commit()


def update_document_content(
    conn: sqlite3.Connection, document_id: int, content: str
) -> Document:
    conn.execute(
        "UPDATE documents SET content = ? WHERE id = ?", (content, document_id)
    )
    conn.commit()
    return get_document(conn, document_id)


def create_code(
    conn: sqlite3.Connection,
    name: str,
    parent_id: int | None = None,
    color: str | None = None,
    color_class: str | None = None,
    description: str | None = None,
) -> Code:
    cur = conn.execute(
        "INSERT INTO codes (name, parent_id, color, color_class, description, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (name, parent_id, color, color_class, description, _now()),
    )
    conn.commit()
    return get_code(conn, cur.lastrowid)


def get_code(conn: sqlite3.Connection, code_id: int) -> Code | None:
    row = conn.execute("SELECT * FROM codes WHERE id = ?", (code_id,)).fetchone()
    return Code(**row) if row else None


def list_codes(conn: sqlite3.Connection) -> list[Code]:
    rows = conn.execute("SELECT * FROM codes ORDER BY id").fetchall()
    return [Code(**row) for row in rows]


def rename_code(conn: sqlite3.Connection, code_id: int, name: str) -> Code:
    conn.execute("UPDATE codes SET name = ? WHERE id = ?", (name, code_id))
    conn.commit()
    return get_code(conn, code_id)


def set_code_description(conn: sqlite3.Connection, code_id: int, description: str | None) -> Code:
    conn.execute("UPDATE codes SET description = ? WHERE id = ?", (description, code_id))
    conn.commit()
    return get_code(conn, code_id)


def set_code_parent(conn: sqlite3.Connection, code_id: int, parent_id: int | None) -> Code:
    conn.execute("UPDATE codes SET parent_id = ? WHERE id = ?", (parent_id, code_id))
    conn.commit()
    return get_code(conn, code_id)


def set_code_color(
    conn: sqlite3.Connection, code_id: int, color: str, color_class: str
) -> Code:
    conn.execute(
        "UPDATE codes SET color = ?, color_class = ? WHERE id = ?",
        (color, color_class, code_id),
    )
    conn.commit()
    return get_code(conn, code_id)


def count_codes_by_color_class(conn: sqlite3.Connection) -> dict[str, int]:
    """Map color_class -> number of codes (root or child) assigned to it."""
    rows = conn.execute(
        "SELECT color_class, COUNT(*) AS count FROM codes "
        "WHERE color_class IS NOT NULL GROUP BY color_class"
    ).fetchall()
    return {row["color_class"]: row["count"] for row in rows}


def delete_code(conn: sqlite3.Connection, code_id: int) -> None:
    """Delete a code, re-parenting its children to its own parent (or to root).

    `codes.parent_id` cascades on delete, so children would otherwise be
    deleted along with their parent; re-pointing them first avoids that.
    """
    code = get_code(conn, code_id)
    if code is None:
        return
    conn.execute(
        "UPDATE codes SET parent_id = ? WHERE parent_id = ?", (code.parent_id, code_id)
    )
    conn.execute("DELETE FROM codes WHERE id = ?", (code_id,))
    conn.commit()


def merge_codes(conn: sqlite3.Connection, keep_id: int, merge_id: int) -> None:
    """Merge `merge_id` into `keep_id`.

    Segments coded with `merge_id` are re-coded to `keep_id`, dropping any
    that would exactly duplicate a segment `keep_id` already has. Children of
    `merge_id` are re-parented to `keep_id` before it's deleted, the same
    cascade-dodging move `delete_code` makes for its own children.
    """
    keep_segments = {
        (s.document_id, s.start_offset, s.end_offset, s.created_by)
        for s in list_segments_for_code(conn, keep_id)
    }
    for segment in list_segments_for_code(conn, merge_id):
        key = (segment.document_id, segment.start_offset, segment.end_offset, segment.created_by)
        if key in keep_segments:
            conn.execute("DELETE FROM segments WHERE id = ?", (segment.id,))
        else:
            conn.execute(
                "UPDATE segments SET code_id = ? WHERE id = ?", (keep_id, segment.id)
            )
            keep_segments.add(key)
    conn.execute(
        "UPDATE codes SET parent_id = ? WHERE parent_id = ?", (keep_id, merge_id)
    )
    conn.execute("DELETE FROM codes WHERE id = ?", (merge_id,))
    conn.commit()


def create_segment(
    conn: sqlite3.Connection,
    document_id: int,
    code_id: int,
    start_offset: int,
    end_offset: int,
    memo: str | None = None,
    created_by: str | None = None,
    created_at: str | None = None,
) -> Segment:
    """Insert a segment, or return the identical one that already exists.

    `created_at` defaults to now; it's given when copying a segment from
    another project, so the copy keeps the time it was really coded.
    """
    if end_offset <= start_offset:
        raise ValueError("end_offset must be greater than start_offset")
    existing = conn.execute(
        """
        SELECT * FROM segments
        WHERE document_id = ? AND code_id = ? AND start_offset = ? AND end_offset = ?
            AND created_by IS ?
        """,
        (document_id, code_id, start_offset, end_offset, created_by),
    ).fetchone()
    if existing is not None:
        return Segment(**existing)
    cur = conn.execute(
        """
        INSERT INTO segments
            (document_id, code_id, start_offset, end_offset, memo, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            document_id,
            code_id,
            start_offset,
            end_offset,
            memo,
            created_by,
            created_at or _now(),
        ),
    )
    conn.commit()
    return get_segment(conn, cur.lastrowid)


def get_segment(conn: sqlite3.Connection, segment_id: int) -> Segment | None:
    row = conn.execute(
        "SELECT * FROM segments WHERE id = ?", (segment_id,)
    ).fetchone()
    return Segment(**row) if row else None


def list_segments_for_document(
    conn: sqlite3.Connection, document_id: int
) -> list[Segment]:
    rows = conn.execute(
        "SELECT * FROM segments WHERE document_id = ? ORDER BY start_offset",
        (document_id,),
    ).fetchall()
    return [Segment(**row) for row in rows]


def list_segments_for_code(conn: sqlite3.Connection, code_id: int) -> list[Segment]:
    rows = conn.execute(
        "SELECT * FROM segments WHERE code_id = ? ORDER BY id", (code_id,)
    ).fetchall()
    return [Segment(**row) for row in rows]


def list_all_segments(conn: sqlite3.Connection) -> list[Segment]:
    rows = conn.execute("SELECT * FROM segments ORDER BY id").fetchall()
    return [Segment(**row) for row in rows]


def list_distinct_usernames(conn: sqlite3.Connection) -> list[str | None]:
    """Distinct `segments.created_by` values with at least one segment.

    `None` is included if any segment has no recorded creator.
    """
    rows = conn.execute("SELECT DISTINCT created_by FROM segments").fetchall()
    return [row["created_by"] for row in rows]


def count_segments_by_code(
    conn: sqlite3.Connection, document_id: int | None = None
) -> dict[int, int]:
    """Map code_id -> number of segments coded with it.

    Codes with no segments are omitted, so callers should default to 0.
    """
    if document_id is None:
        rows = conn.execute(
            "SELECT code_id, COUNT(*) AS count FROM segments GROUP BY code_id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT code_id, COUNT(*) AS count FROM segments WHERE document_id = ? "
            "GROUP BY code_id",
            (document_id,),
        ).fetchall()
    return {row["code_id"]: row["count"] for row in rows}


def delete_segment(conn: sqlite3.Connection, segment_id: int) -> None:
    conn.execute("DELETE FROM segments WHERE id = ?", (segment_id,))
    conn.commit()


def update_segment_offsets(
    conn: sqlite3.Connection, segment_id: int, start_offset: int, end_offset: int
) -> Segment:
    conn.execute(
        "UPDATE segments SET start_offset = ?, end_offset = ? WHERE id = ?",
        (start_offset, end_offset, segment_id),
    )
    conn.commit()
    return get_segment(conn, segment_id)


def split_segment(
    conn: sqlite3.Connection, segment_id: int, first_end: int, second_start: int
) -> tuple[Segment, Segment]:
    """Cut a segment in two: itself up to `first_end`, a copy from `second_start`.

    The copy keeps the original's code, memo, author and timestamp, so the two
    pieces read as the one coding they were rather than as a new one.
    """
    segment = get_segment(conn, segment_id)
    if not segment.start_offset < first_end <= second_start < segment.end_offset:
        raise ValueError("split points must fall inside the segment, in order")
    conn.execute("UPDATE segments SET end_offset = ? WHERE id = ?", (first_end, segment_id))
    cur = conn.execute(
        """
        INSERT INTO segments
            (document_id, code_id, start_offset, end_offset, memo, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            segment.document_id,
            segment.code_id,
            second_start,
            segment.end_offset,
            segment.memo,
            segment.created_by,
            segment.created_at,
        ),
    )
    conn.commit()
    return get_segment(conn, segment_id), get_segment(conn, cur.lastrowid)


def create_region(
    conn: sqlite3.Connection,
    document_id: int,
    page: int,
    text_offset: int,
    points: list[tuple[float, float]],
    created_by: str | None = None,
    created_at: str | None = None,
) -> Region:
    """Record a region outlined by `points`, in page fractions.

    The bounding box is derived and stored alongside, since ordering regions
    down a page and hit-testing them coarsely both want it.
    """
    xs = [float(x) for x, _ in points]
    ys = [float(y) for _, y in points]
    cur = conn.execute(
        """
        INSERT INTO regions
            (document_id, page, text_offset, x, y, width, height, points,
             created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            document_id,
            page,
            text_offset,
            min(xs),
            min(ys),
            max(xs) - min(xs),
            max(ys) - min(ys),
            json.dumps([[float(x), float(y)] for x, y in points]),
            created_by,
            created_at or _now(),
        ),
    )
    conn.commit()
    return get_region(conn, cur.lastrowid)


def get_region(conn: sqlite3.Connection, region_id: int) -> Region | None:
    row = conn.execute("SELECT * FROM regions WHERE id = ?", (region_id,)).fetchone()
    return Region(**row) if row else None


def list_regions_for_document(conn: sqlite3.Connection, document_id: int) -> list[Region]:
    rows = conn.execute(
        "SELECT * FROM regions WHERE document_id = ? ORDER BY text_offset", (document_id,)
    ).fetchall()
    return [Region(**row) for row in rows]


def list_regions_for_page(
    conn: sqlite3.Connection, document_id: int, page: int
) -> list[Region]:
    rows = conn.execute(
        "SELECT * FROM regions WHERE document_id = ? AND page = ? ORDER BY text_offset",
        (document_id, page),
    ).fetchall()
    return [Region(**row) for row in rows]


def update_region_offset(
    conn: sqlite3.Connection, region_id: int, text_offset: int
) -> Region:
    conn.execute(
        "UPDATE regions SET text_offset = ? WHERE id = ?", (text_offset, region_id)
    )
    conn.commit()
    return get_region(conn, region_id)


def delete_region(conn: sqlite3.Connection, region_id: int) -> None:
    conn.execute("DELETE FROM regions WHERE id = ?", (region_id,))
    conn.commit()


# -- Undo history ------------------------------------------------------------
#
# Every change to the project's data is recorded as the SQL statement that
# reverses it, by triggers on the tables below, so no write path (the UI, a
# project merge, a cascade) can change data without leaving a way back. The
# log lives in the project file itself, which is what lets undo survive
# closing and reopening the project.
#
# Statements are grouped into *steps*, one per user action: the UI opens a
# step with `begin_history_step`, makes its changes through the ordinary
# functions above, and closes it with `end_history_step`. The triggers record
# only while a step is open (`history_state.recording_step`), so housekeeping
# writes made outside one (migrations, recoloring on open) aren't undoable.
#
# Undoing a step replays its statements newest first. The triggers are still
# live while that happens, recording into a fresh step on the redo stack, so
# redo is just undo run the other way. Foreign keys are switched off for the
# replay: every row a cascade touched was logged as its own statement, so
# letting the cascade fire again would delete rows twice, and order no longer
# matters once nothing is checked mid-replay.

HISTORY_TABLES = ("documents", "codes", "segments", "regions")
HISTORY_UNDO = "undo"
HISTORY_REDO = "redo"
DEFAULT_HISTORY_LIMIT = 100


@dataclass(frozen=True)
class HistoryStep:
    id: int
    stack: str
    label: str
    # The document the step was made in, when it was made in one, so the UI
    # can bring that document back up to show what was undone.
    document_id: int | None
    created_at: str


# What each history entry records about its row, beside the statement that
# reverses the change, for `history_summary` to describe the edit with. Built
# as SQLite JSON from the trigger's `old`/`new` row (`{r}`). Names are looked
# up at the time of the change, so a summary can still name a code or
# document that has since been deleted. A segment's `text` is sliced with
# SQLite's character counts where the offsets are Qt's UTF-16 positions, so
# it can drift by a character per emoji earlier in the document — fine for a
# summary, which is all it is for.
_HISTORY_ROW_DETAIL = {
    "documents": "json_object('name', {r}.name, 'kind', {r}.kind)",
    "codes": "json_object('name', {r}.name, 'parent_id', {r}.parent_id)",
    "segments": (
        "json_object('document_id', {r}.document_id, 'code_id', {r}.code_id, "
        "'created_by', {r}.created_by, "
        "'code_name', (SELECT name FROM codes WHERE id = {r}.code_id), "
        "'document_name', (SELECT name FROM documents WHERE id = {r}.document_id), "
        "'text', substr((SELECT content FROM documents WHERE id = {r}.document_id), "
        "{r}.start_offset + 1, MIN({r}.end_offset - {r}.start_offset, 200)))"
    ),
    "regions": (
        "json_object('document_id', {r}.document_id, 'page', {r}.page, "
        "'document_name', (SELECT name FROM documents WHERE id = {r}.document_id))"
    ),
}

# The lighter row recorded with an update: insert mode moves every segment
# after the cursor on each key, and slicing the document's text for each of
# those would cost far more than the summary is worth.
_HISTORY_UPDATE_ROW_DETAIL = {
    **_HISTORY_ROW_DETAIL,
    "segments": "json_object('document_id', {r}.document_id, 'code_id', {r}.code_id)",
}

# Columns too big to copy into a description; their length stands in.
_HISTORY_LENGTH_ONLY_COLUMNS = {("documents", "content"), ("documents", "source_data")}

# Columns whose updates aren't edits of their own: `updated_at` follows from
# the edit that bumped it, so undoing that edit bumps it again rather than
# winding it back.
_HISTORY_UNTRACKED_COLUMNS = {("documents", "updated_at")}


def _install_history_triggers(conn: sqlite3.Connection) -> None:
    """(Re)create the triggers that log each change's inverse.

    Rebuilt on every connect from the tables' actual columns, so a column
    `_migrate` adds is covered without the triggers needing a migration of
    their own.
    """
    for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'history\\_%' ESCAPE '\\'"
    ).fetchall():
        conn.execute(f'DROP TRIGGER "{row["name"]}"')

    step = "(SELECT recording_step FROM history_state)"
    recording = f"{step} IS NOT NULL"
    log = "INSERT INTO history_entries (step_id, target, statement, operation, table_name, row_id, detail)"
    for table in HISTORY_TABLES:
        columns = [row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]
        conn.execute(
            f"""
            CREATE TRIGGER history_{table}_insert AFTER INSERT ON {table}
            WHEN {recording}
            BEGIN
                {log}
                VALUES (
                    {step}, NULL, 'DELETE FROM {table} WHERE id = ' || new.id,
                    'insert', '{table}', new.id,
                    json_object('row', json({_HISTORY_ROW_DETAIL[table].format(r="new")}))
                );
            END
            """
        )
        values = " || ', ' || ".join(f"quote(old.{column})" for column in columns)
        conn.execute(
            f"""
            CREATE TRIGGER history_{table}_delete AFTER DELETE ON {table}
            WHEN {recording}
            BEGIN
                {log}
                VALUES (
                    {step}, NULL,
                    'INSERT INTO {table} ({", ".join(columns)}) VALUES (' || {values} || ')',
                    'delete', '{table}', old.id,
                    json_object('row', json({_HISTORY_ROW_DETAIL[table].format(r="old")}))
                );
            END
            """
        )
        # One trigger per column, so editing a document's text logs only the
        # old text and not, say, its PDF bytes alongside.
        for column in columns:
            if column == "id" or (table, column) in _HISTORY_UNTRACKED_COLUMNS:
                continue
            if (table, column) in _HISTORY_LENGTH_ONLY_COLUMNS:
                old_value, new_value = f"length(old.{column})", f"length(new.{column})"
            else:
                old_value, new_value = f"old.{column}", f"new.{column}"
            conn.execute(
                f"""
                CREATE TRIGGER history_{table}_update_{column}
                AFTER UPDATE OF {column} ON {table}
                WHEN {recording} AND old.{column} IS NOT new.{column}
                BEGIN
                    {log}
                    VALUES (
                        {step}, '{table}.{column}:' || old.id,
                        'UPDATE {table} SET {column} = ' || quote(old.{column})
                            || ' WHERE id = ' || old.id,
                        'update', '{table}', old.id,
                        json_object(
                            'row', json({_HISTORY_UPDATE_ROW_DETAIL[table].format(r="old")}),
                            'column', '{column}', 'old', {old_value}, 'new', {new_value}
                        )
                    );
                END
                """
            )


def _history_step_from_row(row) -> HistoryStep | None:
    return HistoryStep(**row) if row else None


def history_recording_step(conn: sqlite3.Connection) -> int | None:
    return conn.execute("SELECT recording_step FROM history_state").fetchone()[0]


def begin_history_step(
    conn: sqlite3.Connection, label: str, document_id: int | None = None
) -> int:
    """Start recording changes into a new undo step named `label`."""
    if history_recording_step(conn) is not None:
        raise RuntimeError("A history step is already open")
    cur = conn.execute(
        "INSERT INTO history_steps (stack, label, document_id, created_at) VALUES (?, ?, ?, ?)",
        (HISTORY_UNDO, label, document_id, _now()),
    )
    conn.execute("UPDATE history_state SET recording_step = ?", (cur.lastrowid,))
    conn.commit()
    return cur.lastrowid


def end_history_step(conn: sqlite3.Connection, limit: int = DEFAULT_HISTORY_LIMIT) -> None:
    """Stop recording, and file the step on the undo stack if it changed anything.

    A step that changed something also empties the redo stack, the way any
    editor's does: what was undone no longer follows on from the present.
    """
    step_id = history_recording_step(conn)
    if step_id is None:
        return
    conn.execute("UPDATE history_state SET recording_step = NULL")
    if _history_entry_count(conn, step_id) == 0:
        _delete_history_steps(conn, [step_id])
    else:
        _compact_history_step(conn, step_id)
        redo_ids = [
            row[0]
            for row in conn.execute(
                "SELECT id FROM history_steps WHERE stack = ?", (HISTORY_REDO,)
            )
        ]
        _delete_history_steps(conn, redo_ids)
        _prune_history_stack(conn, HISTORY_UNDO, limit)
    conn.commit()


def _history_entry_count(conn: sqlite3.Connection, step_id: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM history_entries WHERE step_id = ?", (step_id,)
    ).fetchone()[0]


def _compact_history_step(conn: sqlite3.Connection, step_id: int) -> None:
    """Keep only the first logged value of each column a step changed.

    Replayed newest first, the oldest entry for a column runs last and has
    the final word, so the later ones are dead weight — and a burst of typing
    in insert mode would otherwise store the whole document once per key.
    The kept entry's description takes the last entry's new value, so it
    still describes the change from first to last.
    """
    conn.execute(
        """
        UPDATE history_entries AS kept
        SET detail = json_set(
            kept.detail, '$.new',
            (
                SELECT json_extract(latest.detail, '$.new') FROM history_entries AS latest
                WHERE latest.step_id = kept.step_id AND latest.target = kept.target
                ORDER BY latest.seq DESC LIMIT 1
            )
        )
        WHERE kept.step_id = ? AND kept.target IS NOT NULL AND kept.detail IS NOT NULL
            AND kept.seq = (
                SELECT MIN(seq) FROM history_entries AS first
                WHERE first.step_id = kept.step_id AND first.target = kept.target
            )
        """,
        (step_id,),
    )
    conn.execute(
        """
        DELETE FROM history_entries
        WHERE step_id = ? AND target IS NOT NULL AND seq NOT IN (
            SELECT MIN(seq) FROM history_entries
            WHERE step_id = ? AND target IS NOT NULL
            GROUP BY target
        )
        """,
        (step_id, step_id),
    )


def _delete_history_steps(conn: sqlite3.Connection, step_ids: list[int]) -> None:
    for step_id in step_ids:
        conn.execute("DELETE FROM history_entries WHERE step_id = ?", (step_id,))
        conn.execute("DELETE FROM history_steps WHERE id = ?", (step_id,))


def _prune_history_stack(conn: sqlite3.Connection, stack: str, limit: int) -> None:
    stale = [
        row[0]
        for row in conn.execute(
            "SELECT id FROM history_steps WHERE stack = ? ORDER BY id DESC LIMIT -1 OFFSET ?",
            (stack, max(limit, 0)),
        )
    ]
    _delete_history_steps(conn, stale)


def peek_undo(conn: sqlite3.Connection) -> HistoryStep | None:
    """The step `undo` would reverse next, if any."""
    return _top_of_stack(conn, HISTORY_UNDO)


def peek_redo(conn: sqlite3.Connection) -> HistoryStep | None:
    """The step `redo` would reapply next, if any."""
    return _top_of_stack(conn, HISTORY_REDO)


def _top_of_stack(conn: sqlite3.Connection, stack: str) -> HistoryStep | None:
    row = conn.execute(
        "SELECT * FROM history_steps WHERE stack = ? ORDER BY id DESC LIMIT 1", (stack,)
    ).fetchone()
    return _history_step_from_row(row)


def count_history_steps(conn: sqlite3.Connection, stack: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM history_steps WHERE stack = ?", (stack,)
    ).fetchone()[0]


@dataclass(frozen=True)
class HistoryEntry:
    """One row change a step made, as its trigger described it.

    `operation` is what happened to the row while the step was *recorded*:
    for a step on the redo stack that is the undo of the original edit, so
    reading it as the edit itself means inverting it (see `history_summary`).
    `detail` is None for entries recorded before descriptions existed.
    """

    seq: int
    operation: str | None
    table_name: str | None
    row_id: int | None
    detail: dict | None


def list_history_steps(conn: sqlite3.Connection) -> list[HistoryStep]:
    """Every step on both stacks, newest edit first.

    The redo stack holds the edits most recently undone, the lowest id being
    the one undone first — the newest edit — so it leads, followed by the
    undo stack from its top down.
    """
    redo_rows = conn.execute(
        "SELECT * FROM history_steps WHERE stack = ? ORDER BY id", (HISTORY_REDO,)
    ).fetchall()
    undo_rows = conn.execute(
        "SELECT * FROM history_steps WHERE stack = ? ORDER BY id DESC", (HISTORY_UNDO,)
    ).fetchall()
    return [HistoryStep(**row) for row in [*redo_rows, *undo_rows]]


def list_history_entries(conn: sqlite3.Connection, step_id: int) -> list[HistoryEntry]:
    rows = conn.execute(
        "SELECT seq, operation, table_name, row_id, detail FROM history_entries "
        "WHERE step_id = ? ORDER BY seq",
        (step_id,),
    ).fetchall()
    return [
        HistoryEntry(
            seq=row["seq"],
            operation=row["operation"],
            table_name=row["table_name"],
            row_id=row["row_id"],
            detail=json.loads(row["detail"]) if row["detail"] else None,
        )
        for row in rows
    ]


def undo(conn: sqlite3.Connection) -> HistoryStep | None:
    """Reverse the newest undo step, moving it to the redo stack.

    Returns the step that was undone, or None when there was nothing to undo.
    """
    return _replay_top(conn, HISTORY_UNDO, HISTORY_REDO)


def redo(conn: sqlite3.Connection) -> HistoryStep | None:
    """Reapply the newest redo step, moving it back to the undo stack."""
    return _replay_top(conn, HISTORY_REDO, HISTORY_UNDO)


def _replay_top(conn: sqlite3.Connection, source: str, destination: str) -> HistoryStep | None:
    if history_recording_step(conn) is not None:
        raise RuntimeError("Cannot undo or redo while a history step is open")
    step = _top_of_stack(conn, source)
    if step is None:
        return None
    statements = [
        row[0]
        for row in conn.execute(
            "SELECT statement FROM history_entries WHERE step_id = ? ORDER BY seq DESC",
            (step.id,),
        )
    ]
    # PRAGMA foreign_keys is a no-op inside a transaction, so settle any
    # pending one first.
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        cur = conn.execute(
            "INSERT INTO history_steps (stack, label, document_id, created_at) "
            "VALUES (?, ?, ?, ?)",
            # The original time, not now: the step is the same edit, moving
            # between stacks.
            (destination, step.label, step.document_id, step.created_at),
        )
        replayed_id = cur.lastrowid
        conn.execute("UPDATE history_state SET recording_step = ?", (replayed_id,))
        for statement in statements:
            conn.execute(statement)
        conn.execute("UPDATE history_state SET recording_step = NULL")
        _delete_history_steps(conn, [step.id])
        _compact_history_step(conn, replayed_id)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    return step
