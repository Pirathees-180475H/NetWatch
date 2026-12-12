"""Segmented buttons, the date picker, and the two-column page layout."""
from datetime import date

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QDateEdit, QDialog, QDialogButtonBox,
                               QFormLayout, QFrame, QHBoxLayout, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from netwatch.ui.widgets.common import ElidedLabel, label


class Segmented(QFrame):
    """A row of buttons of which exactly one is active."""
    chosen = Signal(str)

    def __init__(self, options: list[tuple[str, str]], name: str, current: str):
        super().__init__()
        self.setProperty("kind", "segmented")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(name)
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(0)
        self.buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for key, text in options:
            b = QPushButton(text)
            b.setProperty("kind", "segment")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, k=key: self.chosen.emit(k))
            group.addButton(b)
            row.addWidget(b)
            self.buttons[key] = b
        self.select(current)

    def select(self, key: str) -> None:
        """Mark a button as active without announcing it."""
        self.buttons[key].setChecked(True)


def dialog_buttons(dialog: QDialog, ok: str, kind="primary") -> QDialogButtonBox:
    """The confirm and Cancel buttons at the bottom of a dialog."""
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
    for which, style in ((QDialogButtonBox.StandardButton.Ok, kind),
                         (QDialogButtonBox.StandardButton.Cancel, "secondary")):
        buttons.button(which).setProperty("kind", style)
        buttons.button(which).setIcon(QIcon())
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText(ok)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


class DateRangeDialog(QDialog):
    """Asks for a first and last day."""

    def __init__(self, parent, first: date, last: date):
        super().__init__(parent)
        self.setWindowTitle("Custom period")
        form = QFormLayout(self)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(12)
        today = QDate.currentDate()
        self._first, self._last = QDateEdit(), QDateEdit()
        for edit, value in ((self._first, first), (self._last, last)):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("d MMM yyyy")
            edit.setMaximumDate(today)
            edit.setDate(QDate(value.year, value.month, value.day))
        # Keeps "from" before "to" while you are choosing.
        self._first.dateChanged.connect(self._last.setMinimumDate)
        self._last.setMinimumDate(self._first.date())
        form.addRow("From", self._first)
        form.addRow("To", self._last)
        form.addRow(dialog_buttons(self, "OK"))

    def dates(self) -> tuple[date, date]:
        return self._first.date().toPython(), self._last.date().toPython()


class TwoColumns(QWidget):
    """Main part on the left, details on the right; stacked when it gets narrow."""
    STACK_BELOW = 760

    def __init__(self, left: QWidget, right: QWidget, widths=(627, 371)):
        super().__init__()
        self._box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(16)
        self._box.addWidget(left, widths[0], Qt.AlignmentFlag.AlignTop)
        self._box.addWidget(right, widths[1], Qt.AlignmentFlag.AlignTop)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = event.size().width() < self.STACK_BELOW
        direction = QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        if self._box.direction() != direction:
            self._box.setDirection(direction)


class Page(QScrollArea):
    """A scrolling screen with a title, a line below it and room for controls."""

    def __init__(self, title: str):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setProperty("kind", "page")
        self.setWidget(page)
        self.box = QVBoxLayout(page)
        self.box.setContentsMargins(28, 24, 28, 24)
        self.box.setSpacing(20)
        self.header = QHBoxLayout()
        self.header.setSpacing(8)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addWidget(label(title, "title"))
        self.subtitle = ElidedLabel("muted")
        titles.addWidget(self.subtitle)
        self.header.addLayout(titles, 1)
        self.box.addLayout(self.header)
