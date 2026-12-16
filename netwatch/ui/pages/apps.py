"""Screen 2: usage per program, with details of the selected one."""
import time
import zlib
from datetime import datetime, timedelta

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout, QLineEdit,
                               QVBoxLayout, QWidget)

from netwatch import firewall
from netwatch.db import models, usage
from netwatch.ui import formatting, theme
from netwatch.ui.data import DataSource, Snapshot
from netwatch.ui.elevate import AdminJob
from netwatch.ui.pages.settings import confirm
from netwatch.ui.widgets.bar_chart import DayBars
from netwatch.ui.widgets.common import ElidedLabel, button, card, label
from netwatch.ui.widgets.controls import (DateRangeDialog, Page, Segmented, TwoColumns,
                                          dialog_buttons)
from netwatch.ui.widgets.data_table import Column, DataTable

REFRESH_SECONDS = 5
MAX_ROWS = 200
PERIOD_TEXT = {"today": "today", "week": "in the last 7 days", "cycle": "this cycle"}
SORTS = {"Total usage": lambda r: r["down"] + r["up"], "Download": lambda r: r["down"],
         "Upload": lambda r: r["up"], "Last active": lambda r: r["last_active"]}

# (background, letter) pairs from the design; every app always gets the same one.
BADGE_COLORS = [("#2A3D5C", "#BFD9FF"), ("#26313F", "#C9D4E3"), ("#23344A", "#BCD3F0"),
                ("#3A2E20", "#F5CF9F"), ("#2E2A45", "#D3CCF5"), ("#23382F", "#B8EBD0"),
                ("#3A2424", "#F2C0C0")]


def font(pixels: int, weight=QFont.Weight.Normal) -> QFont:
    f = QFont()
    f.setFamilies(["Inter", "Segoe UI"])
    f.setPixelSize(pixels)
    f.setWeight(weight)
    return f


def paint_badge(p: QPainter, box: QRectF, name: str, letter_size: int) -> None:
    """The rounded square with the app's first letter."""
    background, letter = BADGE_COLORS[zlib.crc32(name.lower().encode()) % len(BADGE_COLORS)]
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(background))
    p.drawRoundedRect(box, box.width() / 4, box.width() / 4)
    p.setPen(QColor(letter))
    p.setFont(font(letter_size, QFont.Weight.Bold))
    p.drawText(box, Qt.AlignmentFlag.AlignCenter, name[:1].upper())
    p.restore()


class Badge(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(40, 40)
        self.name = ""

    def paintEvent(self, _):
        paint_badge(QPainter(self), QRectF(self.rect()), self.name, 16)


class LimitDialog(QDialog):
    """Asks for "more than 2 GB per day"."""

    def __init__(self, parent, name: str, limit):
        super().__init__(parent)
        self.setWindowTitle("App limit")
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 20, 20, 20)
        box.setSpacing(14)
        title = label(f"Alert me when {name} uses more than")
        title.setWordWrap(True)
        box.addWidget(title)
        row = QHBoxLayout()
        self._amount = QDoubleSpinBox()
        self._amount.setRange(0, 100_000)
        self._amount.setDecimals(1)
        self._amount.setAccessibleName("Amount")
        self._unit, self._period = QComboBox(), QComboBox()
        for text, key in (("GB", 1e9), ("MB", 1e6)):
            self._unit.addItem(text, key)
        for text, key in (("per day", "day"), ("per billing cycle", "cycle")):
            self._period.addItem(text, key)
        for field in (self._amount, self._unit, self._period):
            row.addWidget(field)
        box.addLayout(row)
        size = limit["limit_bytes"] if limit else 1e9
        if size < 1e9:
            self._unit.setCurrentIndex(1)
        self._amount.setValue(size / self._unit.currentData())
        if limit:
            self._period.setCurrentIndex(self._period.findData(limit["period"]))
        note = label("This only warns you; it does not stop the app. Enter 0 for no limit.", "small")
        note.setWordWrap(True)
        box.addWidget(note)
        box.addWidget(dialog_buttons(self, "Save"))

    def values(self) -> tuple[int, str]:
        return (round(self._amount.value() * self._unit.currentData()),
                self._period.currentData())


