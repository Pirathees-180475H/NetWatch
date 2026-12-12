"""Small building blocks used on several screens."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from netwatch.ui import theme


def label(text="", kind=None, color=None) -> QLabel:
    w = QLabel(text)
    # Names come from other programs and servers: never treat them as HTML.
    w.setTextFormat(Qt.TextFormat.PlainText)
    if kind:
        w.setProperty("kind", kind)
    if color:
        w.setStyleSheet(f"color: {color}")
    return w


def button(text, kind="secondary", on_click=None) -> QPushButton:
    w = QPushButton(text)
    w.setProperty("kind", kind)
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    if on_click:
        w.clicked.connect(lambda: on_click())
    return w


def card(margins=(16, 16, 16, 16), spacing=6, kind="card") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setProperty("kind", kind)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return frame, layout


class ElidedLabel(QLabel):
    """A label that ends in "…" when it does not fit, instead of widening the window."""

    def __init__(self, kind=None):
        super().__init__()
        self._full = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        if kind:
            self.setProperty("kind", kind)

    def set_full_text(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._shorten()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._shorten()

    def _shorten(self):
        self.setText(self.fontMetrics().elidedText(
            self._full, Qt.TextElideMode.ElideRight, max(0, self.width())))


class ProgressBar(QWidget):
    """A thin rounded bar. With warn=True it turns orange from 90% on."""

    def __init__(self, warn=True):
        super().__init__()
        self._warn = warn
        self.setFixedHeight(6)
        self._part = 0.0
        self._color = theme.DOWN

    def set_value(self, part: float) -> None:
        self._part = min(1.0, max(0.0, part))
        self._color = theme.UP if self._warn and part >= 0.9 else theme.DOWN
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#262C36"))
        p.drawRoundedRect(QRectF(self.rect()), 3, 3)
        if self._part > 0:
            p.setBrush(QColor(self._color))
            p.drawRoundedRect(QRectF(0, 0, max(6.0, self.width() * self._part), 6), 3, 3)


class SummaryCard(QFrame):
    """Caption, one large number with its unit, and a line below."""

    def __init__(self, caption: str, color=theme.TEXT, unit_color=None):
        super().__init__()
        from PySide6.QtWidgets import QHBoxLayout
        self.setProperty("kind", "card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(16, 16, 16, 16)
        self.box.setSpacing(6)

        self.top = QHBoxLayout()
        self.top.addWidget(label(caption, "small"))
        self.top.addStretch()
        self.box.addLayout(self.top)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.number = label("0", color=color)
        self.number.setFont(theme.mono(26))
        self.unit = label("", color=unit_color or color)
        self.unit.setFont(theme.mono(14))
        row.addWidget(self.number, 0, Qt.AlignmentFlag.AlignBaseline)
        row.addWidget(self.unit, 0, Qt.AlignmentFlag.AlignBaseline)
        row.addStretch()
        self.box.addLayout(row)

    def set_value(self, number: str, unit: str) -> None:
        self.number.setText(number)
        self.unit.setText(unit)
