from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

UNDONE_TEXT_COLOR = QColor(150, 150, 150)


@dataclass(frozen=True)
class EditHistoryRow:
    when: str
    label: str
    summary: str
    # Undone, and waiting on the redo stack.
    undone: bool


class EditHistoryDialog(QDialog):
    """A read-only list of the project's edits, newest first."""

    def __init__(self, rows: list[EditHistoryRow], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit History")
        self.resize(860, 480)

        layout = QVBoxLayout(self)
        if rows:
            intro = "Newest first. Greyed-out edits have been undone and can be redone."
        else:
            intro = "No edits recorded yet."
        layout.addWidget(QLabel(intro))

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["When", "Edit", "Details"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setStretchLastSection(True)

        for row in rows:
            label = f"{row.label} (undone)" if row.undone else row.label
            item = QTreeWidgetItem([row.when, label, row.summary])
            item.setToolTip(2, row.summary)
            if row.undone:
                for column in range(3):
                    item.setForeground(column, UNDONE_TEXT_COLOR)
                    font = item.font(column)
                    font.setItalic(True)
                    item.setFont(column, font)
            self.tree.addTopLevelItem(item)
        layout.addWidget(self.tree, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