class AppsPage(Page):
    def __init__(self, data: DataSource):
        super().__init__("Apps")
        self._data = data
        self._settings: dict = {}
        self._period = "cycle"
        self._custom = None             # (first day, last day)
        self._rows: list = []
        self._selected = None           # app id
        self._monitoring_since = 0
        self._next_refresh = 0.0
        self._job = None                # a running block or unblock
        self._problem = ""              # shown below the buttons
        self._blocked_at: dict[str, float] = {}

        self._periods = Segmented([("today", "Today"), ("week", "7 days"),
                                   ("cycle", "Billing cycle"), ("custom", "Custom…")],
                                  "Period", "cycle")
        self._periods.chosen.connect(self._choose_period)
        self.header.addWidget(self._periods)
        self.box.addWidget(TwoColumns(self._build_table(), self._build_details()))
        self.box.addStretch()
        self._show_details()

    # --- building the screen ------------------------------------------------

    def _build_table(self):
        frame, box = card((6, 14, 6, 6), 8)
        top = QHBoxLayout()
        top.setContentsMargins(12, 0, 12, 0)
        top.setSpacing(8)
        top.addWidget(label("Search", "small"))
        self._search = QLineEdit()
        self._search.setPlaceholderText("App name or path")
        self._search.setAccessibleName("Search apps by name or path")
        self._search.setClearButtonEnabled(True)
        self._search.setMaximumWidth(220)
        self._search.textChanged.connect(self._show_rows)
        top.addWidget(self._search, 1)
        top.addStretch()
        top.addWidget(label("Sort by", "small"))
        self._sort = QComboBox()
        self._sort.setAccessibleName("Sort by")
        self._sort.addItems(SORTS)
        self._sort.currentTextChanged.connect(self._show_rows)
        top.addWidget(self._sort)
        box.addLayout(top)

        def size(key):
            return lambda r: formatting.size(r[key])
        self._table = DataTable([
            Column("App", 34, lambda r: r["path"] or r["exe_name"], paint=self._paint_app),
            Column("Download", 14, size("down"), right=True, color=theme.DOWN),
            Column("Upload", 14, size("up"), right=True, color=theme.UP),
            Column("Total", 14, lambda r: formatting.size(r["down"] + r["up"]), right=True,
                   font=font(13, QFont.Weight.DemiBold)),
            Column("Hosts", 10, lambda r: f"{r['hosts']:,}", right=True),
            Column("Last active", 16,
                   lambda r: formatting.last_active(r["last_active"], time.time())),
        ], "Apps", row_height=50, key=lambda r: r["id"])
        self._table.row_chosen.connect(self._choose_app)
        box.addWidget(self._table)
        self._note = label("", "small")
        self._note.setContentsMargins(12, 10, 12, 10)
        self._note.setWordWrap(True)
        box.addWidget(self._note)
        return frame

    def _paint_app(self, p: QPainter, box: QRect, row) -> None:
        """Badge, name, description and the NEW mark."""
        paint_badge(p, QRectF(box.left(), box.center().y() - 13, 28, 28), row["exe_name"], 12)
        x, width = box.left() + 38, box.width() - 38
        new = usage.is_new_app(row["first_seen"], self._monitoring_since, time.time())
        name_width = width - (40 if new else 0)
        p.setFont(font(13, QFont.Weight.Medium))
        p.setPen(QColor(theme.TEXT))
        name = p.fontMetrics().elidedText(row["exe_name"], Qt.TextElideMode.ElideRight, name_width)
        used = p.fontMetrics().horizontalAdvance(name)
        middle = Qt.AlignmentFlag.AlignVCenter
        description = row["description"] or ""
        top = box.top() + (8 if description else 16)
        p.drawText(QRect(x, top, name_width, 18), middle, name)
        if new:
            mark = QRectF(x + used + 6, top + 1, 34, 16)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#1A2C47"))
            p.drawRoundedRect(mark, 4, 4)
            p.setPen(QColor("#9CC7FF"))
            p.setFont(font(10))
            p.drawText(mark, Qt.AlignmentFlag.AlignCenter, "NEW")
        if description:
            p.setFont(font(11))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRect(x, box.top() + 26, width, 16), middle, p.fontMetrics().elidedText(
                description, Qt.TextElideMode.ElideRight, width))

    def _build_details(self):
        frame, box = card((18, 18, 18, 18), 16)
        self._empty = label("Select an app to see its details.", "small")
        box.addWidget(self._empty)
        self._details = QWidget()
        box.addWidget(self._details)
        inner = QVBoxLayout(self._details)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(16)

        head = QHBoxLayout()
        head.setSpacing(12)
        self._badge = Badge()
        head.addWidget(self._badge, 0, Qt.AlignmentFlag.AlignTop)
        names = QVBoxLayout()
        names.setSpacing(2)
        self._name = ElidedLabel()
        self._name.setStyleSheet("font-size: 16px; font-weight: 600")
        self._path = label("", "tiny")
        self._path.setWordWrap(True)
        names.addWidget(self._name)
        names.addWidget(self._path)
        head.addLayout(names, 1)
        inner.addLayout(head)

        totals = QHBoxLayout()
        totals.setSpacing(10)
        self._down, self._up = label("", color=theme.DOWN), label("", color=theme.UP)
        for caption, number in (("Download", self._down), ("Upload", self._up)):
            tile, tile_box = card((12, 10, 12, 10), 2, kind="inset")
            number.setFont(theme.mono(18))
            tile_box.addWidget(label(caption, "tiny"))
            tile_box.addWidget(number)
            totals.addWidget(tile, 1)
        inner.addLayout(totals)

        daily = QVBoxLayout()
        daily.setSpacing(8)
        daily.addWidget(label("Daily usage · last 14 days", "small"))
        self._bars = DayBars("Daily usage for the last 14 days")
        daily.addWidget(self._bars)
        inner.addLayout(daily)

        sites = QVBoxLayout()
        sites.setSpacing(10)
        sites.addWidget(label("Top destinations for this app", "small"))
        self._sites = []
        for _ in range(4):
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            name, amount = ElidedLabel(), label()
            amount.setFont(theme.mono(13))
            row.addWidget(name, 1)
            row.addWidget(amount)
            sites.addWidget(line)
            self._sites.append((line, name, amount))
        inner.addLayout(sites)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self._limit_button = button("Set app limit", on_click=self._set_limit)
        self._block_button = button("Block internet", "danger", self._block)
        actions.addWidget(self._limit_button)
        actions.addWidget(self._block_button)
        actions.addStretch()
        inner.addLayout(actions)
        self._status = label("", "small")
        self._status.setWordWrap(True)
        inner.addWidget(self._status)
        return frame

    # --- showing data -------------------------------------------------------

    def show_data(self, s: Snapshot) -> None:
        """Called every second; the totals are read every few seconds."""
        self._settings = s.settings
        started = time.monotonic()
        if started >= self._next_refresh:
            self.refresh()
            # With very much data, refresh less often so the window stays smooth.
            now = time.monotonic()
            self._next_refresh = max(self._next_refresh, now + 20 * (now - started))

    def refresh(self) -> None:
        if not self._settings:
            return
        self._next_refresh = time.monotonic() + REFRESH_SECONDS
        self._range = self._data.period(self._period, self._settings, self._custom)
        self._rows = self._data.ask(usage.apps, *self._range, default=[])
        self._monitoring_since = self._data.ask(usage.monitoring_since, default=0)
        count = len(self._rows)
        when = PERIOD_TEXT.get(self._period) or self._custom_text()
        self.subtitle.set_full_text(f"Usage per program · {count} app{'' if count == 1 else 's'} "
                                    f"used the internet {when}")
        self._show_rows()

    def _custom_text(self) -> str:
        first, last = self._custom
        if first == last:
            return f"on {formatting.day(first)}"
        return f"from {formatting.day(first)} to {formatting.day(last)}"

    def _show_rows(self) -> None:
        wanted = self._search.text().strip().lower()
        rows = [r for r in self._rows if any(wanted in (r[k] or "").lower()
                                             for k in ("exe_name", "path", "description"))]
        rows.sort(key=SORTS[self._sort.currentText()], reverse=True)
        # Start with the top app; a selection you made stays while it exists.
        if self._selected not in [r["id"] for r in self._rows]:
            self._selected = rows[0]["id"] if rows else None
        self._table.select(self._selected)
        self._table.set_rows(rows[:MAX_ROWS])
        note = ""
        if not self._rows:
            note = "No internet use recorded in this period."
        elif not rows:
            note = f"No app matches “{self._search.text().strip()}”."
        elif len(rows) > MAX_ROWS:
            note = f"Showing the first {MAX_ROWS} of {len(rows)} apps. Use Search to find others."
        self._note.setText(note)
        self._note.setVisible(bool(note))
        self._show_details()

    def _show_details(self) -> None:
        row = next((r for r in self._rows if r["id"] == self._selected), None)
        self._empty.setVisible(row is None)
        self._details.setVisible(row is not None)
        if row is None:
            return
        self._badge.name = row["exe_name"]
        self._badge.update()
        self._name.set_full_text(row["exe_name"])
        # An invisible space after each "\" lets long paths wrap there.
        self._path.setText((row["path"] or "Path not available").replace("\\", "\\\u200b"))
        self._down.setText(formatting.size(row["down"]))
        self._up.setText(formatting.size(row["up"]))
        days = self._data.ask(usage.app_days, row["id"], time.time(), default=[])
        if days:
            self._bars.set_days(days)
        sites = self._data.ask(usage.app_sites, row["id"], *self._range, default=[])
        for i, (line, name, amount) in enumerate(self._sites):
            line.setVisible(i < len(sites))
            if i < len(sites):
                name.set_full_text(sites[i][0])
                amount.setText(formatting.size(sites[i][1]))
        self._show_actions(row)

    def _show_actions(self, row) -> None:
        """The two buttons, and what is set for this app now."""
        limit = self._data.ask(usage.app_limit, row["id"])
        blocked = firewall.is_blocked(row["path"])
        reason = "" if blocked else firewall.why_not(row["path"])
        self._limit_button.setText("Change limit" if limit else "Set app limit")
        self._block_button.setText("Unblock internet" if blocked else "Block internet")
        self._block_button.setEnabled(not reason and self._job is None)
        self._block_button.setToolTip(reason)
        lines = [self._problem] if self._problem else []
        if limit:
            when = "day" if limit["period"] == "day" else "billing cycle"
            lines.append(f"You get an alert at {formatting.size(limit['limit_bytes'])} per {when}.")
        if blocked:
            lines.append(self._blocked_text(row))
        self._status.setText("\n".join(lines))
        self._status.setVisible(bool(lines))

    def _blocked_text(self, row) -> str:
        """Checks that a blocked app really is offline; a rule alone proves nothing."""
        now = time.time()
        settled = now - self._blocked_at.get(row["path"], 0) > 30
        if settled and self._data.ask(usage.recent_bytes, row["id"], now - 15, default=0):
            return ("Windows Firewall has a rule to block this app, but the app still uses the "
                    "internet. Another firewall on this PC, such as McAfee, may be in charge. "
                    "Block the app there.")
        return "Blocked by Windows Firewall."

    # --- your choices -------------------------------------------------------

    def _current(self):
        return next((r for r in self._rows if r["id"] == self._selected), None)

    def _set_limit(self) -> None:
        row = self._current()
        dialog = LimitDialog(self, row["exe_name"], self._data.ask(usage.app_limit, row["id"]))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            saved = self._data.change(models.set_app_limit, row["id"], *dialog.values())
            self._problem = "" if saved else "Could not save the limit. Please try again."
            self._show_details()

    def _block(self) -> None:
        row = self._current()
        path, name = row["path"], row["exe_name"]
        blocked = firewall.is_blocked(path)
        if not blocked and not confirm(
                self, "Block internet", f"Block the internet for {name}?",
                "A rule in Windows Firewall stops this app from connecting, also after a restart. "
                "Windows asks for permission first. You can unblock it here or in Limits & "
                "settings.\n\nIf an update moves the app to another folder, block it again.\n\n"
                + path, "Block internet"):
            return
        self._problem = ""
        self._job = AdminJob(self, self._data, "unblock" if blocked else "block", path)
        self._job.finished.connect(lambda ok, text: self._block_done(ok, text, path))
        self._block_button.setEnabled(False)
        self._job.start()

    def _block_done(self, worked: bool, message: str, path: str) -> None:
        self._job = None
        self._problem = "" if worked else message
        self._blocked_at[path] = time.time()
        self._show_details()

    def _choose_app(self, row) -> None:
        self._selected = row["id"]
        self._problem = ""
        self._show_details()

    def _choose_period(self, kind: str) -> None:
        if kind == "custom":
            today = datetime.now().date()
            first, last = self._custom or (today - timedelta(days=29), today)
            dialog = DateRangeDialog(self, first, last)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                self._periods.select(self._period)      # back to what it was
                return
            self._custom = dialog.dates()
        self._period = kind
        self.refresh()
