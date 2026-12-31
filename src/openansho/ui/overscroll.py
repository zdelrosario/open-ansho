"""Let a scrollbar go past its natural end on request, as vim's `zt` does.

A pane's scroll range normally stops once the end of the content reaches the
bottom of the viewport, so `zt` on one of the last few lines could not put
that line at the top. `Overscroll.allow(value)` raises the bar's maximum just
far enough for `value`; the extra room survives the pane recomputing its own
range (on a resize, an edit, a zoom) and is dropped as soon as the bar comes
back within the natural range, so the mouse wheel and the scrollbar still stop
at the end of the content in ordinary use.
"""

from __future__ import annotations

from PySide6.QtWidgets import QScrollBar


class Overscroll:
    def __init__(self, bar: QScrollBar) -> None:
        self._bar = bar
        self._natural_maximum = bar.maximum()
        self._extended_maximum: int | None = None
        self._extending = False
        bar.rangeChanged.connect(self._on_range_changed)
        bar.valueChanged.connect(self._on_value_changed)

    def allow(self, value: int) -> None:
        """Make sure the bar can be set to `value`, past its natural end if need be."""
        if value <= self._bar.maximum():
            return
        self._extended_maximum = value
        self._set_maximum(value)

    def _set_maximum(self, maximum: int) -> None:
        self._extending = True
        try:
            self._bar.setMaximum(maximum)
        finally:
            self._extending = False

    def _on_range_changed(self, _minimum: int, maximum: int) -> None:
        if self._extending:
            return
        # The pane recomputed its range: that is the new natural end. Qt
        # emits this before clamping the value, so re-extending here keeps an
        # overscrolled view where it is.
        self._natural_maximum = maximum
        if self._extended_maximum is not None and self._extended_maximum > maximum:
            self._set_maximum(self._extended_maximum)

    def _on_value_changed(self, value: int) -> None:
        if self._extended_maximum is not None and value <= self._natural_maximum:
            self._extended_maximum = None
            self._set_maximum(self._natural_maximum)
