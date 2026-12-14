"""Left sidebar: logo, navigation and the collector status box."""
from datetime import datetime

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QPushButton, QVBoxLayout

from netwatch.ui import theme
from netwatch.ui.data import Snapshot
from netwatch.ui.widgets.common import ElidedLabel, label

PAGES = [("dashboard", "Dashboard"), ("apps", "Apps"), ("destinations", "Destinations"),
         ("reports", "Reports"), ("settings", "Limits && settings")]   # "&&" shows as "&"


class Sidebar(QFrame):
    page_chosen = Signal(str)

    def __init__(self):
        super().__init__()
        self.setProperty("kind", "sidebar")
        self.setFixedWidth(211)
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 20, 14, 20)
        box.setSpacing(4)

        brand = QHBoxLayout()
        brand.setContentsMargins(10, 4, 10, 20)
        brand.setSpacing(10)
        logo = label()
        logo.setPixmap(theme.pixmap("logo", 26))
        brand.addWidget(logo)
        brand.addWidget(label("NetWatch", "brand"))
        brand.addStretch()
        box.addLayout(brand)

        self._buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)      # only one can be checked
        for key, title in PAGES:
            b = QPushButton("  " + title)
            b.setProperty("kind", "nav")
            b.setCheckable(True)
            b.setIcon(theme.nav_icon(key))
            b.setIconSize(QSize(18, 18))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _, k=key: self.page_chosen.emit(k))
            group.addButton(b)
            box.addWidget(b)
            self._buttons[key] = b
        box.addStretch()

        status = QFrame()
        status.setProperty("kind", "status")
        lines = QVBoxLayout(status)
        lines.setContentsMargins(12, 12, 12, 12)
        lines.setSpacing(6)
        first = QHBoxLayout()
        first.setSpacing(8)
        self._dot = QFrame()
        self._dot.setFixedSize(8, 8)
        self._state = label()
        first.addWidget(self._dot)
        first.addWidget(self._state)
        first.addStretch()
        self._detail = ElidedLabel("small")
        lines.addLayout(first)
        lines.addWidget(self._detail)
        box.addWidget(status)
        self.update_status(Snapshot())

    def select(self, key: str) -> None:
        self._buttons[key].setChecked(True)

    def update_status(self, s: Snapshot) -> None:
        if not s.collector_alive:
            color, state, detail = theme.GREY, "Collector stopped", "Nothing is being recorded"
        else:
            started = datetime.fromtimestamp(int(s.settings.get("status.started") or 0))
            exact = s.settings.get("status.capture_mode") == "etw"
            detail = f"{'Exact' if exact else 'Estimated'} · since {started:%H:%M}"
            if s.paused:
                color, state = theme.UP, "Capture paused"
            else:
                color, state = theme.GREEN, "Collector running"
        self._dot.setStyleSheet(f"background: {color}; border-radius: 4px")
        self._state.setText(state)
        self._detail.set_full_text(detail)
