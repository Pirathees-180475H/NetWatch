"""Screen 1: live speed, today's usage, top apps, alerts and connections."""
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from netwatch.ui import formatting, theme
from netwatch.ui.data import Snapshot, plan_cap_bytes
from netwatch.ui.widgets.common import (ElidedLabel, ProgressBar, SummaryCard, button, card,
                                        label)
from netwatch.ui.widgets.data_table import Column, DataTable
from netwatch.ui.widgets.speed_chart import SpeedChart

MAX_CONNECTIONS = 50        # rows shown; the filter searches through all of them
NETWORK_TYPES = {"wifi": "Wi-Fi adapter", "ethernet": "Ethernet adapter"}


def legend(text: str, color: str) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(6)
    line = QFrame()
    line.setFixedSize(10, 3)
    line.setStyleSheet(f"background: {color}")
    row.addWidget(line)
    row.addWidget(label(text, "small"))
    return row


class DashboardPage(QScrollArea):
    pause_clicked = Signal()
    start_collector_clicked = Signal()
    page_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._connections: list = []
        self._units = "MB/s"
        page = QWidget()
        page.setProperty("kind", "page")
        self.setWidget(page)
        box = QVBoxLayout(page)
        box.setContentsMargins(28, 24, 28, 24)
        box.setSpacing(20)
        box.addLayout(self._build_header())
        box.addWidget(self._build_banner())
        box.addLayout(self._build_summary())
        box.addWidget(self._build_chart())
        middle = QHBoxLayout()
        middle.setSpacing(16)
        middle.addWidget(self._build_top_apps(), 547)
        middle.addWidget(self._build_alerts(), 451)
        box.addLayout(middle)
        box.addWidget(self._build_connections())
        box.addStretch()

    # --- building the screen ------------------------------------------------

    def _build_header(self):
        row = QHBoxLayout()
        row.setSpacing(8)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addWidget(label("Dashboard", "title"))
        self._subtitle = ElidedLabel("muted")
        titles.addWidget(self._subtitle)
        row.addLayout(titles, 1)
        self._pause = button("Pause capture", on_click=self.pause_clicked.emit)
        row.addWidget(self._pause)
        row.addWidget(button("View report", "primary",
                             lambda: self.page_requested.emit("reports")))
        return row

    def _build_banner(self):
        """Explains problems, such as a collector that is not running."""
        self._banner = QFrame()
        self._banner.setProperty("kind", "banner")
        row = QHBoxLayout(self._banner)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)
        icon = label()
        icon.setPixmap(theme.pixmap("warning", 18, theme.UP))
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        self._banner_text = label()
        self._banner_text.setWordWrap(True)
        row.addWidget(self._banner_text, 1)
        self._start = button("Start collector", on_click=self.start_collector_clicked.emit)
        row.addWidget(self._start)
        self._banner.hide()
        return self._banner

    def _build_summary(self):
        row = QHBoxLayout()
        row.setSpacing(14)
        self._down = SummaryCard("Download now", theme.DOWN)
        self._down_peak = label("", "small")
        self._down.box.addWidget(self._down_peak)
        self._up = SummaryCard("Upload now", theme.UP)
        self._up_peak = label("", "small")
        self._up.box.addWidget(self._up_peak)

        self._today = SummaryCard("Used today")
        split = QHBoxLayout()
        split.setSpacing(4)
        self._today_down, self._today_up = label("", "small", theme.DOWN), label("", "small", theme.UP)
        split.addWidget(self._today_down)
        split.addWidget(label("·", "small"))
        split.addWidget(self._today_up)
        split.addStretch()
        self._today.box.addLayout(split)

        self._cycle = SummaryCard("This billing cycle", unit_color=theme.MUTED)
        self._days_left = label("", "small")
        self._cycle.top.addWidget(self._days_left)
        self._cycle_bar = ProgressBar()
        self._no_cap = label("No data cap set", "small")
        self._cycle.box.addWidget(self._cycle_bar)
        self._cycle.box.addWidget(self._no_cap)
        self._peak_data = label("", "small")
        self._cycle.box.addWidget(self._peak_data)
        for c in (self._down, self._up, self._today, self._cycle):
            c.box.addStretch()      # keeps all four captions on one line
            row.addWidget(c, 1)
        return row

    def _build_chart(self):
        frame, box = card((18, 16, 18, 16), 10)
        top = QHBoxLayout()
        top.setSpacing(16)
        top.addWidget(label("Live speed", "heading"))
        top.addStretch()
        top.addLayout(legend("Download", theme.DOWN))
        top.addLayout(legend("Upload", theme.UP))
        top.addWidget(label("Last 60 seconds", "small"))
        box.addLayout(top)
        self._chart = SpeedChart()
        box.addWidget(self._chart)
        return frame

    def _build_top_apps(self):
        frame, box = card((6, 16, 6, 6))
        top = QHBoxLayout()
        top.setContentsMargins(12, 0, 12, 0)
        top.addWidget(label("Top apps today", "heading"))
        top.addStretch()
        top.addWidget(button("All apps", "link", lambda: self.page_requested.emit("apps")))
        box.addLayout(top)
        self._apps = DataTable([
            Column("App", 40, lambda r: r["exe_name"]),
            Column("Down", 20, lambda r: formatting.size(r["down"]), right=True),
            Column("Up", 20, lambda r: formatting.size(r["up"]), right=True),
            Column("Share", 20, bar=lambda r: (r["down"] + r["up"]) / max(1, self._top_total)),
        ], "Top apps today")
        self._top_total = 1
        self._no_apps = label("No internet use recorded yet today.", "small")
        self._no_apps.setContentsMargins(12, 10, 12, 10)
        box.addWidget(self._apps)
        box.addWidget(self._no_apps)
        box.addStretch()
        return frame

    def _build_alerts(self):
        frame, box = card((18, 16, 18, 16), 12)
        box.addWidget(label("Alerts", "heading"))
        self._alert_box = QVBoxLayout()
        self._alert_box.setSpacing(12)
        box.addLayout(self._alert_box)
        self._cap_note = label("", "small")
        box.addWidget(self._cap_note)
        box.addStretch()
        self._shown_alerts = None
        return frame

    def _build_connections(self):
        frame, box = card((6, 16, 6, 6))
        top = QHBoxLayout()
        top.setContentsMargins(12, 0, 12, 0)
        top.setSpacing(8)
        top.addWidget(label("Active connections", "heading"))
        self._count = label("", "muted")
        top.addWidget(self._count)
        top.addStretch()
        top.addWidget(label("Filter", "small"))
        self._filter = QLineEdit()
        self._filter.setPlaceholderText("App, host or IP")
        self._filter.setAccessibleName("Filter connections by app, host or IP")
        self._filter.setClearButtonEnabled(True)
        self._filter.setFixedWidth(180)
        self._filter.textChanged.connect(self._show_connections)
        top.addWidget(self._filter)
        box.addLayout(top)
        self._table = DataTable([
            Column("App", 16, lambda r: r["exe_name"]),
            Column("Remote host", 24, lambda r: r["domain"] or r["dest_ip"]),
            Column("IP : port", 20, lambda r: f"{r['dest_ip']} : {r['remote_port']}",
                   font=theme.mono(12)),
            Column("Country", 12, lambda r: "Home network" if r["is_local"]
                   else formatting.country(r["country"])),
            Column("Proto", 8, lambda r: formatting.protocol(r["protocol"], r["remote_port"])),
            Column("↓ /s", 10, lambda r: self._rate(r["down_s"]), right=True, color=theme.DOWN),
            Column("↑ /s", 10, lambda r: self._rate(r["up_s"]), right=True, color=theme.UP),
        ], "Active connections")
        box.addWidget(self._table)
        self._table_note = label("", "small")
        self._table_note.setContentsMargins(12, 10, 12, 10)
        box.addWidget(self._table_note)
        return frame

    def _rate(self, bytes_per_s) -> str:
        if self._units == "Mbps":
            return formatting.speed(bytes_per_s, "Mbps")
        return formatting.size(bytes_per_s)

    # --- showing data -------------------------------------------------------

    def show_data(self, s: Snapshot) -> None:
        self._units = s.units
        network = s.settings.get("status.network") if s.collector_alive else None
        now = datetime.now()
        parts = [network, NETWORK_TYPES.get(s.settings.get("status.network_type", "")) if network
                 else None, f"{now:%A} {now.day} {now:%b}"]
        self._subtitle.set_full_text(" · ".join(p for p in parts if p))
        self._pause.setText("Resume capture" if s.paused else "Pause capture")
        self._pause.setEnabled(s.has_database)
        self._show_banner(s)

        down, up = s.speed
        self._down.set_value(*formatting.split_speed(down, s.units))
        self._up.set_value(*formatting.split_speed(up, s.units))
        self._down_peak.setText("Peak today " + formatting.speed(s.peaks[0], s.units))
        self._up_peak.setText("Peak today " + formatting.speed(s.peaks[1], s.units))
        self._today.set_value(*formatting.split_size(s.today_down + s.today_up))
        self._today_down.setText("↓ " + formatting.size(s.today_down))
        self._today_up.setText("↑ " + formatting.size(s.today_up))
        self._show_cycle(s)
        self._chart.set_data(s.down_history, s.up_history, s.units)

        self._top_total = s.apps[0]["down"] + s.apps[0]["up"] if s.apps else 1
        self._apps.set_rows(s.apps)
        self._apps.setVisible(bool(s.apps))
        self._no_apps.setVisible(not s.apps)
        self._show_alerts(s)
        self._connections = s.connections
        self._show_connections()

    def _show_banner(self, s: Snapshot) -> None:
        text = ""
        if not s.collector_alive:
            text = ("The collector is not running, so no traffic is being recorded. "
                    "Windows may ask for permission to start it.")
        elif s.paused:
            text = "Capture is paused. Traffic is not being recorded until you resume it."
        elif s.settings.get("status.capture_mode") != "etw":
            reason = s.settings.get("status.capture_error") or "Exact capture is not available."
            text = f"The split between apps is an estimate. {reason}"
        self._banner_text.setText(text)
        self._banner.setVisible(bool(text))
        self._start.setVisible(not s.collector_alive)

    def _show_cycle(self, s: Snapshot) -> None:
        cap = plan_cap_bytes(s.settings)
        days = s.cycle_days_left
        self._days_left.setText(f"{days} day{'' if days == 1 else 's'} left" if days else "")
        if cap:
            self._cycle.set_value(f"{s.cycle_used / 1e9:.1f}", f"/ {cap / 1e9:g} GB")
            self._cycle_bar.set_value(s.cycle_used / cap)
        else:
            self._cycle.set_value(*formatting.split_size(s.cycle_used))
        self._cycle_bar.setVisible(bool(cap))
        self._no_cap.setVisible(not cap)
        self._cap_note.setText(f"Monthly cap warning at {cap * 0.75 / 1e9:g} GB" if cap else "")
        self._cap_note.setVisible(bool(cap))
        peak = s.settings["plan_peak_gb"]
        self._peak_data.setText("Peak data " + formatting.size(s.peak_used)
                                + (f" of {peak} GB" if peak else ""))
        self._peak_data.setVisible(s.settings["plan_offpeak"] == "1")

    def _show_alerts(self, s: Snapshot) -> None:
        alerts = [(a["kind"], a["message"]) for a in s.alerts]
        if alerts == self._shown_alerts:
            return
        self._shown_alerts = alerts
        while self._alert_box.count():
            old = self._alert_box.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        if not alerts:
            self._alert_box.addWidget(label("No alerts today.", "small"))
        for kind, message in alerts:
            self._alert_box.addWidget(self._alert(kind, message))

    @staticmethod
    def _alert(kind: str, message: str) -> QFrame:
        """One alert. The first line of the message is its title."""
        info = kind == "new_app"
        frame = QFrame()
        frame.setProperty("kind", "alert-info" if info else "alert-warning")
        row = QHBoxLayout(frame)
        row.setContentsMargins(12, 12, 12, 12)
        row.setSpacing(10)
        icon = label()
        icon.setPixmap(theme.pixmap("info", 18, theme.DOWN) if info
                       else theme.pixmap("warning", 18, theme.UP))
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        title, _, detail = message.partition("\n")
        heading = label(title)
        heading.setStyleSheet("font-weight: 600")
        heading.setWordWrap(True)
        texts.addWidget(heading)
        if detail:
            more = label(detail, color="#A9B7CC" if info else "#C9B79F")
            more.setWordWrap(True)
            texts.addWidget(more)
        row.addLayout(texts, 1)
        return frame

    def _show_connections(self) -> None:
        wanted = self._filter.text().strip().lower()
        rows = [r for r in self._connections
                if any(wanted in (r[k] or "").lower() for k in ("exe_name", "domain", "dest_ip"))]
        self._count.setText(f"· {len(rows)}")
        self._table.set_rows(rows[:MAX_CONNECTIONS])
        note = ""
        if len(rows) > MAX_CONNECTIONS:
            note = f"Showing the {MAX_CONNECTIONS} busiest. Use the filter to find others."
        elif not rows:
            note = (f"Nothing matches “{self._filter.text().strip()}”." if self._connections
                    else "No connections in the last minute.")
        self._table_note.setText(note)
        self._table_note.setVisible(bool(note))
