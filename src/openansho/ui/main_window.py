from __future__ import annotations

import functools
import html
import random
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import QAction, QColor, QFont, QKeySequence, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QFrame,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from openansho import (
    __version__,
    db,
    history_summary,
    pdf_extract,
    project_merge,
    reporting,
    text_extract,
    text_offsets,
    tutorial,
    user,
)
from openansho.db import Code
from openansho.ui.checkable_combo_box import CheckableComboBox
from openansho.ui.code_description_dialog import CodeDescriptionDialog
from openansho.ui.code_filter_input import CodeFilterLineEdit
from openansho.ui.code_tree import CodeTreeWidget
from openansho.ui.document_list import DocumentList, DocumentRow
from openansho.ui.font_scale import (
    DEFAULT_FONT_SCALE_PERCENT,
    FONT_SCALE_STEP_PERCENT,
    MAX_FONT_SCALE_PERCENT,
    MIN_FONT_SCALE_PERCENT,
    apply_font_scale,
    clamp_font_scale,
    font_scale_style,
)
from openansho.ui.history_dialog import EditHistoryDialog, EditHistoryRow
from openansho.ui.merge_codes_dialog import MergeCodesDialog
from openansho.ui.merge_project_dialog import MergeProjectDialog
from openansho.ui.os_theme import detect_dark_mode
from openansho.ui.pdf_viewer import PdfPane, RegionMark
from openansho.ui.preferences_dialog import (
    MAX_HISTORY_LIMIT,
    MIN_HISTORY_LIMIT,
    PreferencesDialog,
)
from openansho.ui.report_dialog import CodeFrequencyDialog, CodeUserFrequencyDialog
from openansho.ui.shortcuts_dialog import ShortcutsDialog
from openansho.ui.vim_viewer import CodeHighlight, VimTextViewer

APP_TITLE = f"OpenAnsho {__version__}"
PROJECT_FILTER = "OpenAnsho Project (*.sqlite)"
TEXT_FILTER = (
    "Documents (*.txt *.docx *.pdf);;Text Files (*.txt);;"
    "Word Documents (*.docx);;PDF Files (*.pdf);;All Files (*)"
)
CSV_FILTER = "CSV Files (*.csv)"
JSON_FILTER = "JSON Files (*.json)"

PROJECT_SECTION_LABEL_OPEN = "Project"
PROJECT_SECTION_LABEL_CLOSED = "Project (first open a project)"

IMPORT_LABEL = "&Import Document…"
# The tutorial lives only in memory (see `tutorial.open_tutorial_project`), so
# anything imported into it would vanish on close; point the user at a real
# project instead.
IMPORT_LABEL_TUTORIAL = "Import Document (create a new project to import files)"

TUTORIAL_PROJECT_NAME = "Tutorial"
TUTORIAL_STATUS_MESSAGE = "Tutorial project — nothing you do here is saved"

NO_USERNAME_TEXT = "(NO USERNAME)"

# Insert mode edits the document itself, so its status-bar notice is painted
# red to stand out from the other (unhighlighted) mode notices. Same in both
# themes: white on this red reads on a light or a dark status bar.
INSERT_MODE_LABEL_STYLE = (
    "background-color: #d32f2f; color: white; font-weight: bold; "
    "border-radius: 3px; padding: 0 4px;"
)

# The blue of a focused pane's outline, reused wherever the window marks some
# other piece of state, so "blue" consistently means "this is where you are".
FOCUS_COLOR = "#3399ff"

# Visual mode's status-bar notice, painted in the focus blue so it stands out
# like the insert-mode notice does, without the red's "you are editing" alarm.
VISUAL_MODE_LABEL_STYLE = (
    f"background-color: {FOCUS_COLOR}; color: white; font-weight: bold; "
    "border-radius: 3px; padding: 0 4px;"
)

# Search mode's status-bar notice, painted green so each of the three
# non-normal modes reads at a glance by its color alone.
SEARCH_MODE_LABEL_STYLE = (
    "background-color: #2e7d32; color: white; font-weight: bold; "
    "border-radius: 3px; padding: 0 4px;"
)

SETTINGS_ORGANIZATION = "OpenAnsho"
SETTINGS_APPLICATION = "OpenAnsho"
RECENT_PROJECTS_KEY = "recentProjects"
MAX_RECENT_PROJECTS = 10
DARK_MODE_KEY = "darkMode"
FONT_SCALE_KEY = "fontScalePercent"
HISTORY_LIMIT_KEY = "undoHistoryLimit"

UNDO_LABEL = "&Undo"
REDO_LABEL = "&Redo"

BASE_COLOR_CLASSES = [
    "#D81B60",
    "#1E88E5",
    "#FFC107",
    "#00715E",
    "#DE6E1C",
    "#A65BC0",
]

# A neutral grey, assignable manually but excluded from BASE_COLOR_CLASSES so
# automatic/random assignment never picks it.
GREY_COLOR_CLASS = "#757575"

# Every color class a user can pick from the "Assign Base Color" menu,
# including grey. Automatic assignment must use BASE_COLOR_CLASSES instead.
ASSIGNABLE_COLOR_CLASSES = BASE_COLOR_CLASSES + [GREY_COLOR_CLASS]

BASE_COLOR_CLASS_NAMES = {
    "#D81B60": "Red",
    "#1E88E5": "Blue",
    "#FFC107": "Yellow",
    "#00715E": "Green",
    "#DE6E1C": "Orange",
    "#A65BC0": "Purple",
    GREY_COLOR_CLASS: "Grey",
}

# Base color classes that have been replaced, mapped to their replacement.
# Codes store their color in the project, so a project saved before a change
# still carries the old class until `_migrate_retired_color_classes` moves it.
RETIRED_COLOR_CLASSES = {
    "#004D40": "#00715E",
}

# Fraction of the way to blend a child's color toward white, relative to its
# parent's own shade, so nested codes read as progressively lighter tints of
# the same base color class.
CHILD_COLOR_LIGHTEN_FACTOR = 0.35


def _lighten_color(hex_color: str, factor: float = CHILD_COLOR_LIGHTEN_FACTOR) -> str:
    base = QColor(hex_color)
    r = base.red() + (255 - base.red()) * factor
    g = base.green() + (255 - base.green()) * factor
    b = base.blue() + (255 - base.blue()) * factor
    return QColor(int(r), int(g), int(b)).name()


HIGHLIGHT_ALPHA = 120

SNIPPET_MAX_LENGTH = 60
TOOLTIP_MAX_WIDTH_PX = 400
OTHER_DOCUMENT_TEXT_COLOR = QColor(150, 150, 150)
CODE_NAME_TEXT_COLOR = QColor(255, 255, 255)

NEW_CODE_LABEL = "(add new code)"
NEW_CODE_MARKER = "__new_code_marker__"

CODE_SORT_ALPHABETICAL = "alphabetical"
CODE_SORT_CURRENT_DOCUMENT = "current_document"
CODE_SORT_ALL_DOCUMENTS = "all_documents"

CODE_SORT_OPTIONS = [
    (CODE_SORT_ALPHABETICAL, "Alphabetical"),
    (CODE_SORT_CURRENT_DOCUMENT, "Segments in Current Document"),
    (CODE_SORT_ALL_DOCUMENTS, "Segments in All Documents"),
]

PANE_FOCUS_STYLE = f"""
QTreeWidget#documentPane, QPlainTextEdit#viewerPane,
QAbstractScrollArea#pdfViewerPane,
QTreeWidget#codeTreePane, QListWidget#segmentListPane {{
    border: 2px solid transparent;
}}
QTreeWidget#documentPane[focused="true"],
QPlainTextEdit#viewerPane[focused="true"],
QAbstractScrollArea#pdfViewerPane[focused="true"],
QTreeWidget#codeTreePane[focused="true"],
QListWidget#segmentListPane[focused="true"] {{
    border: 2px solid {FOCUS_COLOR};
}}
QLineEdit#codeFilterInput:focus {{
    background-color: {FOCUS_COLOR};
}}
"""

DARK_THEME_STYLE = """
QWidget {
    background-color: #000000;
    color: #ffffff;
}
QMenuBar, QMenu, QMenu::item {
    background-color: #000000;
    color: #ffffff;
}
QMenu::item:selected {
    background-color: #333333;
}
QLineEdit, QPlainTextEdit, QTreeWidget, QListWidget, QComboBox, QHeaderView::section, QPushButton {
    background-color: #000000;
    color: #ffffff;
    border: 1px solid #444444;
}
QTreeWidget::item:selected, QListWidget::item:selected {
    background-color: #333333;
}
QPushButton:checked {
    background-color: #555555;
}
QPlainTextEdit#viewerPane {
    selection-background-color: #ffffff;
    selection-color: #000000;
}
"""

LIGHT_THEME_STYLE = """
QWidget {
    background-color: #ffffff;
    color: #000000;
}
QMenuBar, QMenu, QMenu::item {
    background-color: #ffffff;
    color: #000000;
}
QMenu::item:selected {
    background-color: #e0e0e0;
}
QLineEdit, QPlainTextEdit, QTreeWidget, QListWidget, QComboBox, QHeaderView::section, QPushButton {
    background-color: #ffffff;
    color: #000000;
    border: 1px solid #cccccc;
}
QTreeWidget::item:selected, QListWidget::item:selected {
    background-color: #d0e8ff;
}
QPushButton:checked {
    background-color: #c8c8c8;
}
QPlainTextEdit#viewerPane {
    selection-background-color: #000000;
    selection-color: #ffffff;
}
"""


def _apply_filter_to_item(item: QTreeWidgetItem, query: str) -> bool:
    """Hide items that don't match `query` and have no matching descendant.

    Returns whether `item` (or any descendant) matches, so callers can
    keep an ancestor visible whenever one of its children matches.
    """
    self_match = not query or query in item.text(0).lower()
    child_match = False
    for row in range(item.childCount()):
        if _apply_filter_to_item(item.child(row), query):
            child_match = True

    visible = self_match or child_match
    item.setHidden(not visible)
    if query and child_match:
        item.setExpanded(True)
    return visible


def _segment_tooltip(full_text: str, doc_name: str, username: str) -> str:
    """Rich-text tooltip body: full segment text plus "[doc name, username]", word-wrapped."""
    escaped_text = html.escape(full_text)
    escaped_label = html.escape(f"{doc_name}, {username}")
    return (
        f'<div style="max-width: {TOOLTIP_MAX_WIDTH_PX}px;">'
        f"{escaped_text} [{escaped_label}]"
        f"</div>"
    )


def _undoable_action(label: str, *, in_document: bool = False):
    """Record everything a `MainWindow` method changes as one undo step.

    `in_document` marks an action made inside the open document (coding,
    regions), so undoing it brings that document back up to show the change.
    """

    def decorate(method):
        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            document_id = self._current_document_id if in_document else None
            with self._undoable(label, document_id):
                return method(self, *args, **kwargs)

        return wrapper

    return decorate


