"""A table in the NetWatch style. Each screen only describes its columns."""
from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHeaderView, QSizePolicy,
                               QStyledItemDelegate, QTableView)

from netwatch.ui import theme

ROW_HEIGHT = 37
HEADER_HEIGHT = 35
PADDING = 12
BAR_ROLE = Qt.ItemDataRole.UserRole + 1
SELECTED = "#1D2430"


@dataclass
class Column:
    title: str
    width: int                              # share of the total width
    text: Callable[[Any], str] = lambda row: ""
    right: bool = False                     # align right, for numbers
    color: str | None = None
    font: QFont | None = None
    bar: Callable[[Any], float] | None = None   # draw a bar (0..1) instead of text
    paint: Callable | None = None           # draw the cell yourself: f(painter, box, row)


class _Model(QAbstractTableModel):
    def __init__(self, columns: list[Column]):
        super().__init__()
        self.columns = columns
        self.rows: list = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def set_rows(self, rows: list) -> None:
        if len(rows) == len(self.rows):
            self.rows = rows
            if rows:
                self.dataChanged.emit(self.index(0, 0),
                                      self.index(len(rows) - 1, len(self.columns) - 1))
        else:
            self.beginResetModel()
            self.rows = rows
            self.endResetModel()

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        column, row = self.columns[index.column()], self.rows[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return column.text(row)
        if role == BAR_ROLE and column.bar:
            return column.bar(row)
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section].title
        if role == Qt.ItemDataRole.TextAlignmentRole:
            side = Qt.AlignmentFlag.AlignRight if self.columns[section].right else Qt.AlignmentFlag.AlignLeft
            return side | Qt.AlignmentFlag.AlignVCenter
        return None


class _Painter(QStyledItemDelegate):
    """Draws the cells: text or bar, and a thin line between rows."""

    def paint(self, painter: QPainter, option, index):
        column = index.model().columns[index.column()]
        box = option.rect.adjusted(PADDING, 0, -PADDING, 0)
        painter.save()
        table = self.parent()
        if index.row() == table.selected_row():
            painter.fillRect(option.rect, QColor(SELECTED))
            if table.hasFocus() and index.column() == 0:    # shows where the keyboard is
                painter.fillRect(QRect(option.rect.left(), option.rect.top(), 2,
                                       option.rect.height()), QColor(theme.DOWN))
        if index.row() < index.model().rowCount() - 1:
            painter.fillRect(QRect(option.rect.left(), option.rect.bottom(),
                                   option.rect.width(), 1), QColor(theme.ROW_LINE))
        part = index.data(BAR_ROLE)
        if column.paint:
            column.paint(painter, box, index.model().rows[index.row()])
        elif part is not None:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.DOWN))
            width = max(6.0, box.width() * min(1.0, part))
            painter.drawRoundedRect(QRectF(box.left(), box.center().y() - 2, width, 6), 3, 3)
        else:
            font = column.font or option.font
            painter.setFont(font)
            painter.setPen(QColor(column.color or theme.TEXT))
            text = painter.fontMetrics().elidedText(
                index.data() or "", Qt.TextElideMode.ElideRight, box.width())
            side = Qt.AlignmentFlag.AlignRight if column.right else Qt.AlignmentFlag.AlignLeft
            painter.drawText(box, side | Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()


class DataTable(QTableView):
    """Grows with its rows; the page around it does the scrolling.

    Give it a "key" function (row -> unique value) to make rows selectable. The
    selection stays on the same item when the order of the rows changes.
    """
    row_chosen = Signal(object)

    def __init__(self, columns: list[Column], name: str, row_height=ROW_HEIGHT, key=None):
        super().__init__()
        self._row_height = row_height
        self._key = key
        self._selected = None
        self._model = _Model(columns)
        self.setModel(self._model)
        self.setItemDelegate(_Painter(self))
        self.setAccessibleName(name)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setShowGrid(False)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if key else Qt.FocusPolicy.NoFocus)
        if key:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.verticalHeader().hide()
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.verticalHeader().setDefaultSectionSize(row_height)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setFixedHeight(HEADER_HEIGHT)
        header.setHighlightSections(False)
        header.setMinimumSectionSize(20)
        self.set_rows([])

    def set_rows(self, rows: list) -> None:
        self._model.set_rows(rows)
        self.setFixedHeight(HEADER_HEIGHT + self._row_height * len(rows))

    def set_title(self, column: int, title: str) -> None:
        self._model.columns[column].title = title
        self._model.headerDataChanged.emit(Qt.Orientation.Horizontal, column, column)

    def selected_row(self) -> int:
        """Index of the selected row, or -1."""
        if self._key is None or self._selected is None:
            return -1
        for i, row in enumerate(self._model.rows):
            if self._key(row) == self._selected:
                return i
        return -1

    def select(self, key) -> None:
        self._selected = key
        self.viewport().update()

    def _choose(self, index: int) -> None:
        if self._key and 0 <= index < len(self._model.rows):
            row = self._model.rows[index]
            self.select(self._key(row))
            self.row_chosen.emit(row)

    def mousePressEvent(self, event):
        if self._key and event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            self._choose(self.rowAt(int(event.position().y())))

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        if self._key and step:
            self._choose(self.selected_row() + step)
        else:
            event.ignore()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.viewport().update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.viewport().update()

    def wheelEvent(self, event):
        event.ignore()      # let the page scroll

    def resizeEvent(self, event):
        super().resizeEvent(event)
        columns = self._model.columns
        total, left = sum(c.width for c in columns), self.viewport().width()
        for i, c in enumerate(columns):
            last = i == len(columns) - 1
            width = left if last else round(self.viewport().width() * c.width / total)
            self.setColumnWidth(i, width)
            left -= width
