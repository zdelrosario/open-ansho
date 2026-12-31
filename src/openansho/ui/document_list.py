from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QHeaderView, QTreeWidget, QTreeWidgetItem

COLUMN_NAME = 0
COLUMN_UPDATED = 1
COLUMN_SEGMENTS = 2

COLUMN_TITLES = ("Name", "Last Edited", "Segments")

# The order a column sorts in on its first click: names A to Z, but the most
# recently edited and the most coded first, which is what those columns are
# usually clicked to find.
FIRST_CLICK_ORDER = {
    COLUMN_NAME: Qt.AscendingOrder,
    COLUMN_UPDATED: Qt.DescendingOrder,
    COLUMN_SEGMENTS: Qt.DescendingOrder,
}

_OLDEST = datetime.min.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class DocumentRow:
    id: int
    name: str
    updated_at: str | None
    segment_count: int


def _parse_time(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def format_updated(stamp: str | None) -> str:
    """A stored UTC timestamp, in local time to the minute."""
    moment = _parse_time(stamp)
    return moment.astimezone().strftime("%Y-%m-%d %H:%M") if moment else ""


class DocumentItem(QTreeWidgetItem):
    """One document's row, sorting each column by its value rather than its text."""

    def __init__(self, row: DocumentRow) -> None:
        super().__init__()
        self.setData(COLUMN_NAME, Qt.UserRole, row.id)
        self.setTextAlignment(COLUMN_SEGMENTS, Qt.AlignRight | Qt.AlignVCenter)
        self.update_row(row)

    def update_row(self, row: DocumentRow) -> None:
        self.setText(COLUMN_NAME, row.name)
        self.setText(COLUMN_UPDATED, format_updated(row.updated_at))
        self.setText(COLUMN_SEGMENTS, str(row.segment_count))
        # Ties break on the import order, so a sort never shuffles equal rows.
        self._keys = {
            COLUMN_NAME: (row.name.lower(), row.id),
            COLUMN_UPDATED: (_parse_time(row.updated_at) or _OLDEST, row.id),
            COLUMN_SEGMENTS: (row.segment_count, row.id),
        }

    def text(self, column: int = COLUMN_NAME) -> str:
        # The name is what callers mean by a document row's text, the way a
        # `QListWidgetItem`'s was before the pane had columns.
        return super().text(column)

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        tree = self.treeWidget()
        column = getattr(tree, "sort_column", None)
        if column is not None and isinstance(other, DocumentItem):
            return self._keys[column] < other._keys[column]
        return super().__lt__(other)


class DocumentList(QTreeWidget):
    """The document pane: name, last edit and segment count, sortable by any.

    Rows keep their import order until a column header is clicked; clicking
    it again reverses the order. The sort is kept across `set_documents`, so
    an edit that changes a row's date or count moves it to where it belongs.

    The pane never scrolls sideways: Segments sits against the right edge
    and Last Edited takes up whatever the other two leave. Both separators
    between the headers can be dragged: the first sets Name's width (Last
    Edited gives or takes the difference), the second Segments' (it grows
    leftward, staying against the edge). Each column starts fitted to its
    contents and keeps the width the user drags it to; when the pane gets
    too narrow, Name gives way first, then Segments, eliding text rather
    than pushing anything out of sight.

    `count`, `item` and `setCurrentRow` answer the way `QListWidget`'s do,
    counting rows in the order they're shown, so callers that only ever saw a
    flat list don't have to know it grew columns.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setColumnCount(len(COLUMN_TITLES))
        self.setHeaderLabels(list(COLUMN_TITLES))
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setAllColumnsShowFocus(True)
        self.setSortingEnabled(False)
        header = self.header()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.ElideMiddle)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(24)
        # A separator belongs to the column on its left, so Last Edited being
        # Interactive is what lets the user drag Segments' left edge; Segments
        # is Fixed only so its right edge, the pane's edge, can't be dragged.
        # `_layout_columns` puts every width back in line after each drag.
        header.setSectionResizeMode(COLUMN_NAME, QHeaderView.Interactive)
        header.setSectionResizeMode(COLUMN_UPDATED, QHeaderView.Interactive)
        header.setSectionResizeMode(COLUMN_SEGMENTS, QHeaderView.Fixed)
        header.sectionClicked.connect(self._on_header_clicked)
        header.sectionResized.connect(self._on_section_resized)
        # The viewport, not the widget: a vertical scrollbar appearing
        # narrows it without the widget itself changing size.
        self.viewport().installEventFilter(self)
        self._sort_column: int | None = None
        self._sort_order = Qt.AscendingOrder
        # The widths the user dragged Name and Segments to, or None while
        # they follow their contents.
        self._name_width: int | None = None
        self._segments_width: int | None = None
        self._laying_out = False

    # -- QListWidget-style access --------------------------------------------

    def count(self) -> int:
        return self.topLevelItemCount()

    def item(self, row: int) -> DocumentItem | None:
        return self.topLevelItem(row)

    def setCurrentRow(self, row: int) -> None:
        item = self.topLevelItem(row)
        if item is not None:
            self.setCurrentItem(item)

    def items(self) -> list[DocumentItem]:
        return [self.topLevelItem(row) for row in range(self.topLevelItemCount())]

    def document_ids(self) -> list[int]:
        """The documents' ids in the order they're shown."""
        return [item.data(COLUMN_NAME, Qt.UserRole) for item in self.items()]

    # -- Contents --------------------------------------------------------------

    def set_documents(self, rows: list[DocumentRow]) -> None:
        """Replace every row; selection goes with them."""
        self.clear()
        self.addTopLevelItems([DocumentItem(row) for row in rows])
        self._apply_sort()
        self._layout_columns()

    def update_documents(self, rows: list[DocumentRow]) -> None:
        """Refresh the rows already shown in place, keeping the selection.

        Only the columns change: adding or removing a document goes through
        `set_documents`.
        """
        by_id = {row.id: row for row in rows}
        for item in self.items():
            row = by_id.get(item.data(COLUMN_NAME, Qt.UserRole))
            if row is not None:
                item.update_row(row)
        self._apply_sort()
        self._layout_columns()

    # -- Column widths -----------------------------------------------------------

    @property
    def fits_column_widths(self) -> bool:
        """Whether every column still follows its contents (none dragged yet)."""
        return self._name_width is None and self._segments_width is None

    def _content_width(self, column: int) -> int:
        return max(self.sizeHintForColumn(column), self.header().sectionSizeHint(column))

    def _layout_columns(self) -> None:
        """Fill the pane exactly: Segments at the right edge, Last Edited between.

        Name and Segments take the width the user dragged them to (or their
        contents'), and Last Edited the rest; a pane too narrow for that takes
        the room from Name, then from Segments, never below each column's
        minimum.
        """
        header = self.header()
        smallest = header.minimumSectionSize()
        room = self.viewport().width()
        segments = self._segments_width or self._content_width(COLUMN_SEGMENTS)
        segments = max(smallest, min(segments, room - 2 * smallest))
        if self._name_width is None:
            # Fitted: as wide as the names, short of eliding the dates.
            wanted = self._content_width(COLUMN_NAME)
            limit = room - segments - self._content_width(COLUMN_UPDATED)
        else:
            # Dragged: the user may squeeze the dates, but not hide them.
            wanted = self._name_width
            limit = room - segments - smallest
        name = max(smallest, min(wanted, limit))
        updated = max(smallest, room - segments - name)
        self._laying_out = True
        try:
            header.resizeSection(COLUMN_NAME, name)
            header.resizeSection(COLUMN_UPDATED, updated)
            header.resizeSection(COLUMN_SEGMENTS, segments)
        finally:
            self._laying_out = False

    def _on_section_resized(self, column: int, _old: int, new: int) -> None:
        if self._laying_out:
            return
        header = self.header()
        if column == COLUMN_NAME:
            self._name_width = new
        elif column == COLUMN_UPDATED:
            # Dragging Last Edited's right edge is dragging Segments' left
            # edge: Segments takes whatever is now right of it.
            # It stops where Last Edited would vanish, rather than eating Name,
            # whose width it fixes where it is so the two stop trading room.
            self._name_width = header.sectionSize(COLUMN_NAME)
            right_of_name = self.viewport().width() - header.sectionSize(COLUMN_NAME)
            smallest = header.minimumSectionSize()
            self._segments_width = min(right_of_name - new, right_of_name - smallest)
        else:
            return
        self._layout_columns()
        # Keep what the pane allowed, so widening it later doesn't snap a
        # column out to a width the user dragged past the edge.
        if column == COLUMN_NAME:
            self._name_width = header.sectionSize(COLUMN_NAME)
        else:
            self._segments_width = header.sectionSize(COLUMN_SEGMENTS)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.viewport() and event.type() == QEvent.Resize:
            self._layout_columns()
        return super().eventFilter(watched, event)

    # -- Sorting ---------------------------------------------------------------

    @property
    def sort_column(self) -> int | None:
        return self._sort_column

    @property
    def sort_order(self) -> Qt.SortOrder:
        return self._sort_order

    def sort_by(self, column: int, order: Qt.SortOrder | None = None) -> None:
        self._sort_column = column
        self._sort_order = FIRST_CLICK_ORDER[column] if order is None else order
        self.header().setSortIndicatorShown(True)
        self.header().setSortIndicator(column, self._sort_order)
        self._apply_sort()

    def _on_header_clicked(self, column: int) -> None:
        if column == self._sort_column:
            reversed_order = (
                Qt.DescendingOrder if self._sort_order == Qt.AscendingOrder else Qt.AscendingOrder
            )
            self.sort_by(column, reversed_order)
        else:
            self.sort_by(column)

    def _apply_sort(self) -> None:
        if self._sort_column is None:
            return
        current = self.currentItem()
        self.sortItems(self._sort_column, self._sort_order)
        if current is not None:
            self.scrollToItem(current)
