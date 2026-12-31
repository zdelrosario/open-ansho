from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

UNDONE_TEXT_COLOR = QColor(150, 150, 150)

# The same keys as the main window's Edit > Undo / Redo.
UNDO_SHORTCUT = "Ctrl+Z"
REDO_SHORTCUT = "Ctrl+Shift+Z"

INTRO_TEXT = "Newest first. Greyed-out edits have been undone and can be redone."
EMPTY_TEXT = "No edits recorded yet."


@dataclass(frozen=True)
class EditHistoryRow:
    when: str
    label: str
    summary: str
    # Undone, and waiting on the redo stack.
    undone: bool


class EditHistoryDialog(QDialog):
    """The project's edits, newest first, with Undo and Redo buttons.

    The dialog doesn't undo anything itself: the buttons emit
    `undoRequested`/`redoRequested`, and whoever does the undoing hands the
    fresh list back through `set_rows`, which redraws it — so an edit greys
    out as it's undone and comes back as it's redone.
    """

    undoRequested = Signal()
    redoRequested = Signal()

    def __init__(self, rows: list[EditHistoryRow], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit History")
        self.resize(860, 480)

        layout = QVBoxLayout(self)
        self.intro_label = QLabel()
        layout.addWidget(self.intro_label)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["When", "Edit", "Details"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setStretchLastSection(True)
        layout.addWidget(self.tree, 1)

        # The window's Undo/Redo menu shortcuts don't reach a modal dialog,
        # so the buttons carry the same keys.
        # (Applied in `set_rows`, after each relabel: QPushButton.setText
        # resets the shortcut to the new text's mnemonic, i.e. none.)
        self.undo_button = QPushButton("Undo")
        self.undo_button.clicked.connect(self.undoRequested)
        self.redo_button = QPushButton("Redo")
        self.redo_button.clicked.connect(self.redoRequested)
        for button in (self.undo_button, self.redo_button):
            # Enter shouldn't undo just because a button last had focus.
            button.setAutoDefault(False)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)

        bottom_row = QHBoxLayout()
        bottom_row.addWidget(self.undo_button)
        bottom_row.addWidget(self.redo_button)
        bottom_row.addStretch()
        bottom_row.addWidget(buttons)
        layout.addLayout(bottom_row)

        self.set_rows(rows)

    def set_rows(self, rows: list[EditHistoryRow]) -> None:
        """Show `rows`, keeping the list scrolled where it was."""
        scroll = self.tree.verticalScrollBar().value()
        self.tree.clear()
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
        self.tree.verticalScrollBar().setValue(scroll)
        self.intro_label.setText(INTRO_TEXT if rows else EMPTY_TEXT)

        # Undone edits lead the list, newest first, so the next to redo is
        # the last of them and the next to undo the first edit after them.
        next_undo = next((row for row in rows if not row.undone), None)
        next_redo = next((row for row in reversed(rows) if row.undone), None)
        self.undo_button.setEnabled(next_undo is not None)
        self.undo_button.setText(f"Undo {next_undo.label}" if next_undo else "Undo")
        self.redo_button.setEnabled(next_redo is not None)
        self.redo_button.setText(f"Redo {next_redo.label}" if next_redo else "Redo")
        self.undo_button.setShortcut(QKeySequence(UNDO_SHORTCUT))
        self.redo_button.setShortcut(QKeySequence(REDO_SHORTCUT))