def _format_history_time(created_at: str) -> str:
    """A step's stored UTC timestamp, in local time to the minute."""
    try:
        moment = datetime.fromisoformat(created_at)
    except ValueError:
        return created_at
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.conn: sqlite3.Connection | None = None
        self.project_path: Path | None = None
        self.username: str | None = None
        self._current_document_id: int | None = None
        self._code_sort_mode: str = CODE_SORT_ALPHABETICAL
        self._settings = QSettings(SETTINGS_ORGANIZATION, SETTINGS_APPLICATION)
        if self._settings.contains(DARK_MODE_KEY):
            self._dark_mode: bool = self._settings.value(DARK_MODE_KEY, type=bool)
        else:
            self._dark_mode = detect_dark_mode()
        self._font_scale_percent = clamp_font_scale(
            self._settings.value(
                FONT_SCALE_KEY, DEFAULT_FONT_SCALE_PERCENT, type=int
            )
        )
        apply_font_scale(self._font_scale_percent)
        self._history_limit = self._clamp_history_limit(
            self._settings.value(HISTORY_LIMIT_KEY, db.DEFAULT_HISTORY_LIMIT, type=int)
        )
        # How many `_undoable` blocks are open: only the outermost one opens
        # and closes a history step, so an action built from other actions
        # (add a code, then apply it) undoes as one.
        self._history_depth = 0
        # An insert-mode session is one undo step, however many keys it took,
        # the way vim treats it; it stays open until insert mode ends.
        self._typing_step_open = False

        self.setWindowTitle(APP_TITLE)
        self.resize(1150, 650)

        self.document_list = DocumentList()
        self.document_list.setObjectName("documentPane")
        self.document_list.currentItemChanged.connect(self._on_document_selected)
        self.document_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.document_list.customContextMenuRequested.connect(self._on_document_context_menu)

        self.viewer = VimTextViewer()
        self.viewer.setObjectName("viewerPane")
        self.viewer.selectionChanged.connect(self._on_viewer_selection_changed)
        self.viewer.cursorPositionChanged.connect(self._on_viewer_cursor_moved)
        self.viewer.modeChanged.connect(self._on_viewer_mode_changed)
        self.viewer.searchTextChanged.connect(self._on_viewer_search_text_changed)
        self.viewer.searchMatchChanged.connect(self._on_viewer_search_match_changed)
        self.viewer.contentEdited.connect(self._on_viewer_content_edited)
        self.viewer.setContextMenuPolicy(Qt.CustomContextMenu)
        self.viewer.customContextMenuRequested.connect(self._on_viewer_context_menu)

        # A PDF is shown in place of the text pane, not beside it: its own
        # pages are what gets read, navigated and coded (see pdf_viewer).
        self.pdf_pane = PdfPane()
        self.pdf_viewer = self.pdf_pane.viewer
        self.pdf_viewer.selectionChanged.connect(self._on_viewer_selection_changed)
        self.pdf_viewer.cursorPositionChanged.connect(self._on_viewer_cursor_moved)
        self.pdf_viewer.modeChanged.connect(self._on_viewer_mode_changed)
        self.pdf_viewer.searchTextChanged.connect(self._on_viewer_search_text_changed)
        self.pdf_viewer.searchMatchChanged.connect(self._on_viewer_search_match_changed)
        self.pdf_viewer.regionDrawn.connect(self._on_region_drawn)
        self.pdf_viewer.regionClicked.connect(self._on_region_clicked)
        self.pdf_viewer.regionContextMenuRequested.connect(self._on_region_context_menu)
        self._pdf_source: pdf_extract.PdfPageSource | None = None

        self.code_tree = CodeTreeWidget()
        self.code_tree.setHeaderHidden(True)
        self.code_tree.setColumnCount(2)
        self.code_tree.header().setStretchLastSection(False)
        self.code_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.code_tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.code_tree.setObjectName("codeTreePane")
        # Renaming goes through the context menu's dialog (_on_rename_code), so the
        # default double-click-to-edit-label trigger is disabled here to free up
        # double-click for applying the code to the viewer's selection instead.
        self.code_tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.code_tree.currentItemChanged.connect(self._on_code_selected)
        self.code_tree.itemDoubleClicked.connect(self._on_code_double_clicked)
        self.code_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.code_tree.customContextMenuRequested.connect(self._on_code_context_menu)
        self.code_tree.codeReparented.connect(self._on_code_reparented)

        self._code_items_by_id: dict[int, QTreeWidgetItem] = {}
        self._new_code_item: QTreeWidgetItem | None = None
        self._last_selected_code_id: int | None = None
        # "code": browsing every segment coded with a single code (picked from
        # the codebook tree), across the whole document. "cursor": showing
        # every code applied to whatever the viewer's cursor/selection is
        # currently touching, so simultaneously-applied codes on the same
        # span are all visible at once instead of only the most recent.
        self._segments_panel_mode: str = "code"
        self._segments_panel_code_id: int | None = None
        self._user_filter_overrides: dict[str, bool] = {}

        self.code_sort_combo = QComboBox()
        for value, label in CODE_SORT_OPTIONS:
            self.code_sort_combo.addItem(label, value)
        self.code_sort_combo.currentIndexChanged.connect(self._on_code_sort_changed)

        self.code_filter_input = CodeFilterLineEdit()
        self.code_filter_input.setObjectName("codeFilterInput")
        self.code_filter_input.setPlaceholderText("Filter codes, or type a new name and press Enter…")
        self.code_filter_input.textChanged.connect(self._on_code_filter_changed)
        self.code_filter_input.returnPressed.connect(self._on_code_filter_return_pressed)
        self.code_filter_input.cyclePressed.connect(self._on_code_filter_cycle)

        self.apply_code_button = QPushButton("Apply to Selection")
        self.apply_code_button.clicked.connect(self._on_apply_code)

        self.segment_code_label = QLabel()
        self.segment_code_label.setMargin(4)
        # A QLabel is never narrower than its whole text, so a long code name
        # would widen this pane and squeeze the document pane. Inside a
        # scroll area of its own it overflows instead, and follows the
        # segment list's horizontal scrollbar the way the segments do.
        self.segment_code_scroll = QScrollArea()
        self.segment_code_scroll.setWidget(self.segment_code_label)
        self.segment_code_scroll.setWidgetResizable(True)
        self.segment_code_scroll.setFrameShape(QFrame.NoFrame)
        self.segment_code_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.segment_code_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.segment_code_scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.segment_code_scroll.viewport().setAutoFillBackground(False)

        self.segment_list = QListWidget()
        self.segment_list.setObjectName("segmentListPane")
        self.segment_list.itemDoubleClicked.connect(self._on_segment_activated)
        self.segment_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.segment_list.customContextMenuRequested.connect(self._on_segment_list_context_menu)
        self.segment_list.horizontalScrollBar().valueChanged.connect(
            self.segment_code_scroll.horizontalScrollBar().setValue
        )

        self.user_filter_combo = CheckableComboBox()
        self.user_filter_combo.model().dataChanged.connect(self._on_user_filter_changed)

        code_panel = QWidget()
        code_layout = QVBoxLayout(code_panel)
        code_layout.setContentsMargins(0, 0, 0, 0)

        code_splitter = QSplitter(Qt.Vertical)

        tree_container = QWidget()
        # The Codebook pane as a whole (label, sort, filter, tree, Apply
        # button): the "(add new code)" placeholder stays up while focus is
        # anywhere in here, not only in the filter field.
        self.codebook_pane = tree_container
        tree_layout = QVBoxLayout(tree_container)
        tree_layout.setContentsMargins(0, 0, 0, 0)
        tree_layout.addWidget(QLabel("Codebook"))
        tree_layout.addWidget(self.code_sort_combo)
        tree_layout.addWidget(self.code_filter_input)
        tree_layout.addWidget(self.code_tree)
        tree_layout.addWidget(self.apply_code_button)
        code_splitter.addWidget(tree_container)

        segments_container = QWidget()
        segments_layout = QVBoxLayout(segments_container)
        segments_layout.setContentsMargins(0, 0, 0, 0)
        segments_layout.addWidget(QLabel("Coded Segments"))
        segments_layout.addWidget(self.user_filter_combo)
        segments_layout.addWidget(self.segment_code_scroll)
        segments_layout.addWidget(self.segment_list)
        code_splitter.addWidget(segments_container)

        code_layout.addWidget(code_splitter)

        self.username_label = QLabel()
        self.username_label.setAlignment(Qt.AlignCenter)
        self._update_username_label()

        self.insert_mode_button = QPushButton("Insert Mode")
        self.insert_mode_button.setCheckable(True)
        self.insert_mode_button.toggled.connect(self._on_insert_mode_button_toggled)

        self.line_position_label = QLabel()

        viewer_bottom_bar = QHBoxLayout()
        viewer_bottom_bar.addWidget(self.line_position_label)
        viewer_bottom_bar.addStretch()
        viewer_bottom_bar.addWidget(self.insert_mode_button)

        # Only one of the two is ever up: a document is either text or a PDF.
        self.viewer_stack = QStackedWidget()
        self.viewer_stack.addWidget(self.viewer)
        self.viewer_stack.addWidget(self.pdf_pane)

        viewer_container = QWidget()
        viewer_layout = QVBoxLayout(viewer_container)
        viewer_layout.setContentsMargins(0, 0, 0, 0)
        viewer_layout.addWidget(self.viewer_stack, 1)
        viewer_layout.addWidget(self.username_label)
        viewer_layout.addLayout(viewer_bottom_bar)

        splitter = QSplitter()
        splitter.addWidget(self.document_list)
        splitter.addWidget(viewer_container)
        splitter.addWidget(code_panel)
        splitter.setStretchFactor(1, 1)
        # Room for the document pane's three columns; the text gets the rest.
        splitter.setSizes([385, 505, 260])
        self.setCentralWidget(splitter)

        self._build_menu()
        self._update_actions_enabled()
        self.statusBar().showMessage("No project open")

        self.vim_mode_label = QLabel()
        self.statusBar().addPermanentWidget(self.vim_mode_label)

        self.search_label = QLabel()
        self.statusBar().addPermanentWidget(self.search_label)

        self.search_match_label = QLabel()
        self.statusBar().addPermanentWidget(self.search_match_label)

        self._apply_theme()
        self._panes = (
            self.document_list,
            self.viewer,
            self.pdf_viewer,
            self.code_tree,
            self.segment_list,
        )

        QApplication.instance().installEventFilter(self)
        QApplication.instance().focusChanged.connect(self._on_focus_changed)

    @property
    def active_viewer(self):
        """Whichever pane is showing the open document: text or PDF.

        The two are interchangeable as far as the rest of this window is
        concerned — both carry the document's text in a QTextDocument, answer
        the same cursor and selection calls, and run the same vim keys (see
        `ui/vim_keys.py`) — so every coding path can be written once.
        """
        return self.pdf_viewer if self._pdf_source is not None else self.viewer

    def closeEvent(self, event) -> None:
        QApplication.instance().removeEventFilter(self)
        QApplication.instance().focusChanged.disconnect(self._on_focus_changed)
        super().closeEvent(event)

    def _on_focus_changed(self, _old, new) -> None:
        for pane in self._panes:
            focused = new is not None and (pane is new or pane.isAncestorOf(new))
            pane.setProperty("focused", focused)
            pane.style().unpolish(pane)
            pane.style().polish(pane)
        self._update_new_code_placeholder()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.KeyPress:
            # These pane shortcuts (Space, Escape, x, c, ?, ...) are only meant to
            # apply while focus is somewhere inside this window's own panes. When a
            # separate top-level widget has focus instead — most commonly a modal
            # dialog like the code description editor — this filter
            # must stand down entirely, or it'll steal keys (e.g. swallowing Space
            # meant to be typed into the dialog's text box) that were never meant
            # for these shortcuts at all.
            focus_widget = QApplication.focusWidget()
            if focus_widget is None or (focus_widget is not self and not self.isAncestorOf(focus_widget)):
                return super().eventFilter(watched, event)

            # While the viewer is awaiting the f/F target character, every global
            # shortcut below must stand down for this one keypress so the
            # character reaches VimTextViewer's own key handling intact, whatever
            # key it happens to be (including keys like x/c/Enter that would
            # otherwise be hijacked as coding shortcuts).
            if QApplication.focusWidget() is self.active_viewer and self.active_viewer.awaiting_find_char:
                return super().eventFilter(watched, event)

            # In insert mode the viewer is an ordinary text editor; every key
            # (including ones global shortcuts would otherwise hijack, like
            # Space/Enter/x/c/?) must reach VimTextViewer's own key handling
            # so typing/editing works normally.
            if QApplication.focusWidget() is self.active_viewer and self.active_viewer.mode == VimTextViewer.INSERT:
                return super().eventFilter(watched, event)

            # While the viewer is composing a search string, key presses that would
            # otherwise act on its (search-preview) selection must fall through to
            # VimTextViewer's own key handling instead, so typed text always reaches
            # the search buffer rather than being hijacked as a coding shortcut.
            viewer_searching = (
                QApplication.focusWidget() is self.active_viewer
                and self.active_viewer.mode == VimTextViewer.SEARCH
            )
            if event.key() == Qt.Key_Space:
                if not viewer_searching and QApplication.focusWidget() is not self.code_filter_input:
                    self.code_filter_input.setFocus()
                    self.code_filter_input.selectAll()
                    return True
            elif event.key() == Qt.Key_Escape:
                if QApplication.focusWidget() is not self.active_viewer:
                    self.active_viewer.setFocus()
                    return True
            elif event.key() in (Qt.Key_Up, Qt.Key_Down):
                if (
                    not viewer_searching
                    and QApplication.focusWidget() is self.active_viewer
                    and self.active_viewer.textCursor().hasSelection()
                ):
                    self._cycle_matched_code(-1 if event.key() == Qt.Key_Up else 1)
                    return True
            elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if not viewer_searching and QApplication.focusWidget() is self.active_viewer:
                    current = self.code_tree.currentItem()
                    if current is not None and self._apply_code_to_viewer_selection(
                        current.data(0, Qt.UserRole)
                    ):
                        self.active_viewer.exit_visual_mode()
                        return True
            elif event.key() == Qt.Key_X:
                if QApplication.focusWidget() is self.active_viewer:
                    if self.active_viewer.mode == VimTextViewer.VISUAL:
                        self._delete_segments_in_viewer_selection()
                        self.active_viewer.exit_visual_mode()
                        return True
                    elif self.active_viewer.mode == VimTextViewer.NORMAL:
                        self._delete_segments_at_cursor()
                        return True
            elif event.key() == Qt.Key_C:
                if QApplication.focusWidget() is self.active_viewer and self.active_viewer.mode in (
                    VimTextViewer.NORMAL,
                    VimTextViewer.VISUAL,
                ):
                    # In visual mode, drop the selection first (leaving the
                    # cursor at its moving end) and then jump as normal mode does.
                    self.active_viewer.exit_visual_mode()
                    shift = bool(event.modifiers() & Qt.ShiftModifier)
                    self._jump_to_adjacent_segment(-1 if shift else 1)
                    return True
            elif event.key() == Qt.Key_Question:
                if not viewer_searching and QApplication.focusWidget() is self.active_viewer:
                    self._on_show_shortcuts()
                    return True
            elif event.key() == Qt.Key_U:
                if (
                    QApplication.focusWidget() is self.active_viewer
                    and self.active_viewer.mode == VimTextViewer.NORMAL
                    and not event.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier | Qt.MetaModifier)
                ):
                    self.undo()
                    return True
            elif event.key() == Qt.Key_R:
                # On macOS Qt reports the physical Ctrl key as MetaModifier
                # (and Cmd as ControlModifier); accept either, as Ctrl+E does.
                if (
                    QApplication.focusWidget() is self.active_viewer
                    and self.active_viewer.mode == VimTextViewer.NORMAL
                    and event.modifiers() & (Qt.ControlModifier | Qt.MetaModifier)
                ):
                    self.redo()
                    return True
        return super().eventFilter(watched, event)

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("&File")

        # -- Project management -------------------------------------------
        new_action = QAction("&New Project…", self)
        new_action.triggered.connect(self._on_new_project)
        file_menu.addAction(new_action)

        open_action = QAction("&Open Project…", self)
        open_action.triggered.connect(self._on_open_project)
        file_menu.addAction(open_action)

        self.recent_projects_menu = QMenu("Open &Recent", self)
        file_menu.addMenu(self.recent_projects_menu)
        self._refresh_recent_projects_menu()

        self.open_tutorial_action = QAction("Open &Tutorial", self)
        self.open_tutorial_action.triggered.connect(self.open_tutorial_project)
        file_menu.addAction(self.open_tutorial_action)

        file_menu.addSeparator()

        # -- Project contents: import/export, require an open project -----
        self.project_section_action = QAction(PROJECT_SECTION_LABEL_CLOSED, self)
        self.project_section_action.setEnabled(False)
        file_menu.addAction(self.project_section_action)

        self.import_action = QAction(IMPORT_LABEL, self)
        self.import_action.triggered.connect(self._on_import_document)
        file_menu.addAction(self.import_action)

        self.merge_project_action = QAction("Merge Project…", self)
        self.merge_project_action.triggered.connect(self._on_merge_project)
        file_menu.addAction(self.merge_project_action)

        self.export_csv_action = QAction("Export Segments (&CSV)…", self)
        self.export_csv_action.triggered.connect(self._on_export_csv)
        file_menu.addAction(self.export_csv_action)

        self.export_json_action = QAction("Export Segments (&JSON)…", self)
        self.export_json_action.triggered.connect(self._on_export_json)
        file_menu.addAction(self.export_json_action)

        self.export_codebook_action = QAction("Export Codebook (CSV)…", self)
        self.export_codebook_action.triggered.connect(self._on_export_codebook_csv)
        file_menu.addAction(self.export_codebook_action)

        self.export_code_frequency_menu = QMenu("Export Code Frequency Report", self)
        file_menu.addMenu(self.export_code_frequency_menu)

        self.export_code_frequency_csv_action = QAction("Code Frequency Report (CSV)…", self)
        self.export_code_frequency_csv_action.triggered.connect(
            self._on_export_code_frequency_csv
        )
        self.export_code_frequency_menu.addAction(self.export_code_frequency_csv_action)

        self.export_code_frequency_json_action = QAction("Code Frequency Report (JSON)…", self)
        self.export_code_frequency_json_action.triggered.connect(
            self._on_export_code_frequency_json
        )
        self.export_code_frequency_menu.addAction(self.export_code_frequency_json_action)

        self.export_code_user_frequency_csv_action = QAction(
            "Code/User Frequency Report (CSV)…", self
        )
        self.export_code_user_frequency_csv_action.triggered.connect(
            self._on_export_code_user_frequency_csv
        )
        self.export_code_frequency_menu.addAction(self.export_code_user_frequency_csv_action)

        self.export_code_user_frequency_json_action = QAction(
            "Code/User Frequency Report (JSON)…", self
        )
        self.export_code_user_frequency_json_action.triggered.connect(
            self._on_export_code_user_frequency_json
        )
        self.export_code_frequency_menu.addAction(self.export_code_user_frequency_json_action)

        self.close_project_action = QAction("&Close Project", self)
        self.close_project_action.triggered.connect(self.close_project)
        file_menu.addAction(self.close_project_action)

        file_menu.addSeparator()

        # -- Application ----------------------------------------------------
        quit_action = QAction("&Quit", self)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        edit_menu = self.menuBar().addMenu("&Edit")

        self.undo_action = QAction(UNDO_LABEL, self)
        self.undo_action.setShortcut(QKeySequence("Ctrl+Z"))
        self.undo_action.triggered.connect(self.undo)
        edit_menu.addAction(self.undo_action)

        self.redo_action = QAction(REDO_LABEL, self)
        # Spelled out rather than QKeySequence.Redo, which is Ctrl+Y on
        # Windows and Linux — the vim scroll-up key in the document pane.
        self.redo_action.setShortcut(QKeySequence("Ctrl+Shift+Z"))
        self.redo_action.triggered.connect(self.redo)
        edit_menu.addAction(self.redo_action)

        edit_menu.addSeparator()

        self.show_edit_history_action = QAction("Show Edit &History…", self)
        self.show_edit_history_action.triggered.connect(self._on_show_edit_history)
        edit_menu.addAction(self.show_edit_history_action)

        view_menu = self.menuBar().addMenu("&View")

        self.code_frequency_action = QAction("&Code Frequency Report…", self)
        self.code_frequency_action.triggered.connect(self._on_code_frequency_report)
        view_menu.addAction(self.code_frequency_action)

        self.code_user_frequency_action = QAction("Code/&User Frequency Report…", self)
        self.code_user_frequency_action.triggered.connect(self._on_code_user_frequency_report)
        view_menu.addAction(self.code_user_frequency_action)

        settings_menu = self.menuBar().addMenu("&Settings")

        preferences_action = QAction("&Preferences…", self)
        preferences_action.setMenuRole(QAction.MenuRole.NoRole)
        preferences_action.triggered.connect(self._on_show_preferences)
        settings_menu.addAction(preferences_action)

        settings_menu.addSeparator()

        self.font_size_action = QAction(self)
        self.font_size_action.setEnabled(False)
        settings_menu.addAction(self.font_size_action)

        self.increase_font_size_action = QAction("&Increase Font Size", self)
        # Ctrl++ needs Shift on most layouts, so accept the unshifted Ctrl+=
        # (what users actually press) as an equivalent.
        self.increase_font_size_action.setShortcuts(
            [QKeySequence("Ctrl++"), QKeySequence("Ctrl+=")]
        )
        self.increase_font_size_action.triggered.connect(self.increase_font_size)
        settings_menu.addAction(self.increase_font_size_action)

        self.decrease_font_size_action = QAction("&Decrease Font Size", self)
        self.decrease_font_size_action.setShortcut(QKeySequence("Ctrl+-"))
        self.decrease_font_size_action.triggered.connect(self.decrease_font_size)
        settings_menu.addAction(self.decrease_font_size_action)

        self._update_font_size_menu()

    # -- Dialog-triggering slots -------------------------------------------

    def _on_new_project(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(self, "New Project", "", PROJECT_FILTER)
        if not path_str:
            return
        if not path_str.endswith(".sqlite"):
            path_str += ".sqlite"
        path = Path(path_str)
        self.create_project(path)
        self._ensure_username()

    def _on_open_project(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(self, "Open Project", "", PROJECT_FILTER)
        if not path_str:
            return
        path = Path(path_str)
        self.open_project(path)
        self._ensure_username()

    def _on_open_recent_project(self, path: Path) -> None:
        self.open_project(path)
        self._ensure_username()

    def _ensure_username(self) -> str | None:
        """Prompt for a username the first time this machine's app install is
        used, then reuse the stored name silently from then on."""
        existing = user.read_username()
        if existing:
            self.username = existing
            self._update_username_label()
            self._apply_active_user_default_filter()
            return existing
        name, ok = QInputDialog.getText(self, "Username", "Enter your username:")
        name = name.strip() if ok else ""
        if not name:
            return None
        user.write_username(name)
        self.username = name
        self._update_username_label()
        self._apply_active_user_default_filter()
        return name

    def _on_change_username(self) -> None:
        name, ok = QInputDialog.getText(
            self, "Change Username", "Enter your username:", text=self.username or ""
        )
        name = name.strip() if ok else ""
        if not name:
            return
        user.write_username(name)
        self.username = name
        self._update_username_label()
        self._apply_active_user_default_filter()

    def _apply_active_user_default_filter(self) -> None:
        """Re-derive the user filter's defaults now that `self.username` is known.

        `_set_connection` populates the filter before the active username is
        established (it's read from a sidecar file after the connection is
        opened), so its "select only the active user" default can't take
        effect until this runs.
        """
        self._refresh_user_filter()
        self._refresh_codes()
        self._refresh_highlights()
        self._render_segments_panel()

    def _update_username_label(self) -> None:
        self.username_label.setText(self.username or NO_USERNAME_TEXT)

    def _on_import_document(self) -> None:
        # Plural, so the dialog accepts a shift/ctrl-click multi-selection.
        path_strs, _ = QFileDialog.getOpenFileNames(
            self, "Import Documents", "", TEXT_FILTER
        )
        if not path_strs:
            return
        several = len(path_strs) > 1
        buttons = QMessageBox.Yes | QMessageBox.No
        if several:
            buttons |= QMessageBox.YesToAll | QMessageBox.NoToAll
        # Set once the user answers "to All", so later duplicates skip the prompt.
        blanket_answer = None
        for path_str in path_strs:
            path = Path(path_str)
            if self.conn is not None and db.get_document_by_name(self.conn, path.name) is not None:
                reply = blanket_answer
                if reply is None:
                    reply = QMessageBox.question(
                        self,
                        "Document Already Imported",
                        f"A document named “{path.name}” has already been imported. "
                        "Overwrite it?",
                        buttons,
                        QMessageBox.No,
                    )
                    if reply == QMessageBox.YesToAll:
                        blanket_answer = reply = QMessageBox.Yes
                    elif reply == QMessageBox.NoToAll:
                        blanket_answer = reply = QMessageBox.No
                if reply == QMessageBox.Yes:
                    self.import_document(path, overwrite=True)
                continue
            self.import_document(path)

    def _on_merge_project(self) -> None:
        if self.conn is None:
            return
        path_str, _ = QFileDialog.getOpenFileName(
            self, "Merge Project", "", PROJECT_FILTER
        )
        if not path_str:
            return
        path = Path(path_str)
        if self.project_path is not None and path.resolve() == self.project_path.resolve():
            QMessageBox.information(
                self, "Merge Project", "That is the project already open."
            )
            return
        try:
            other = db.connect_copy(path)
        except sqlite3.Error as exc:
            QMessageBox.warning(
                self, "Merge Project", f"Could not open {path.name}: {exc}"
            )
            return
        try:
            plan = project_merge.plan_merge(self.conn, other)
            dialog = MergeProjectDialog(plan, path.name, parent=self)
            if dialog.exec() != QDialog.Accepted:
                return
            result = self.merge_project(other, plan, dialog.use_other_ids(), path.stem)
        finally:
            other.close()
        lines = [
            f"Added {result.documents_added} document(s), {result.codes_added} "
            f"code(s) and {result.segments_added} coded segment(s).",
        ]
        if result.codes_updated:
            lines.append(
                f"Took the other project's version of {result.codes_updated} code(s)."
            )
        if result.documents_renamed:
            lines.append(
                "\nThese documents have the same name but different text in the two "
                "projects, so the other project's copy was added separately:"
            )
            lines.extend(f"  {old} → {new}" for old, new in result.documents_renamed)
        QMessageBox.information(self, "Merge Project", "\n".join(lines))

    def _on_document_selected(
        self, current: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None
    ) -> None:
        self.active_viewer.exit_visual_mode()
        self.active_viewer.exit_insert_mode()
        if current is None or self.conn is None:
            self._current_document_id = None
            self._load_pdf_pane(None)
            self.active_viewer.clear()
            self.active_viewer.refresh_search_status()
            self.active_viewer.set_code_highlights([])
            self._refresh_codes()
            self._on_viewer_cursor_moved()
            return
        doc_id = current.data(0, Qt.UserRole)
        doc = db.get_document(self.conn, doc_id)
        self._current_document_id = doc_id
        # The pane comes up first: it decides which viewer `active_viewer` is,
        # and the content has to go into that one.
        self._load_pdf_pane(doc)
        self.active_viewer.setPlainText(doc.content if doc else "")
        # A match count belongs to the document it was counted in.
        self.active_viewer.refresh_search_status()
        self._refresh_highlights()
        self._refresh_codes()
        self._on_viewer_cursor_moved()

    def _on_viewer_mode_changed(self, mode: str) -> None:
        if mode != VimTextViewer.INSERT:
            self._close_typing_step()
        if mode == VimTextViewer.VISUAL:
            self.vim_mode_label.setText("-- VISUAL --")
        elif mode == VimTextViewer.SEARCH:
            self.vim_mode_label.setText("-- SEARCH --")
        elif mode == VimTextViewer.INSERT:
            self.vim_mode_label.setText("-- INSERT --")
        else:
            self.vim_mode_label.setText("")
        if mode == VimTextViewer.INSERT:
            self.vim_mode_label.setStyleSheet(INSERT_MODE_LABEL_STYLE)
        elif mode == VimTextViewer.VISUAL:
            self.vim_mode_label.setStyleSheet(VISUAL_MODE_LABEL_STYLE)
        elif mode == VimTextViewer.SEARCH:
            self.vim_mode_label.setStyleSheet(SEARCH_MODE_LABEL_STYLE)
        else:
            self.vim_mode_label.setStyleSheet("")
        self.insert_mode_button.blockSignals(True)
        self.insert_mode_button.setChecked(mode == VimTextViewer.INSERT)
        self.insert_mode_button.blockSignals(False)

    def _on_insert_mode_button_toggled(self, checked: bool) -> None:
        if checked:
            self.active_viewer.enter_insert_mode()
        else:
            self.active_viewer.exit_insert_mode()
        self.active_viewer.setFocus()

    def _on_viewer_search_text_changed(self, text: str) -> None:
        self.search_label.setText(f"/{text}" if text else "")

    def _on_viewer_search_match_changed(self, index: int, total: int) -> None:
        if total < 0:
            self.search_match_label.setText("")
        else:
            # "x" when the cursor isn't on a match, as when there are none.
            self.search_match_label.setText(f"{index or 'x'}/{total}")

    def _update_line_position_label(self) -> None:
        total_lines = self.active_viewer.document().blockCount()
        current_line = self.active_viewer.textCursor().blockNumber() + 1
        percentage = round(current_line / total_lines * 100)
        self.line_position_label.setText(f"{current_line}/{percentage}%")

    def _on_code_selected(
        self, current: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None
    ) -> None:
        if current is not None:
            self._last_selected_code_id = current.data(0, Qt.UserRole)
        self._show_segments_for_code(current.data(0, Qt.UserRole) if current is not None else None)

    def _on_code_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        # Deliberately leaves the viewer's selection and focus untouched (unlike
        # the code-filter's Enter-to-apply, which collapses the selection) so
        # double-clicking further codes keeps applying them to the same span.
        if item is self._new_code_item:
            self._create_and_apply_new_code(self.code_filter_input.text().strip())
            return
        self._apply_code_to_viewer_selection(item.data(0, Qt.UserRole))

    def _on_code_sort_changed(self, index: int) -> None:
        self._code_sort_mode = self.code_sort_combo.itemData(index)
        self._refresh_codes()

    def _on_code_reparented(self, code_id: int, new_parent_id: int | None) -> None:
        if self.conn is None:
            return
        try:
            self.reparent_code(code_id, new_parent_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Move", str(exc))
            self._refresh_codes()

    def _on_code_filter_changed(self, text: str) -> None:
        self._apply_code_filter(text)
        self._update_new_code_placeholder()
        self._sync_matched_code_selection()

    def _on_code_filter_cycle(self, direction: int) -> None:
        self._cycle_matched_code(direction)

    def _on_code_filter_return_pressed(self) -> None:
        if self.conn is None:
            return
        text = self.code_filter_input.text().strip()
        if not text:
            return

        if self._new_code_item is not None and self.code_tree.currentItem() is self._new_code_item:
            self._create_and_apply_new_code(text)
            return

        matches = self._matching_code_items(text)
        if matches:
            code_id = self._current_or_first_match_id(matches)
            if self._apply_code_to_viewer_selection(code_id):
                self.active_viewer.exit_visual_mode()
                self.active_viewer.setFocus()
            else:
                self._select_code(code_id)
            return

        self._create_and_apply_new_code(text)

    @_undoable_action("Add and Apply Code", in_document=True)
    def _create_and_apply_new_code(self, text: str) -> None:
        code = self.add_code(text)
        self.code_filter_input.clear()
        self._select_code(code.id)
        if self._apply_code_to_viewer_selection(code.id):
            self.active_viewer.exit_visual_mode()
            self.active_viewer.setFocus()

    def _on_apply_code(self) -> None:
        if self._current_document_id is None:
            QMessageBox.information(self, "No Document", "Open a document first.")
            return
        cursor = self.active_viewer.textCursor()
        if not cursor.hasSelection():
            QMessageBox.information(self, "No Selection", "Select some text in the document first.")
            return
        code_item = self.code_tree.currentItem()
        if code_item is None:
            QMessageBox.information(self, "No Code Selected", "Select a code to apply first.")
            return
        if code_item is self._new_code_item:
            self._create_and_apply_new_code(self.code_filter_input.text().strip())
            return
        self._apply_code_to_viewer_selection(code_item.data(0, Qt.UserRole))

    def _on_code_context_menu(self, pos) -> None:
        if self.conn is None:
            return
        item = self.code_tree.itemAt(pos)
        if item is None or item is self._new_code_item:
            return
        code_id = item.data(0, Qt.UserRole)
        code = db.get_code(self.conn, code_id)

        menu = QMenu(self)
        new_child_action = menu.addAction("New Child Code…")
        rename_action = menu.addAction("Rename…")
        edit_description_action = menu.addAction("Edit Description…")
        unparent_action = menu.addAction("Unparent (move to top level)")
        unparent_action.setEnabled(code is not None and code.parent_id is not None)

        # Child codes take their color from their root ancestor, so the menu is
        # greyed out and relabelled to say so rather than offering a no-op pick.
        is_root_code = code is not None and code.parent_id is None
        color_menu = menu.addMenu("Assign Base Color" if is_root_code else "(Inherits parent color)")
        color_menu.setEnabled(is_root_code)
        color_actions = {}
        for color_class in ASSIGNABLE_COLOR_CLASSES if is_root_code else ():
            label = BASE_COLOR_CLASS_NAMES.get(color_class, color_class)
            is_current = code is not None and code.color_class == color_class
            action = QWidgetAction(color_menu)
            action.setCheckable(True)
            action.setChecked(is_current)
            button = QPushButton(("✓ " if is_current else "   ") + label, color_menu)
            button.setFlat(True)
            button.setStyleSheet(
                f"QPushButton {{ color: {color_class}; text-align: left; padding: 4px 20px;"
                f" border: none; background: transparent;"
                f" font-weight: {'bold' if is_current else 'normal'}; }}"
                "QPushButton:hover { background: rgba(128, 128, 128, 60); }"
            )
            button.clicked.connect(lambda checked=False, a=action: (a.trigger(), menu.close()))
            action.setDefaultWidget(button)
            color_menu.addAction(action)
            color_actions[action] = color_class

        merge_action = menu.addAction("Merge Codes…")
        delete_action = menu.addAction("Delete…")

        chosen = self._exec_context_menu(menu, self.code_tree.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is new_child_action:
            self._on_new_child_code(code_id)
        elif chosen is rename_action:
            self._on_rename_code(code_id, item.text(0))
        elif chosen is edit_description_action:
            self._on_edit_code_description(code_id, code.description if code else None)
        elif chosen is unparent_action:
            self.reparent_code(code_id, None)
        elif chosen in color_actions:
            self.set_code_base_color(code_id, color_actions[chosen])
        elif chosen is merge_action:
            self._on_merge_codes(code_id)
        elif chosen is delete_action:
            self._on_delete_code(code_id, item.text(0))

    def _on_document_context_menu(self, pos) -> None:
        if self.conn is None:
            return
        item = self.document_list.itemAt(pos)
        if item is None:
            return
        menu = QMenu(self)
        delete_action = menu.addAction("Delete…")
        chosen = self._exec_context_menu(menu, self.document_list.viewport().mapToGlobal(pos))
        if chosen is delete_action:
            self._on_delete_document(item.data(0, Qt.UserRole), item.text(0))

    def _on_delete_document(self, document_id: int, name: str) -> None:
        if self._confirm_delete_document(name):
            self.delete_document(document_id)

    def _confirm_delete_document(self, name: str) -> bool:
        """Ask before deleting, with buttons that say what they do.

        Kept separate so tests can stub the modal dialog out.
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Delete Document")
        box.setText(
            f"Delete “{name}”? Its coded segments will be removed; the codes "
            "themselves stay in the codebook. Edit > Undo brings it back."
        )
        delete_button = box.addButton("Delete", QMessageBox.DestructiveRole)
        cancel_button = box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(cancel_button)
        box.setEscapeButton(cancel_button)
        box.exec()
        return box.clickedButton() is delete_button

    def _on_new_child_code(self, parent_id: int) -> None:
        name, ok = QInputDialog.getText(self, "New Child Code", "Code name:")
        if not ok or not name.strip():
            return
        self.add_code(name.strip(), parent_id=parent_id)

    def _on_rename_code(self, code_id: int, current_name: str) -> None:
        name, ok = QInputDialog.getText(self, "Rename Code", "Code name:", text=current_name)
        if not ok or not name.strip():
            return
        self.rename_code(code_id, name.strip())

    def _on_edit_code_description(self, code_id: int, current_description: str | None) -> None:
        dialog = CodeDescriptionDialog(current_description or "", self)
        if dialog.exec() != QDialog.Accepted:
            return
        self.edit_code_description(code_id, dialog.description().strip())

    def _on_delete_code(self, code_id: int, name: str) -> None:
        reply = QMessageBox.question(
            self,
            "Delete Code",
            f"Delete “{name}”? Its coded segments will be removed, and any "
            "child codes will move up to take its place.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        self.delete_code(code_id)

    def _on_merge_codes(self, code_id: int) -> None:
        if self.conn is None:
            return
        codes_by_id = {code.id: code for code in db.list_codes(self.conn)}
        if len(codes_by_id) < 2:
            QMessageBox.information(
                self, "Merge Codes", "There must be at least two codes to merge."
            )
            return
        options = sorted(
            ((cid, reporting.code_path(codes_by_id, cid)) for cid in codes_by_id),
            key=lambda pair: pair[1],
        )
        dialog = MergeCodesDialog(options, default_merge_id=code_id, parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        keep_id, merge_id = dialog.keep_id(), dialog.merge_id()

        other_user_codes = [
            codes_by_id[cid].name
            for cid in (keep_id, merge_id)
            if self._code_has_other_user_segments(cid)
        ]
        if other_user_codes:
            reply = QMessageBox.warning(
                self,
                "Merge Codes",
                "The following code(s) have segments coded by a user other "
                f"than the active user: {', '.join(other_user_codes)}.\n\n"
                "Merge anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        try:
            self.merge_codes(keep_id, merge_id)
        except ValueError as exc:
            QMessageBox.warning(self, "Merge Codes", str(exc))

    def _code_has_other_user_segments(self, code_id: int) -> bool:
        return any(
            segment.created_by and segment.created_by != self.username
            for segment in db.list_segments_for_code(self.conn, code_id)
        )

    def _on_segment_activated(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.UserRole)
        if data is None or data[0] != "segment":
            return  # a group header in the grouped-by-code view, not a segment
        _, document_id, start, end, _code_id = data
        self._select_document(document_id)
        cursor = self.active_viewer.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        self.active_viewer.setTextCursor(cursor)
        self.active_viewer.center_range(start, end)

    def _on_segment_list_context_menu(self, pos) -> None:
        if self.conn is None:
            return
        item = self.segment_list.itemAt(pos)
        if item is None:
            return
        data = item.data(Qt.UserRole)
        if data is None:
            return
        if data[0] == "code_header":
            code_id = data[1]
        elif data[0] == "segment":
            code_id = data[4]
        else:
            return

        menu = QMenu(self)
        remove_action = menu.addAction("Remove code from selection in Text Pane")
        chosen = menu.exec(self.segment_list.viewport().mapToGlobal(pos))
        if chosen is remove_action:
            self._remove_code_from_viewer_selection(code_id)

    def _on_viewer_context_menu(self, pos) -> None:
        # Start from the viewer's own standard menu (Copy, Select All, ...) so
        # right-clicking off a coded segment still behaves like a normal
        # read-only text edit.
        menu = self.active_viewer.createStandardContextMenu()
        delete_actions = {}
        if self.conn is not None and self._current_document_id is not None:
            position = self.active_viewer.cursorForPosition(pos).position()
            segments = db.list_segments_for_document(self.conn, self._current_document_id)
            intersecting = [s for s in segments if s.start_offset <= position < s.end_offset]
            if intersecting:
                codes_by_id = {code.id: code for code in db.list_codes(self.conn)}
                menu.addSeparator()
                for segment in intersecting:
                    code = codes_by_id.get(segment.code_id)
                    label = f'Delete Segment ("{code.name}")' if code else "Delete Segment"
                    delete_actions[menu.addAction(label)] = segment.id

        chosen = self._exec_context_menu(menu, self.active_viewer.viewport().mapToGlobal(pos))
        if chosen in delete_actions:
            self._delete_segment(delete_actions[chosen])

    def _exec_context_menu(self, menu: QMenu, global_pos):
        """Thin wrapper around QMenu.exec so tests can stub out the modal
        popup (PySide6 doesn't allow monkeypatching QMenu.exec itself)."""
        return menu.exec(global_pos)

    @_undoable_action("Remove Code", in_document=True)
    def _delete_segment(self, segment_id: int) -> None:
        if self.conn is None:
            return
        db.delete_segment(self.conn, segment_id)
        self._refresh_user_filter()
        self._refresh_codes()
        self._refresh_highlights()
        self._segments_panel_mode = "cursor"
        self._render_segments_panel()

    def _on_export_csv(self) -> None:
        if self.conn is None:
            return
        path_str, _ = QFileDialog.getSaveFileName(self, "Export Segments (CSV)", "", CSV_FILTER)
        if not path_str:
            return
        if not path_str.endswith(".csv"):
            path_str += ".csv"
        count = reporting.export_segments_csv(self.conn, path_str)
        QMessageBox.information(self, "Export Complete", f"Exported {count} segment(s).")

    def _on_export_json(self) -> None:
        if self.conn is None:
            return
        path_str, _ = QFileDialog.getSaveFileName(self, "Export Segments (JSON)", "", JSON_FILTER)
        if not path_str:
            return
        if not path_str.endswith(".json"):
            path_str += ".json"
        count = reporting.export_segments_json(self.conn, path_str)
        QMessageBox.information(self, "Export Complete", f"Exported {count} segment(s).")

    def _on_export_codebook_csv(self) -> None:
        if self.conn is None:
            return
        path_str, _ = QFileDialog.getSaveFileName(self, "Export Codebook (CSV)", "", CSV_FILTER)
        if not path_str:
            return
        if not path_str.endswith(".csv"):
            path_str += ".csv"
        count = reporting.export_codebook_csv(self.conn, path_str)
        QMessageBox.information(self, "Export Complete", f"Exported {count} code(s).")

    def _on_export_code_frequency_csv(self) -> None:
        if self.conn is None:
            return
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export Code Frequency Report (CSV)", "", CSV_FILTER
        )
        if not path_str:
            return
        if not path_str.endswith(".csv"):
            path_str += ".csv"
        count = reporting.export_code_frequency_csv(self.conn, path_str)
        QMessageBox.information(self, "Export Complete", f"Exported {count} code(s).")

    def _on_export_code_frequency_json(self) -> None:
        if self.conn is None:
            return
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export Code Frequency Report (JSON)", "", JSON_FILTER
        )
        if not path_str:
            return
        if not path_str.endswith(".json"):
            path_str += ".json"
        count = reporting.export_code_frequency_json(self.conn, path_str)
        QMessageBox.information(self, "Export Complete", f"Exported {count} code(s).")

    def _on_export_code_user_frequency_csv(self) -> None:
        if self.conn is None:
            return
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export Code/User Frequency Report (CSV)", "", CSV_FILTER
        )
        if not path_str:
            return
        if not path_str.endswith(".csv"):
            path_str += ".csv"
        count = reporting.export_code_user_frequency_csv(self.conn, path_str)
        QMessageBox.information(self, "Export Complete", f"Exported {count} row(s).")

    def _on_export_code_user_frequency_json(self) -> None:
        if self.conn is None:
            return
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export Code/User Frequency Report (JSON)", "", JSON_FILTER
        )
        if not path_str:
            return
        if not path_str.endswith(".json"):
            path_str += ".json"
        count = reporting.export_code_user_frequency_json(self.conn, path_str)
        QMessageBox.information(self, "Export Complete", f"Exported {count} row(s).")

    def _on_code_frequency_report(self) -> None:
        if self.conn is None:
            return
        rows = reporting.code_frequency(self.conn)
        dialog = CodeFrequencyDialog(rows, self)
        dialog.exec()

    def _on_code_user_frequency_report(self) -> None:
        if self.conn is None:
            return
        rows = reporting.code_user_frequency(self.conn)
        dialog = CodeUserFrequencyDialog(rows, self)
        dialog.exec()

    def _on_show_edit_history(self) -> None:
        if self.conn is None:
            return
        dialog = EditHistoryDialog(self.edit_history(), self)
        dialog.undoRequested.connect(lambda: self._step_from_history_dialog(dialog, self.undo))
        dialog.redoRequested.connect(lambda: self._step_from_history_dialog(dialog, self.redo))
        dialog.exec()

    def _step_from_history_dialog(self, dialog: EditHistoryDialog, step) -> None:
        """Undo or redo for the Edit History dialog, then redraw its list so
        the edit just undone greys out (or just redone turns back)."""
        step()
        dialog.set_rows(self.edit_history())

    def _on_show_shortcuts(self) -> None:
        dialog = ShortcutsDialog(self)
        dialog.exec()

    def _on_show_preferences(self) -> None:
        dialog = PreferencesDialog(
            self._dark_mode, self._font_scale_percent, self._history_limit, self
        )
        dialog.darkModeToggled.connect(self.set_dark_mode)
        dialog.fontScaleChanged.connect(self.set_font_scale)
        dialog.historyLimitChanged.connect(self.set_history_limit)
        dialog.changeUsernameRequested.connect(self._on_change_username)
        dialog.exec()

    # -- Testable logic, independent of QFileDialog / QMessageBox ---------

    def set_dark_mode(self, enabled: bool) -> None:
        self._dark_mode = enabled
        self._settings.setValue(DARK_MODE_KEY, enabled)
        self._apply_theme()

    def _apply_theme(self) -> None:
        theme_style = DARK_THEME_STYLE if self._dark_mode else LIGHT_THEME_STYLE
        self.setStyleSheet(
            theme_style + PANE_FOCUS_STYLE + font_scale_style(self._font_scale_percent)
        )
        self.viewer.set_theme(self._dark_mode)
        self.pdf_viewer.set_theme(self._dark_mode)
        self._fit_segment_code_scroll()

    @property
    def font_scale_percent(self) -> int:
        return self._font_scale_percent

    def set_font_scale(self, percent: int) -> None:
        """Resize the whole application's font to `percent` of the default."""
        self._font_scale_percent = clamp_font_scale(percent)
        self._settings.setValue(FONT_SCALE_KEY, self._font_scale_percent)
        apply_font_scale(self._font_scale_percent)
        # The stylesheet carries the size too — see font_scale.font_scale_style.
        self._apply_theme()
        self._update_font_size_menu()

    @property
    def history_limit(self) -> int:
        return self._history_limit

    @staticmethod
    def _clamp_history_limit(limit: int) -> int:
        return max(MIN_HISTORY_LIMIT, min(MAX_HISTORY_LIMIT, int(limit)))

    def set_history_limit(self, limit: int) -> None:
        """Keep at most `limit` undoable steps from now on.

        A project's oldest steps beyond the limit are dropped the next time
        it records one, not straight away, so passing through a small number
        on the way to another one doesn't throw history away.
        """
        self._history_limit = self._clamp_history_limit(limit)
        self._settings.setValue(HISTORY_LIMIT_KEY, self._history_limit)

    def increase_font_size(self) -> None:
        self.set_font_scale(self._font_scale_percent + FONT_SCALE_STEP_PERCENT)

    def decrease_font_size(self) -> None:
        self.set_font_scale(self._font_scale_percent - FONT_SCALE_STEP_PERCENT)

    def _update_font_size_menu(self) -> None:
        self.font_size_action.setText(f"Font Size: {self._font_scale_percent}%")
        self.increase_font_size_action.setEnabled(
            self._font_scale_percent < MAX_FONT_SCALE_PERCENT
        )
        self.decrease_font_size_action.setEnabled(
            self._font_scale_percent > MIN_FONT_SCALE_PERCENT
        )


    # -- Undo history -------------------------------------------------------

    @contextmanager
    def _undoable(self, label: str, document_id: int | None = None):
        """Record everything changed inside the block as one undo step.

        The recording itself happens in the database (see "Undo history" in
        `db.py`); this only marks where a user action starts and ends.
        """
        if self.conn is None:
            yield
            return
        if self._history_depth == 0:
            self._close_typing_step()
            db.begin_history_step(self.conn, label, document_id)
        self._history_depth += 1
        try:
            yield
        finally:
            self._history_depth -= 1
            if self._history_depth == 0 and self.conn is not None:
                db.end_history_step(self.conn, self._history_limit)
                self._update_undo_actions()
                self._refresh_document_stats()

    def _close_typing_step(self) -> None:
        if not self._typing_step_open:
            return
        self._typing_step_open = False
        if self.conn is not None:
            db.end_history_step(self.conn, self._history_limit)
        self._update_undo_actions()
        self._refresh_document_stats()

    def undo(self) -> db.HistoryStep | None:
        """Reverse the most recent change; returns the step undone, if any."""
        return self._replay_history(db.undo)

    def redo(self) -> db.HistoryStep | None:
        """Reapply the most recently undone change; returns it, if any."""
        return self._replay_history(db.redo)

    def _replay_history(self, replay) -> db.HistoryStep | None:
        if self.conn is None or self._history_depth:
            return None
        self.active_viewer.exit_insert_mode()
        self._close_typing_step()
        step = replay(self.conn)
        if step is not None:
            self._show_after_history_change(step)
        self._update_undo_actions()
        return step

    def _show_after_history_change(self, step: db.HistoryStep) -> None:
        """Bring every pane back in line with the database after undo/redo.

        Anything can have changed — documents, their text, codes, segments —
        so everything is reloaded. A step made in another document brings
        that document up, so the user sees what was undone. When the step
        belongs to the open document (or to none), the document stays as it
        is on screen: its text is patched in place and neither the cursor
        nor the viewport moves, the way vim's `u` leaves the view alone.
        """
        document_ids = {doc.id for doc in db.list_documents(self.conn)}
        current_id = self._current_document_id
        if step.document_id in document_ids:
            target_id = step.document_id
        elif current_id in document_ids:
            target_id = current_id
        else:
            target_id = None
        if self._last_selected_code_id is not None and (
            db.get_code(self.conn, self._last_selected_code_id) is None
        ):
            self._last_selected_code_id = None

        if target_id is not None and target_id == current_id:
            # Repopulating the list would clear its selection and unload the
            # document, so it is done with its signals held back.
            self.document_list.blockSignals(True)
            try:
                self._refresh_documents()
                self._select_document(target_id)
            finally:
                self.document_list.blockSignals(False)
            self._refresh_user_filter()
            self._patch_open_document_text(db.get_document(self.conn, target_id).content)
        else:
            # Repopulating the list clears its selection, which unloads the
            # document; selecting one again loads its text.
            self._refresh_documents()
            self._refresh_user_filter()
            if target_id is not None:
                self._select_document(target_id)
        self._refresh_codes()
        self._refresh_highlights()
        self._render_segments_panel()

    def _patch_open_document_text(self, content: str) -> None:
        """Make the open document's text `content` without moving the view.

        Only the span that differs is replaced, and the cursor (or selection)
        and both scrollbars are put back exactly where they were.
        """
        viewer = self.active_viewer
        old = viewer.toPlainText()
        if old == content:
            return
        cursor = viewer.textCursor()
        anchor, position = cursor.anchor(), cursor.position()
        vertical = viewer.verticalScrollBar().value()
        horizontal = viewer.horizontalScrollBar().value()

        prefix = 0
        limit = min(len(old), len(content))
        while prefix < limit and old[prefix] == content[prefix]:
            prefix += 1
        suffix = 0
        while (
            suffix < limit - prefix
            and old[len(old) - 1 - suffix] == content[len(content) - 1 - suffix]
        ):
            suffix += 1
        start = text_offsets.to_qt_position(old, prefix)
        removed_end = text_offsets.to_qt_position(old, len(old) - suffix)
        viewer.replace_text(start, removed_end - start, content[prefix : len(content) - suffix])

        length = text_offsets.to_qt_position(content, len(content))
        cursor = viewer.textCursor()
        cursor.setPosition(min(anchor, length))
        cursor.setPosition(min(position, length), QTextCursor.KeepAnchor)
        viewer.setTextCursor(cursor)
        # Setting the cursor scrolls to it; put the view back. The bar may
        # have been past its natural end (after `zt`), so allow for that.
        viewer._overscroll.allow(vertical)
        viewer.verticalScrollBar().setValue(vertical)
        viewer.horizontalScrollBar().setValue(horizontal)

    def edit_history(self) -> list[EditHistoryRow]:
        """Every recorded edit, newest first, each summed up in a sentence.

        Edits that have been undone (and could be redone) come first, since
        they were the most recent, flagged as undone.
        """
        if self.conn is None:
            return []
        self._close_typing_step()
        steps = db.list_history_steps(self.conn)
        entries_by_step = {step.id: db.list_history_entries(self.conn, step.id) for step in steps}
        # Today's names, falling back on what the history recorded for
        # anything deleted since.
        code_names, document_names = history_summary.recorded_names(
            [entries_by_step[step.id] for step in sorted(steps, key=lambda s: s.created_at)]
        )
        code_names.update({code.id: code.name for code in db.list_codes(self.conn)})
        document_names.update({doc.id: doc.name for doc in db.list_documents(self.conn)})
        rows = []
        for step in steps:
            entries = entries_by_step[step.id]
            rows.append(
                EditHistoryRow(
                    when=_format_history_time(step.created_at),
                    label=step.label,
                    summary=history_summary.describe_step(
                        step, entries, code_names, document_names
                    ),
                    undone=step.stack == db.HISTORY_REDO,
                )
            )
        return rows

    def _update_undo_actions(self) -> None:
        undo_step = db.peek_undo(self.conn) if self.conn is not None else None
        redo_step = db.peek_redo(self.conn) if self.conn is not None else None
        self.undo_action.setEnabled(undo_step is not None)
        self.undo_action.setText(
            f"{UNDO_LABEL} {undo_step.label}" if undo_step is not None else UNDO_LABEL
        )
        self.redo_action.setEnabled(redo_step is not None)
        self.redo_action.setText(
            f"{REDO_LABEL} {redo_step.label}" if redo_step is not None else REDO_LABEL
        )

    def create_project(self, path: Path) -> None:
        if path.exists():
            path.unlink()
        self._set_connection(db.connect(path), path)

    def open_project(self, path: Path) -> None:
        self._set_connection(db.connect(path), path)

    def open_tutorial_project(self) -> None:
        """Open the built-in tutorial and select its document.

        The project is in-memory (see `tutorial.open_tutorial_project`), so
        the codes the user creates while working through it are thrown away
        when the app closes and the tutorial starts over on the next launch.
        Its pre-loaded codes (see `tutorial.TUTORIAL_CODES`) arrive uncolored,
        so they get their colors here.
        """
        self._set_connection(tutorial.open_tutorial_project(), None)
        self._reapply_root_colors()
        self._refresh_codes()
        documents = db.list_documents(self.conn)
        if documents:
            self._select_document(documents[0].id)

    def close_project(self) -> None:
        if self.conn is None:
            return
        self._close_typing_step()
        self.conn.close()
        self.conn = None
        self.project_path = None
        self.username = None
        self._update_username_label()
        self._current_document_id = None
        self._last_selected_code_id = None
        self.active_viewer.exit_insert_mode()
        self.active_viewer.clear()
        self.active_viewer.set_code_highlights([])
        self._load_pdf_pane(None)
        self._refresh_documents()
        self._refresh_codes()
        self._update_actions_enabled()
        self.setWindowTitle(APP_TITLE)
        self.statusBar().showMessage("No project open")

    @_undoable_action("Import Document")
    def import_document(self, path: Path, *, overwrite: bool = False) -> bool:
        if self.conn is None:
            return False
        existing = db.get_document_by_name(self.conn, path.name)
        if existing is not None and not overwrite:
            return False
        is_pdf = path.suffix.lower() == ".pdf"
        try:
            content = text_extract.read_document_text(path)
            # A PDF's pages have to be rendered to mark regions on them, so
            # the file itself is stored in the project rather than referenced
            # by a path that may not be there next time.
            source_data = path.read_bytes() if is_pdf else None
        except text_extract.DocumentReadError as exc:
            QMessageBox.warning(self, "Import Failed", str(exc))
            return False
        except OSError as exc:
            QMessageBox.warning(self, "Import Failed", f"Could not read {path.name}: {exc}")
            return False
        if existing is not None:
            db.delete_document(self.conn, existing.id)
        doc = db.create_document(
            self.conn,
            path.name,
            content,
            kind=db.DOCUMENT_KIND_PDF if is_pdf else db.DOCUMENT_KIND_TEXT,
            source_data=source_data,
        )
        self._refresh_documents()
        self._select_document(doc.id)
        return True

    @_undoable_action("Merge Project")
    def merge_project(
        self,
        other: sqlite3.Connection,
        plan: project_merge.MergePlan,
        use_other: set[int],
        other_label: str = "merged",
    ) -> project_merge.MergeResult:
        """Merge `other` into the open project (see `project_merge`).

        `use_other` holds the other project's ids of the conflicting codes
        whose version should win. Codes the merge adds or moves keep whatever
        color they had, so every root's color is reapplied to its subtree
        afterward to restore the parent-inherits-lighter invariant.
        """
        if self.conn is None:
            raise RuntimeError("No project open")
        result = project_merge.apply_merge(self.conn, other, plan, use_other, other_label)
        self._migrate_retired_color_classes()
        self._reapply_root_colors()
        # Repopulating the document list clears its selection, which forgets
        # the open document; reselect it so the user stays where they were.
        document_id = self._current_document_id
        self._refresh_documents()
        self._refresh_user_filter()
        self._refresh_codes()
        if document_id is not None:
            self._select_document(document_id)
        self._refresh_highlights()
        self._render_segments_panel()
        return result

    @_undoable_action("Add Code")
    def add_code(self, name: str, parent_id: int | None = None) -> Code:
        if self.conn is None:
            raise RuntimeError("No project open")
        parent = db.get_code(self.conn, parent_id) if parent_id is not None else None
        color_class, color = self._color_for_parent(parent)
        code = db.create_code(
            self.conn, name, parent_id=parent_id, color=color, color_class=color_class
        )
        self._refresh_codes()
        return code

    @_undoable_action("Rename Code")
    def rename_code(self, code_id: int, name: str) -> Code:
        if self.conn is None:
            raise RuntimeError("No project open")
        code = db.rename_code(self.conn, code_id, name)
        self._refresh_codes()
        return code

    @_undoable_action("Edit Code Description")
    def edit_code_description(self, code_id: int, description: str) -> Code:
        if self.conn is None:
            raise RuntimeError("No project open")
        code = db.set_code_description(self.conn, code_id, description or None)
        self._refresh_codes()
        return code

    @_undoable_action("Move Code")
    def reparent_code(self, code_id: int, parent_id: int | None) -> Code:
        if self.conn is None:
            raise RuntimeError("No project open")
        if parent_id == code_id:
            raise ValueError("A code cannot be its own parent.")
        if parent_id is not None and self._is_descendant_of(parent_id, code_id):
            raise ValueError("Cannot move a code under one of its own descendants.")
        db.set_code_parent(self.conn, code_id, parent_id)
        code = self._recolor_subtree(code_id, parent_id)
        self._refresh_codes()
        self._refresh_highlights()
        return code

    def _color_for_parent(self, parent: Code | None) -> tuple[str, str]:
        """Return (color_class, color) for a code with the given parent.

        Root codes (parent is None) get a freshly balanced base color class;
        child codes inherit the parent's color class, lightened one step.
        """
        if parent is not None:
            return parent.color_class, _lighten_color(parent.color)
        color_class = self._next_color_class()
        return color_class, color_class

    def _recolor_subtree(self, code_id: int, parent_id: int | None) -> Code:
        """Recolor `code_id` per its new parent, then cascade to its descendants
        so the whole moved subtree keeps the parent-inherits-lighter invariant."""
        parent = db.get_code(self.conn, parent_id) if parent_id is not None else None
        color_class, color = self._color_for_parent(parent)
        code = db.set_code_color(self.conn, code_id, color, color_class)
        self._recolor_descendants(code_id, color_class, color)
        return code

    @_undoable_action("Change Code Color")
    def set_code_base_color(self, code_id: int, color_class: str) -> Code:
        if self.conn is None:
            raise RuntimeError("No project open")
        if color_class not in ASSIGNABLE_COLOR_CLASSES:
            raise ValueError(f"Unknown base color class: {color_class}")
        target = db.get_code(self.conn, code_id)
        if target is None:
            raise RuntimeError("Code not found")
        if target.parent_id is not None:
            raise ValueError("Only root codes can be assigned a base color class.")
        code = db.set_code_color(self.conn, code_id, color_class, color_class)
        self._recolor_descendants(code_id, color_class, color_class)
        self._refresh_codes()
        self._refresh_highlights()
        return code

    def _recolor_descendants(self, code_id: int, color_class: str, color: str) -> None:
        children_by_parent: dict[int, list[Code]] = {}
        for other in db.list_codes(self.conn):
            if other.parent_id is not None:
                children_by_parent.setdefault(other.parent_id, []).append(other)

        def recolor_children(ancestor_id: int, ancestor_color: str) -> None:
            for child in children_by_parent.get(ancestor_id, []):
                child_color = _lighten_color(ancestor_color)
                db.set_code_color(self.conn, child.id, child_color, color_class)
                recolor_children(child.id, child_color)

        recolor_children(code_id, color)

    def _reapply_root_colors(self) -> None:
        """Give every root its color class (a fresh one if it has none) and
        re-derive its subtree's tints from it."""
        for code in db.list_codes(self.conn):
            if code.parent_id is not None:
                continue
            color_class = code.color_class or self._next_color_class()
            db.set_code_color(self.conn, code.id, color_class, color_class)
            self._recolor_descendants(code.id, color_class, color_class)

    def _migrate_retired_color_classes(self) -> None:
        """Move root codes off a retired base color class onto its replacement,
        re-deriving their descendants' tints from the new base color."""
        for code in db.list_codes(self.conn):
            replacement = RETIRED_COLOR_CLASSES.get(code.color_class)
            if code.parent_id is None and replacement is not None:
                db.set_code_color(self.conn, code.id, replacement, replacement)
                self._recolor_descendants(code.id, replacement, replacement)

    @_undoable_action("Delete Code")
    def delete_code(self, code_id: int) -> None:
        if self.conn is None:
            raise RuntimeError("No project open")
        db.delete_code(self.conn, code_id)
        if self._last_selected_code_id == code_id:
            self._last_selected_code_id = None
        self._refresh_codes()
        self._refresh_highlights()

    @_undoable_action("Merge Codes")
    def merge_codes(self, keep_id: int, merge_id: int) -> None:
        if self.conn is None:
            raise RuntimeError("No project open")
        if keep_id == merge_id:
            raise ValueError("Cannot merge a code into itself.")
        if self._is_descendant_of(keep_id, merge_id):
            raise ValueError(
                "Cannot keep a code that is nested under the code being merged away."
            )
        db.merge_codes(self.conn, keep_id, merge_id)
        if self._last_selected_code_id == merge_id:
            self._last_selected_code_id = None
        self._refresh_user_filter()
        self._refresh_codes()
        self._refresh_highlights()
        self._render_segments_panel()

    @_undoable_action("Delete Document")
    def delete_document(self, document_id: int) -> None:
        """Remove a document along with its coded segments and PDF regions.

        The codebook is left alone: every code survives, even one whose only
        segments were in this document. The rows go by the schema's
        `ON DELETE CASCADE` on `segments` and `regions`.
        """
        if self.conn is None:
            raise RuntimeError("No project open")
        db.delete_document(self.conn, document_id)
        # Repopulating the list clears its selection, which forgets the open
        # document; reselect it unless it was the one deleted.
        current_id = self._current_document_id
        self._refresh_documents()
        if current_id is not None and current_id != document_id:
            self._select_document(current_id)
        self._refresh_user_filter()
        self._refresh_codes()
        self._refresh_highlights()
        self._render_segments_panel()

    def _is_descendant_of(self, candidate_id: int, ancestor_id: int) -> bool:
        if self.conn is None:
            return False
        codes_by_id = {code.id: code for code in db.list_codes(self.conn)}
        current = codes_by_id.get(candidate_id)
        while current is not None and current.parent_id is not None:
            if current.parent_id == ancestor_id:
                return True
            current = codes_by_id.get(current.parent_id)
        return False

    @_undoable_action("Apply Code", in_document=True)
    def apply_segment(self, code_id: int, start: int, end: int) -> None:
        if self.conn is None or self._current_document_id is None:
            return
        db.create_segment(
            self.conn, self._current_document_id, code_id, start, end, created_by=self.username
        )
        self._refresh_user_filter()
        self._refresh_codes()
        self._refresh_highlights()
        self._render_segments_panel()

    def _on_viewer_content_edited(self, position: int, chars_removed: int, chars_added: int) -> None:
        """Persist an insert-mode text edit and reconcile coded segments against it.

        `position`/`chars_removed`/`chars_added` come straight from
        `QTextDocument.contentsChange`: `chars_removed` characters at
        `position` were replaced by `chars_added` new ones. Every segment
        boundary in the document is remapped through the same edit so
        existing codings keep pointing at the same underlying text.
        """
        if self.conn is None or self._current_document_id is None:
            return
        if not self._typing_step_open and self._history_depth == 0:
            db.begin_history_step(self.conn, "Edit Text", self._current_document_id)
            self._typing_step_open = True
            self._update_undo_actions()
        db.update_document_content(
            self.conn, self._current_document_id, self.active_viewer.toPlainText()
        )
        self._adjust_offsets_for_edit(position, chars_removed, chars_added)
        self._refresh_codes()
        self._refresh_highlights()
        self._render_segments_panel()

    def _adjust_offsets_for_edit(
        self,
        position: int,
        chars_removed: int,
        chars_added: int,
        *,
        inserted_text_is_uncoded: bool = False,
    ) -> None:
        """Remap every stored offset in the current document through one edit.

        Called both for a user's insert-mode edit and for the region markers
        this window splices in itself, so `documents.content` is the single
        thing segment and region offsets are ever measured against.

        Text typed into a segment, or at its first character, joins that
        segment. A region marker spliced in must not, or a new region would
        start out wearing the codes of whatever span it landed in — so
        `create_region` passes `inserted_text_is_uncoded=True` (a pure
        insertion), which pushes a segment starting there along and splits
        one the insertion falls inside into two pieces around it.
        """
        removed_end = position + chars_removed
        delta = chars_added - chars_removed

        def remap(offset: int) -> int:
            if offset <= position:
                return offset
            if offset >= removed_end:
                return offset + delta
            return position  # offset fell inside the replaced span

        for segment in db.list_segments_for_document(self.conn, self._current_document_id):
            if inserted_text_is_uncoded and segment.end_offset > position:
                if segment.start_offset < position:
                    _first, segment = db.split_segment(self.conn, segment.id, position, position)
                db.update_segment_offsets(
                    self.conn, segment.id, segment.start_offset + delta, segment.end_offset + delta
                )
                continue
            new_start = remap(segment.start_offset)
            new_end = remap(segment.end_offset)
            if new_end <= new_start:
                db.delete_segment(self.conn, segment.id)
            elif (new_start, new_end) != (segment.start_offset, segment.end_offset):
                db.update_segment_offsets(self.conn, segment.id, new_start, new_end)

        self._adjust_region_offsets_for_edit(position, chars_removed, chars_added)

    def _adjust_region_offsets_for_edit(
        self, position: int, chars_removed: int, chars_added: int
    ) -> None:
        """Remap region markers through the same edit as the segments above.

        A region's marker is a single character rather than a span, so it
        follows insertions at its own offset (it is pushed along, where a
        segment starting there would grow to include the typed text), and a
        region whose marker was edited away is deleted outright.
        """
        removed_end = position + chars_removed
        delta = chars_added - chars_removed
        content = self.active_viewer.toPlainText()

        for region in db.list_regions_for_document(self.conn, self._current_document_id):
            if region.text_offset < position:
                continue
            if region.text_offset < removed_end:
                db.delete_region(self.conn, region.id)  # the marker itself is gone
                continue
            new_offset = region.text_offset + delta
            marker = text_offsets.qt_slice(content, new_offset, new_offset + 1)
            if marker != pdf_extract.REGION_MARKER:
                db.delete_region(self.conn, region.id)
            elif new_offset != region.text_offset:
                db.update_region_offset(self.conn, region.id, new_offset)

    # -- PDF pages and their coded regions --------------------------------

    def _load_pdf_pane(self, doc: db.Document | None) -> None:
        """Put the PDF pane up for a PDF document, the text pane for anything else.

        The two are alternatives rather than neighbours: `active_viewer` is
        whichever one is up, and every cursor, selection and coding path in
        this window goes through it without caring which it got.
        """
        self._pdf_source = None
        if doc is not None and doc.is_pdf and doc.source_data:
            try:
                self._pdf_source = pdf_extract.PdfPageSource(bytes(doc.source_data), doc.name)
            except text_extract.DocumentReadError as exc:
                QMessageBox.warning(self, "Could Not Open PDF", str(exc))
        showing_pdf = self._pdf_source is not None
        self.pdf_viewer.set_source(self._pdf_source)
        self.viewer_stack.setCurrentWidget(self.pdf_pane if showing_pdf else self.viewer)
        # Leave no stale text in the pane that just went away: the segment
        # offsets in play always belong to whichever one is up.
        (self.viewer if showing_pdf else self.pdf_viewer).clear()
        # A PDF has no insert mode: its text is a reading of the pages, so
        # editing it would only make the two disagree.
        self.insert_mode_button.setEnabled(not showing_pdf)

    def _refresh_region_marks(self) -> None:
        """Redraw the document's regions in the codes now applied to them."""
        if self._pdf_source is None or self.conn is None or self._current_document_id is None:
            self.pdf_viewer.set_region_marks([])
            return

        regions = db.list_regions_for_document(self.conn, self._current_document_id)
        if not regions:
            self.pdf_viewer.set_region_marks([])
            return

        codes_by_id = {code.id: code for code in db.list_codes(self.conn)}
        selected_usernames = self._selected_usernames()
        colors_by_region: dict[int, list[QColor]] = {region.id: [] for region in regions}
        for segment in db.list_segments_for_document(self.conn, self._current_document_id):
            if (segment.created_by or "") not in selected_usernames:
                continue
            covered = [
                region
                for region in regions
                if segment.start_offset <= region.text_offset < segment.end_offset
            ]
            if not covered:
                continue
            code = codes_by_id.get(segment.code_id)
            color = QColor(code.color if code and code.color else "#ffff00")
            color.setAlpha(HIGHLIGHT_ALPHA)
            for region in covered:
                colors_by_region[region.id].append(color)

        selected_offsets = self._viewer_selected_offsets()
        self.pdf_viewer.set_region_marks(
            [
                RegionMark(
                    region_id=region.id,
                    page=region.page,
                    points=tuple(region.outline()),
                    colors=tuple(colors_by_region[region.id]),
                    selected=region.text_offset in selected_offsets,
                    text_offset=region.text_offset,
                )
                for region in regions
            ]
        )

    def _viewer_selected_offsets(self) -> range:
        cursor = self.active_viewer.textCursor()
        if cursor.hasSelection():
            return range(cursor.selectionStart(), cursor.selectionEnd())
        return range(cursor.position(), cursor.position() + 1)

    @_undoable_action("Create Region", in_document=True)
    def create_region(self, page: int, points) -> db.Region | None:
        """Mark out an area of `page`, outlined by `points`, and select it.

        `points` are in page fractions, and are the four corners of a
        rectangle or the path of a freehand loop — the tool the user drew
        with is not something anything downstream has to know about.

        The region's marker character is spliced into the document's text at
        the end of that page's text, which is what makes it codeable (and
        navigable) by everything that already works on a span of text.
        """
        if self.conn is None or self._current_document_id is None:
            return None
        points = [(float(x), float(y)) for x, y in points]
        top = min(y for _x, y in points)
        left = min(x for x, _y in points)
        content = self.active_viewer.toPlainText()
        existing = db.list_regions_for_page(self.conn, self._current_document_id, page)
        insert_index = sum(1 for region in existing if (region.y, region.x) < (top, left))
        position = text_offsets.to_qt_position(
            content,
            pdf_extract.region_marker_position(content, page, len(existing), insert_index),
        )

        self.active_viewer.replace_text(position, 0, pdf_extract.REGION_MARKER_LINE)
        db.update_document_content(
            self.conn, self._current_document_id, self.active_viewer.toPlainText()
        )
        self._adjust_offsets_for_edit(
            position, 0, len(pdf_extract.REGION_MARKER_LINE), inserted_text_is_uncoded=True
        )
        region = db.create_region(
            self.conn,
            self._current_document_id,
            page,
            position,
            points,
            created_by=self.username,
        )
        self.select_region(region.id)
        self._refresh_codes()
        self._refresh_highlights()
        return region

    @_undoable_action("Delete Region", in_document=True)
    def delete_region(self, region_id: int) -> None:
        """Remove a region, its codings, and its marker character."""
        if self.conn is None or self._current_document_id is None:
            return
        region = db.get_region(self.conn, region_id)
        if region is None:
            return
        content = self.active_viewer.toPlainText()
        offset = region.text_offset
        if text_offsets.qt_slice(content, offset, offset + 1) != pdf_extract.REGION_MARKER:
            # Nothing to splice out; drop the row and leave the text alone.
            db.delete_region(self.conn, region_id)
            self._refresh_highlights()
            return
        # The marker is followed by its own newline (REGION_MARKER_LINE); an
        # insert-mode edit could have taken that newline away, so check.
        length = 2 if text_offsets.qt_slice(content, offset + 1, offset + 2) == "\n" else 1

        db.delete_region(self.conn, region_id)
        self.active_viewer.replace_text(offset, length, "")
        db.update_document_content(
            self.conn, self._current_document_id, self.active_viewer.toPlainText()
        )
        self._adjust_offsets_for_edit(offset, length, 0)
        self._refresh_codes()
        self._refresh_highlights()
        self._render_segments_panel()

    def select_region(self, region_id: int) -> None:
        """Select a region's marker, leaving it ready to be coded."""
        if self.conn is None:
            return
        region = db.get_region(self.conn, region_id)
        if region is None:
            return
        self.active_viewer.select_range(region.text_offset, region.text_offset + 1)
        self.active_viewer.setFocus()

    def _on_region_drawn(self, page: int, points) -> None:
        self.create_region(page, points)

    def _on_region_clicked(self, region_id: int | None) -> None:
        if region_id is None:
            # Empty page space: let go of the selection (a region's, most
            # likely), the way a click on a word already does.
            self.active_viewer.exit_visual_mode()
            return
        self.select_region(region_id)

    def _on_region_context_menu(self, region_id: int | None, global_pos) -> None:
        """Right-click inside the PDF pane.

        Over a region, the menu acts on that region; anywhere else it acts on
        whatever the cursor or selection is touching, which is what the text
        pane's own right-click menu does.
        """
        if self.conn is None:
            return
        region = db.get_region(self.conn, region_id) if region_id is not None else None
        if region is not None:
            touched = [
                segment
                for segment in db.list_segments_for_document(self.conn, self._current_document_id)
                if segment.start_offset <= region.text_offset < segment.end_offset
            ]
        else:
            touched = self._segments_overlapping_viewer_selection()
        if not touched and region is None:
            return

        menu = QMenu(self)
        codes_by_id = {code.id: code for code in db.list_codes(self.conn)}
        delete_segment_actions = {}
        for segment in touched:
            code = codes_by_id.get(segment.code_id)
            label = f'Remove Code ("{code.name}")' if code else "Remove Code"
            delete_segment_actions[menu.addAction(label)] = segment.id
        delete_region_action = None
        if region is not None:
            if delete_segment_actions:
                menu.addSeparator()
            delete_region_action = menu.addAction("Delete Region")

        chosen = self._exec_context_menu(menu, global_pos)
        if delete_region_action is not None and chosen is delete_region_action:
            self.delete_region(region_id)
        elif chosen in delete_segment_actions:
            self._delete_segment(delete_segment_actions[chosen])

    def _apply_code_to_viewer_selection(self, code_id: int) -> bool:
        cursor = self.active_viewer.textCursor()
        if not cursor.hasSelection():
            return False
        self.apply_segment(code_id, cursor.selectionStart(), cursor.selectionEnd())
        # Show every code now applied to this span (not just the one just
        # applied), so simultaneously-coding an already-coded segment is
        # visibly additive rather than looking like a replacement.
        self._segments_panel_mode = "cursor"
        self._render_segments_panel()
        return True

    @_undoable_action("Remove Code", in_document=True)
    def _delete_segments_at_cursor(self) -> None:
        if self.conn is None or self._current_document_id is None:
            return
        position = self.active_viewer.textCursor().position()
        segments = db.list_segments_for_document(self.conn, self._current_document_id)
        intersecting = [s for s in segments if s.start_offset <= position < s.end_offset]
        if not intersecting:
            return
        for segment in intersecting:
            db.delete_segment(self.conn, segment.id)
        self._refresh_user_filter()
        self._refresh_codes()
        self._refresh_highlights()
        self._segments_panel_mode = "cursor"
        self._render_segments_panel()

    @_undoable_action("Remove Code", in_document=True)
    def _delete_segments_in_viewer_selection(self) -> None:
        if self.conn is None or self._current_document_id is None:
            return
        cursor = self.active_viewer.textCursor()
        if not cursor.hasSelection():
            return
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        segments = db.list_segments_for_document(self.conn, self._current_document_id)
        intersecting = [s for s in segments if s.start_offset < end and start < s.end_offset]
        if not intersecting:
            return
        for segment in intersecting:
            db.delete_segment(self.conn, segment.id)
        self._refresh_user_filter()
        self._refresh_codes()
        self._refresh_highlights()
        self._segments_panel_mode = "cursor"
        self._render_segments_panel()

    @_undoable_action("Remove Code", in_document=True)
    def _remove_code_from_viewer_selection(self, code_id: int) -> None:
        """Delete only `code_id`'s segment(s) touching the viewer's current
        cursor/selection, leaving any other simultaneously-applied codes on
        the same span intact. Used by the Coded Segments pane's right-click
        "Remove code from selection in Text Pane" action."""
        if self.conn is None or self._current_document_id is None:
            return
        matching = [
            segment
            for segment in self._segments_overlapping_viewer_selection()
            if segment.code_id == code_id
        ]
        if not matching:
            return
        for segment in matching:
            db.delete_segment(self.conn, segment.id)
        self._refresh_user_filter()
        self._refresh_codes()
        self._refresh_highlights()
        self._segments_panel_mode = "cursor"
        self._render_segments_panel()

    def _jump_to_adjacent_segment(self, direction: int) -> None:
        segment = self._adjacent_segment(direction)
        if segment is None:
            return
        cursor = self.active_viewer.textCursor()
        cursor.setPosition(segment.end_offset)
        cursor.setPosition(segment.start_offset, QTextCursor.KeepAnchor)
        self.active_viewer.setTextCursor(cursor)
        self.active_viewer.ensureCursorVisible()

    def _adjacent_segment(self, direction: int):
        """Segment before/after the cursor, wrapping around the document.

        Only considers segments from the currently selected users, matching
        the highlights/segment list/code counts elsewhere in the Coding pane.
        """
        if self.conn is None or self._current_document_id is None:
            return None
        selected_usernames = self._selected_usernames()
        segments = sorted(
            (
                segment
                for segment in db.list_segments_for_document(self.conn, self._current_document_id)
                if (segment.created_by or "") in selected_usernames
            ),
            key=lambda s: (s.start_offset, s.end_offset),
        )
        if not segments:
            return None

        cursor = self.active_viewer.textCursor()
        position = cursor.selectionStart() if cursor.hasSelection() else cursor.position()
        if direction > 0:
            later = [s for s in segments if s.start_offset > position]
            return later[0] if later else segments[0]
        earlier = [s for s in segments if s.start_offset < position]
        return earlier[-1] if earlier else segments[-1]

    def _set_connection(self, conn: sqlite3.Connection, path: Path | None) -> None:
        """Adopt `conn` as the open project.

        `path` is None for the built-in tutorial project, which lives only in
        memory: it has no file to name the window after, and nothing to
        reopen later, so it stays out of the recent-projects list.
        """
        if self.conn is not None:
            self._close_typing_step()
            self.conn.close()
        self.conn = conn
        self.project_path = path
        self._migrate_retired_color_classes()
        self.username = None
        self._update_username_label()
        self._current_document_id = None
        self._user_filter_overrides = {}
        name = path.name if path is not None else TUTORIAL_PROJECT_NAME
        self.setWindowTitle(f"{APP_TITLE} — {name}")
        self.statusBar().showMessage(
            str(path) if path is not None else TUTORIAL_STATUS_MESSAGE
        )
        self._refresh_documents()
        self._refresh_user_filter()
        self._refresh_codes()
        self._update_actions_enabled()
        if path is not None:
            self._add_recent_project(path)

    def _recent_projects(self) -> list[Path]:
        raw = self._settings.value(RECENT_PROJECTS_KEY, [])
        if isinstance(raw, str):
            raw = [raw]
        paths = [Path(entry) for entry in raw]
        existing = [path for path in paths if path.exists()]
        if existing != paths:
            self._settings.setValue(RECENT_PROJECTS_KEY, [str(path) for path in existing])
        return existing

    def _add_recent_project(self, path: Path) -> None:
        path = path.resolve()
        remaining = [p for p in self._recent_projects() if p != path]
        updated = [path, *remaining][:MAX_RECENT_PROJECTS]
        self._settings.setValue(RECENT_PROJECTS_KEY, [str(p) for p in updated])
        self._refresh_recent_projects_menu()

    def _refresh_recent_projects_menu(self) -> None:
        self.recent_projects_menu.clear()
        recent = self._recent_projects()
        if not recent:
            empty_action = QAction("No Recent Projects", self)
            empty_action.setEnabled(False)
            self.recent_projects_menu.addAction(empty_action)
            return
        for path in recent:
            action = QAction(str(path), self)
            action.triggered.connect(lambda _checked=False, p=path: self._on_open_recent_project(p))
            self.recent_projects_menu.addAction(action)

    def _document_rows(self) -> list[DocumentRow]:
        counts = db.count_segments_by_document(self.conn)
        return [
            DocumentRow(doc.id, doc.name, doc.updated_at, counts.get(doc.id, 0))
            for doc in db.list_documents(self.conn)
        ]

    def _refresh_documents(self) -> None:
        if self.conn is None:
            self.document_list.clear()
            return
        self.document_list.set_documents(self._document_rows())

    def _refresh_document_stats(self) -> None:
        """Bring each row's last edit and segment count up to date in place.

        Unlike `_refresh_documents` this keeps the selection, so the open
        document stays loaded; it runs after every change to the project.
        """
        if self.conn is not None:
            self.document_list.update_documents(self._document_rows())

    def _code_sort_key(self, current_doc_counts: dict[int, int], total_counts: dict[int, int]):
        if self._code_sort_mode == CODE_SORT_CURRENT_DOCUMENT:
            return lambda code: (-current_doc_counts.get(code.id, 0), code.name.lower())
        if self._code_sort_mode == CODE_SORT_ALL_DOCUMENTS:
            return lambda code: (-total_counts.get(code.id, 0), code.name.lower())
        return lambda code: code.name.lower()

    def _selected_usernames(self) -> set[str]:
        return set(self.user_filter_combo.currentData())

    def _on_user_filter_changed(self) -> None:
        combo = self.user_filter_combo
        self._user_filter_overrides = {
            combo.model().item(i).data(): combo.model().item(i).checkState() == Qt.Checked
            for i in range(combo.model().rowCount())
        }
        self._refresh_codes()
        self._refresh_highlights()
        self._render_segments_panel()

    def _refresh_user_filter(self) -> None:
        """Repopulate the user filter from the project's coded segments.

        Defaults to only the active user (`self.username`) selected; any
        username the user has explicitly checked/unchecked this session
        (`_user_filter_overrides`) keeps that state instead.
        """
        combo = self.user_filter_combo

        if self.conn is None:
            usernames: list[str] = []
        else:
            raw_usernames = db.list_distinct_usernames(self.conn)
            real_names = sorted({name for name in raw_usernames if name})
            has_no_username = any(not name for name in raw_usernames)
            usernames = real_names + ([""] if has_no_username else [])

        active_username = self.username or ""
        combo.blockSignals(True)
        combo.clear()
        for value in usernames:
            label = value if value else NO_USERNAME_TEXT
            checked = self._user_filter_overrides.get(value, value == active_username)
            combo.addItem(label, value, checked=checked)
        combo.blockSignals(False)
        combo.updateText()

    def _filtered_segments_by_code(self, document_id: int | None = None) -> dict[int, int]:
        """Map code_id -> number of segments coded by a currently-selected user."""
        segments = (
            db.list_segments_for_document(self.conn, document_id)
            if document_id is not None
            else db.list_all_segments(self.conn)
        )
        selected = self._selected_usernames()
        counts: dict[int, int] = {}
        for segment in segments:
            if (segment.created_by or "") not in selected:
                continue
            counts[segment.code_id] = counts.get(segment.code_id, 0) + 1
        return counts

    def _refresh_codes(self) -> None:
        previous_current = self.code_tree.currentItem()
        previous_code_id = (
            previous_current.data(0, Qt.UserRole) if previous_current is not None else None
        )

        self.code_tree.clear()
        self.segment_list.clear()
        self._code_items_by_id = {}
        self._new_code_item = None
        if self.conn is None:
            return

        codes = db.list_codes(self.conn)
        children_by_parent: dict[int | None, list[Code]] = {}
        for code in codes:
            children_by_parent.setdefault(code.parent_id, []).append(code)

        current_doc_counts = (
            self._filtered_segments_by_code(self._current_document_id)
            if self._current_document_id is not None
            else {}
        )
        total_counts = self._filtered_segments_by_code()

        sort_key = self._code_sort_key(current_doc_counts, total_counts)
        for children in children_by_parent.values():
            children.sort(key=sort_key)

        def add_children(parent_id: int | None, parent_item: QTreeWidgetItem | None) -> None:
            for code in children_by_parent.get(parent_id, []):
                count_label = f"{current_doc_counts.get(code.id, 0)}/{total_counts.get(code.id, 0)}"
                item = QTreeWidgetItem([code.name, count_label])
                item.setData(0, Qt.UserRole, code.id)
                item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                description = code.description.strip() if code.description else ""
                tooltip = f"{code.name}\n{description or '(No code description)'}"
                item.setToolTip(0, tooltip)
                item.setToolTip(1, tooltip)
                if code.color:
                    item.setBackground(0, QColor(code.color))
                self._code_items_by_id[code.id] = item
                if parent_item is not None:
                    parent_item.addChild(item)
                else:
                    self.code_tree.addTopLevelItem(item)
                add_children(code.id, item)

        add_children(None, None)

        self.code_tree.expandAll()
        if previous_code_id is not None:
            restored = self._code_items_by_id.get(previous_code_id)
            if restored is not None:
                self.code_tree.setCurrentItem(restored)
        self._apply_code_filter(self.code_filter_input.text())
        self._update_new_code_placeholder()
        self._sync_matched_code_selection()

    def _refresh_highlights(self) -> None:
        self._refresh_region_marks()
        if self.conn is None or self._current_document_id is None:
            self.active_viewer.set_code_highlights([])
            return
        codes_by_id = {code.id: code for code in db.list_codes(self.conn)}
        selected_usernames = self._selected_usernames()
        segments = [
            segment
            for segment in db.list_segments_for_document(self.conn, self._current_document_id)
            if (segment.created_by or "") in selected_usernames
        ]

        # Selected users each get a fixed horizontal band (alphabetical, first
        # user on top) so their segments stack instead of overlapping when
        # more than one user is selected.
        ordered_usernames = sorted(selected_usernames)
        band_index_by_username = {name: index for index, name in enumerate(ordered_usernames)}
        band_count = max(len(ordered_usernames), 1)

        conflicting_segment_ids = self._overlapping_different_code_segment_ids(segments)

        def segment_color(segment: db.Segment) -> QColor:
            code = codes_by_id.get(segment.code_id)
            color = QColor(code.color if code and code.color else "#ffff00")
            color.setAlpha(HIGHLIGHT_ALPHA)
            return color

        # Segments sharing a band and the exact same span are multiple codes
        # applied simultaneously to the same text, so they're grouped into a
        # single striped highlight (see CodeHighlight.stripe_colors) instead
        # of each painting a solid rect over the last.
        groups: dict[tuple[int, int, int], list[db.Segment]] = {}
        for segment in segments:
            band_index = band_index_by_username[segment.created_by or ""]
            key = (band_index, segment.start_offset, segment.end_offset)
            groups.setdefault(key, []).append(segment)

        highlights = []
        for (band_index, start, end), group in groups.items():
            colors = tuple(segment_color(segment) for segment in group)
            highlights.append(
                CodeHighlight(
                    start=start,
                    end=end,
                    color=colors[0],
                    band_index=band_index,
                    band_count=band_count,
                    outlined=any(segment.id in conflicting_segment_ids for segment in group),
                    stripe_colors=colors if len(colors) > 1 else None,
                )
            )

        self.active_viewer.set_code_highlights(highlights)

    @staticmethod
    def _overlapping_different_code_segment_ids(segments: list[db.Segment]) -> set[int]:
        """IDs of segments that overlap another segment coded with a different
        code by a different user — i.e. users disagreeing on how to code a
        span. The same user applying more than one code to the same span is
        simultaneous coding, not a conflict, so it's excluded."""
        conflicting: set[int] = set()
        for i, a in enumerate(segments):
            for b in segments[i + 1 :]:
                if a.code_id == b.code_id:
                    continue
                if (a.created_by or "") == (b.created_by or ""):
                    continue
                if a.start_offset < b.end_offset and b.start_offset < a.end_offset:
                    conflicting.add(a.id)
                    conflicting.add(b.id)
        return conflicting

    def _on_viewer_cursor_moved(self) -> None:
        self._update_line_position_label()
        self._refresh_region_marks()
        if len(self._selected_usernames()) > 1:
            self._segments_panel_mode = "cursor"
            self._render_segments_panel()
            return
        if QApplication.focusWidget() is self.active_viewer:
            selected_usernames = self._selected_usernames()
            segments = [
                segment
                for segment in self._segments_overlapping_viewer_selection()
                if (segment.created_by or "") in selected_usernames
            ]
            if segments:
                self._segments_panel_mode = "cursor"
                self._render_segments_panel()
                return
        item = self.code_tree.currentItem()
        self._show_segments_for_code(item.data(0, Qt.UserRole) if item is not None else None)

    def _show_segments_for_code(self, code_id: int | None) -> None:
        self._segments_panel_mode = "code"
        self._segments_panel_code_id = code_id
        self._render_segments_panel()

    def _segments_overlapping_viewer_selection(self) -> list[db.Segment]:
        """Segments in the current document touching the viewer's cursor/selection."""
        if self.conn is None or self._current_document_id is None:
            return []
        all_segments = db.list_segments_for_document(self.conn, self._current_document_id)
        cursor = self.active_viewer.textCursor()
        if cursor.hasSelection():
            start, end = cursor.selectionStart(), cursor.selectionEnd()
            return [s for s in all_segments if s.start_offset < end and start < s.end_offset]
        position = cursor.position()
        return [s for s in all_segments if s.start_offset <= position < s.end_offset]

    def _show_segment_code(self, code: Code | None) -> None:
        """Name `code` in its color above the segment list, or show nothing."""
        label = self.segment_code_label
        if code is None:
            label.clear()
            label.setStyleSheet("")
        else:
            label.setText(code.name)
            label.setStyleSheet(
                f"background-color: {code.color}; color: {CODE_NAME_TEXT_COLOR.name()}; "
                "border-radius: 3px;"
                if code.color
                else ""
            )
        self._fit_segment_code_scroll()
        self.segment_code_scroll.horizontalScrollBar().setValue(
            self.segment_list.horizontalScrollBar().value()
        )

    def _fit_segment_code_scroll(self) -> None:
        # A scroll area doesn't follow its widget's size on its own, so it
        # has to be told whenever the label's text or font changes.
        self.segment_code_scroll.setFixedHeight(self.segment_code_label.sizeHint().height())

    def _render_segments_panel(self) -> None:
        self.segment_list.clear()
        if self.conn is None:
            self._show_segment_code(None)
            return

        selected_usernames = self._selected_usernames()
        documents_by_id = {doc.id: doc for doc in db.list_documents(self.conn)}
        regions_by_document = {
            doc_id: {
                region.text_offset: region
                for region in db.list_regions_for_document(self.conn, doc_id)
            }
            for doc_id in documents_by_id
        }

        # The cursor/selection-driven grouped view (comparing everyone's codes
        # at that span) shows when the last panel-affecting action was a
        # viewer cursor/selection move (see _on_viewer_cursor_moved) rather
        # than a codebook click. With multiple selected users every cursor
        # move switches to it; with a single user only one that lands on a
        # coded span does. A codebook click lists that code's segments from
        # every selected user either way.
        if self._segments_panel_mode == "cursor":
            self._show_segment_code(None)
            segments = [
                segment
                for segment in self._segments_overlapping_viewer_selection()
                if (segment.created_by or "") in selected_usernames
            ]
            self._render_segments_grouped_by_code(
                segments, documents_by_id, regions_by_document
            )
            return

        code_id = self._segments_panel_code_id
        code = (
            next((c for c in db.list_codes(self.conn) if c.id == code_id), None)
            if code_id is not None
            else None
        )
        if code is None:
            self._show_segment_code(None)
            return

        self._show_segment_code(code)

        segments = [
            segment
            for segment in db.list_segments_for_code(self.conn, code_id)
            if (segment.created_by or "") in selected_usernames
        ]
        segments.sort(key=lambda s: s.document_id != self._current_document_id)
        for segment in segments:
            self._add_segment_list_item(
                segment, documents_by_id, regions_by_document, code_id
            )

    def _render_segments_grouped_by_code(
        self,
        segments: list[db.Segment],
        documents_by_id: dict[int, db.Document],
        regions_by_document: dict[int, dict[int, db.Region]],
    ) -> None:
        """Show every code applied to `segments`, one colored header per code
        followed by its segments — so codes applied simultaneously to the
        same span (or by different users) are all visible at once, instead
        of only a single code at a time."""
        if not segments:
            return

        codes_by_id = {code.id: code for code in db.list_codes(self.conn)}
        segments_by_code: dict[int, list[db.Segment]] = {}
        for segment in segments:
            segments_by_code.setdefault(segment.code_id, []).append(segment)

        def code_name(code_id: int) -> str:
            code = codes_by_id.get(code_id)
            return code.name if code else "?"

        for code_id in sorted(segments_by_code, key=lambda cid: code_name(cid).lower()):
            code = codes_by_id.get(code_id)
            header_item = QListWidgetItem(code_name(code_id))
            header_item.setFlags(Qt.NoItemFlags)
            header_item.setData(Qt.UserRole, ("code_header", code_id))
            if code and code.color:
                header_item.setBackground(QColor(code.color))
                header_item.setForeground(CODE_NAME_TEXT_COLOR)
            self.segment_list.addItem(header_item)

            group_segments = sorted(
                segments_by_code[code_id], key=lambda s: s.document_id != self._current_document_id
            )
            for segment in group_segments:
                self._add_segment_list_item(
                    segment, documents_by_id, regions_by_document, code_id
                )

    def _add_segment_list_item(
        self,
        segment: db.Segment,
        documents_by_id: dict[int, db.Document],
        regions_by_document: dict[int, dict[int, db.Region]],
        code_id: int,
    ) -> None:
        doc = documents_by_id.get(segment.document_id)
        doc_name = doc.name if doc else "?"
        username = segment.created_by or NO_USERNAME_TEXT
        full_text = (
            reporting.segment_text(
                doc, segment, regions_by_document.get(segment.document_id, {})
            )
            if doc
            else ""
        )
        snippet = full_text
        if len(snippet) > SNIPPET_MAX_LENGTH:
            snippet = snippet[:SNIPPET_MAX_LENGTH] + "…"

        list_item = QListWidgetItem(f"“{snippet}” [{doc_name}, {username}]")
        list_item.setData(
            Qt.UserRole,
            ("segment", segment.document_id, segment.start_offset, segment.end_offset, code_id),
        )
        list_item.setToolTip(_segment_tooltip(full_text, doc_name, username))
        if segment.document_id != self._current_document_id:
            list_item.setForeground(OTHER_DOCUMENT_TEXT_COLOR)
        self.segment_list.addItem(list_item)

    def _apply_code_filter(self, text: str) -> None:
        query = text.strip().lower()
        for row in range(self.code_tree.topLevelItemCount()):
            item = self.code_tree.topLevelItem(row)
            if item is self._new_code_item:
                continue
            _apply_filter_to_item(item, query)

    def _matching_code_items(self, text: str) -> list[QTreeWidgetItem]:
        """Codes matching `text`; an empty/blank query matches every code."""
        query = text.strip().lower()

        matches: list[QTreeWidgetItem] = []

        def walk(item: QTreeWidgetItem) -> None:
            if item is self._new_code_item:
                return
            if not query or query in item.text(0).lower():
                matches.append(item)
            for row in range(item.childCount()):
                walk(item.child(row))

        for row in range(self.code_tree.topLevelItemCount()):
            walk(self.code_tree.topLevelItem(row))
        return matches

    def _code_name_exists(self, text: str) -> bool:
        lowered = text.lower()
        return any(item.text(0).lower() == lowered for item in self._code_items_by_id.values())

    def _update_new_code_placeholder(self) -> None:
        """Show/hide the "(add new code)" affordance in the code tree.

        It only belongs at the top of the list while focus is somewhere in
        the Codebook pane (the filter field, the tree, ...), the filter holds
        non-empty text, and that text isn't an exact match for an existing
        code — otherwise Enter should act on a real code.
        """
        had_placeholder_selected = (
            self._new_code_item is not None
            and self.code_tree.currentItem() is self._new_code_item
        )
        if self._new_code_item is not None:
            index = self.code_tree.indexOfTopLevelItem(self._new_code_item)
            if index != -1:
                self.code_tree.takeTopLevelItem(index)
            self._new_code_item = None

        focus_widget = QApplication.focusWidget()
        if self.conn is None or focus_widget is None or not (
            focus_widget is self.codebook_pane or self.codebook_pane.isAncestorOf(focus_widget)
        ):
            return
        text = self.code_filter_input.text().strip()
        if not text or self._code_name_exists(text):
            return

        item = QTreeWidgetItem([NEW_CODE_LABEL, ""])
        item.setData(0, Qt.UserRole, NEW_CODE_MARKER)
        item.setFlags((item.flags() & ~Qt.ItemIsDragEnabled) & ~Qt.ItemIsDropEnabled)
        font = item.font(0)
        font.setItalic(True)
        item.setFont(0, font)
        item.setForeground(0, OTHER_DOCUMENT_TEXT_COLOR)
        self.code_tree.insertTopLevelItem(0, item)
        self._new_code_item = item
        if had_placeholder_selected:
            self.code_tree.setCurrentItem(item)

    def _current_or_first_match_id(self, matches: list[QTreeWidgetItem]) -> int:
        current = self.code_tree.currentItem()
        if current in matches:
            return current.data(0, Qt.UserRole)
        return matches[0].data(0, Qt.UserRole)

    def _sync_matched_code_selection(self) -> None:
        text = self.code_filter_input.text().strip()
        if not text:
            return
        current = self.code_tree.currentItem()
        if current is not None and current is self._new_code_item:
            return
        matches = self._matching_code_items(text)
        if not matches:
            self.code_tree.setCurrentItem(None)
            return
        if current in matches:
            return
        self.code_tree.setCurrentItem(matches[0])

    def _cycle_matched_code(self, direction: int) -> None:
        matches = self._matching_code_items(self.code_filter_input.text())
        if self._new_code_item is not None:
            matches = [self._new_code_item, *matches]
        if not matches:
            return
        current = self.code_tree.currentItem()
        index = (matches.index(current) + direction) % len(matches) if current in matches else 0
        self.code_tree.setCurrentItem(matches[index])

    def _ensure_code_selected(self) -> None:
        """Guarantee some code is selected, without disturbing an existing selection.

        Prefers restoring whichever code was last selected, so repeated
        coding with the same code doesn't require re-picking it each time.
        """
        if self.code_tree.currentItem() is not None:
            return
        matches = self._matching_code_items(self.code_filter_input.text())
        if not matches:
            return
        last_item = self._code_items_by_id.get(self._last_selected_code_id)
        if last_item in matches:
            self.code_tree.setCurrentItem(last_item)
            return
        self.code_tree.setCurrentItem(matches[0])

    def _on_viewer_selection_changed(self) -> None:
        if self.active_viewer.textCursor().hasSelection():
            self._ensure_code_selected()
        else:
            self.code_tree.setCurrentItem(None)
        self._on_viewer_cursor_moved()

    def _select_code(self, code_id: int) -> None:
        item = self._code_items_by_id.get(code_id)
        if item is not None:
            self.code_tree.setCurrentItem(item)

    def _select_document(self, document_id: int) -> None:
        for row in range(self.document_list.count()):
            item = self.document_list.item(row)
            if item.data(0, Qt.UserRole) == document_id:
                self.document_list.setCurrentItem(item)
                return

    def _next_color_class(self) -> str:
        counts = db.count_codes_by_color_class(self.conn) if self.conn else {}
        class_counts = {cls: counts.get(cls, 0) for cls in BASE_COLOR_CLASSES}
        max_count = max(class_counts.values())
        candidates = [cls for cls, count in class_counts.items() if count < max_count]
        return random.choice(candidates or BASE_COLOR_CLASSES)

    def _update_actions_enabled(self) -> None:
        has_project = self.conn is not None
        in_tutorial = has_project and self.project_path is None
        self.import_action.setEnabled(has_project and not in_tutorial)
        self.import_action.setText(IMPORT_LABEL_TUTORIAL if in_tutorial else IMPORT_LABEL)
        self.merge_project_action.setEnabled(has_project and not in_tutorial)
        self.export_csv_action.setEnabled(has_project)
        self.export_json_action.setEnabled(has_project)
        self.export_codebook_action.setEnabled(has_project)
        self.export_code_frequency_menu.setEnabled(has_project)
        self.close_project_action.setEnabled(has_project)
        self.show_edit_history_action.setEnabled(has_project)
        self._update_undo_actions()
        self.code_frequency_action.setEnabled(has_project)
        self.code_user_frequency_action.setEnabled(has_project)
        self.project_section_action.setText(
            PROJECT_SECTION_LABEL_OPEN if has_project else PROJECT_SECTION_LABEL_CLOSED
        )
