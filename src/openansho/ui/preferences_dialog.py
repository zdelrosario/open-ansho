from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from openansho.db import DEFAULT_HISTORY_LIMIT
from openansho.ui.font_scale import (
    FONT_SCALE_STEP_PERCENT,
    MAX_FONT_SCALE_PERCENT,
    MIN_FONT_SCALE_PERCENT,
)

# Bounds for the undo history size; mirrored by MainWindow, which clamps a
# stored value into the same range.
MIN_HISTORY_LIMIT = 1
MAX_HISTORY_LIMIT = 10000


class PreferencesDialog(QDialog):
    darkModeToggled = Signal(bool)
    fontScaleChanged = Signal(int)
    historyLimitChanged = Signal(int)
    changeUsernameRequested = Signal()

    def __init__(
        self,
        dark_mode: bool,
        font_scale_percent: int,
        history_limit: int = DEFAULT_HISTORY_LIMIT,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences")

        layout = QVBoxLayout(self)

        self.dark_mode_checkbox = QCheckBox("Dark mode")
        self.dark_mode_checkbox.setChecked(dark_mode)
        self.dark_mode_checkbox.toggled.connect(self.darkModeToggled)
        layout.addWidget(self.dark_mode_checkbox)

        font_scale_row = QHBoxLayout()
        font_scale_row.addWidget(QLabel("Font size:"))
        self.font_scale_spinbox = QSpinBox()
        self.font_scale_spinbox.setRange(MIN_FONT_SCALE_PERCENT, MAX_FONT_SCALE_PERCENT)
        self.font_scale_spinbox.setSingleStep(FONT_SCALE_STEP_PERCENT)
        self.font_scale_spinbox.setSuffix(" %")
        self.font_scale_spinbox.setValue(font_scale_percent)
        self.font_scale_spinbox.valueChanged.connect(self.fontScaleChanged)
        font_scale_row.addWidget(self.font_scale_spinbox)
        font_scale_row.addStretch()
        layout.addLayout(font_scale_row)

        history_row = QHBoxLayout()
        history_row.addWidget(QLabel("Undo history:"))
        self.history_limit_spinbox = QSpinBox()
        self.history_limit_spinbox.setRange(MIN_HISTORY_LIMIT, MAX_HISTORY_LIMIT)
        self.history_limit_spinbox.setSuffix(" edits")
        self.history_limit_spinbox.setValue(history_limit)
        # Report the finished number, not each digit on the way to it.
        self.history_limit_spinbox.setKeyboardTracking(False)
        self.history_limit_spinbox.setToolTip(
            "How many edits Undo can step back through. The history is saved in "
            "the project file, so it lasts between sessions."
        )
        self.history_limit_spinbox.valueChanged.connect(self.historyLimitChanged)
        history_row.addWidget(self.history_limit_spinbox)
        history_row.addStretch()
        layout.addLayout(history_row)

        self.change_username_button = QPushButton("Change Username…")
        self.change_username_button.clicked.connect(self.changeUsernameRequested)
        layout.addWidget(self.change_username_button)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
