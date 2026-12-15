"""Tests for the dashboard. The window is never shown on the real screen."""
import time
from datetime import datetime

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from netwatch import tray
from netwatch.db import models, queries
from netwatch.db.models import TrafficRow
from netwatch.ui import formatting, theme
from netwatch.ui.data import DataSource, Snapshot
from netwatch.ui.main_window import MainWindow


@pytest.fixture(scope="session")
def app():
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("NETWATCH_DATA_DIR", str(tmp_path))
    conn = models.connect()
    yield conn
    conn.close()


def fill(conn, now):
    """One app with steady traffic to the internet and to the home network."""
    with conn:
        app_id = models.upsert_app(conn, "chrome", "chrome.exe", None, None, now)
        net = models.upsert_network(conn, "Home", "wifi")
        models.add_destination(conn, "8.8.8.8", False)
        models.add_destination(conn, "192.168.1.5", True)
        for i in range(10):
            models.write_traffic(conn, [
                TrafficRow(int(now) - i, 1, app_id, "8.8.8.8", net, "UDP", 443, 3000, 300),
                TrafficRow(int(now) - i, 1, app_id, "192.168.1.5", net, "TCP", 445, 9999, 1)])
        models.set_settings(conn, {"status.heartbeat": int(now), "status.started": int(now),
                                   "status.capture_mode": "etw"})


def ts(*args):
    return datetime(*args).timestamp()


def test_billing_cycle_dates():
    start, end, left = queries.cycle_bounds(ts(2026, 12, 20, 13), 1)
    assert (start, end, left) == (ts(2026, 12, 1), ts(2027, 1, 1), 12)
    start, end, left = queries.cycle_bounds(ts(2027, 1, 5), 25)
    assert (start, end, left) == (ts(2026, 12, 25), ts(2027, 1, 25), 20)
    # The 31st in a short month means the last day of that month.
    start, end, left = queries.cycle_bounds(ts(2027, 2, 28, 1), 31)
    assert (start, end) == (ts(2027, 2, 28), ts(2027, 3, 31))
    start, end, left = queries.cycle_bounds(ts(2027, 2, 27), 31)
    assert (start, end, left) == (ts(2027, 1, 31), ts(2027, 2, 28), 1)


def test_formatting():
    assert formatting.size(1_420_000_000) == "1.42 GB"
    assert formatting.size(96_000_000) == "96 MB"
    assert formatting.size(999_600) == "1.0 MB"
    assert formatting.speed(4_200_000, "MB/s") == "4.2 MB/s"
    assert formatting.speed(4_200_000, "Mbps") == "33.6 Mbps"
    assert formatting.country("SG") == "Singapore" and formatting.country(None) == "–"
    assert formatting.protocol("UDP", 443) == "QUIC"
    for n in (0, 999, 85_000, 99_499, 99_500, 9.94e6, 9.95e6, 900e6):
        assert len(formatting.tray_speed(n, "MB/s")) <= 3


def test_snapshot_before_the_collector_ever_ran(tmp_path, monkeypatch):
    monkeypatch.setenv("NETWATCH_DATA_DIR", str(tmp_path / "missing"))
    s = DataSource().snapshot()
    assert not s.has_database and not s.collector_alive
    assert not (tmp_path / "missing").exists()


def test_snapshot_numbers(conn):
    fill(conn, time.time())
    data = DataSource()
    s = data.snapshot()
    data.close()
    assert s.collector_alive and s.speed == (3000, 300) and len(s.down_history) == 60
    assert s.today_down + s.today_up == s.cycle_used
    assert [r["exe_name"] for r in s.apps] == ["chrome.exe"]
    assert len(s.connections) == 2


def test_network_that_does_not_count_is_left_out_of_the_plan(conn):
    now = time.time()
    fill(conn, now)
    with conn:
        conn.execute("UPDATE networks SET counts = 0")
    start, end, _ = queries.cycle_bounds(now, 1)
    assert queries.plan_usage(conn, start, end) == 0


def test_pause_is_saved(conn):
    data = DataSource()
    assert data.save_setting("capture_paused", "1")
    assert data.snapshot().paused
    data.close()


def test_window_shows_and_filters_data(app, conn):
    fill(conn, time.time())
    data = DataSource()
    window = MainWindow(data)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.show_data(data.snapshot())
    page = window.dashboard
    assert page._down.number.text() == "3" and page._banner.isHidden()
    assert page._count.text() == "· 2"
    page._filter.setText("8.8.8")
    assert page._count.text() == "· 1"
    page._filter.setText("nothing like this")
    assert "Nothing matches" in page._table_note.text()
    window.show_data(Snapshot())
    assert not page._banner.isHidden() and not page._start.isHidden()
    for key in ("apps", "destinations", "reports", "settings", "dashboard"):
        window.open_page(key)
    window.hide()
    data.close()


def test_tray_states(app, conn):
    icon = tray.Tray()
    assert "Collector stopped" in icon.toolTip()
    fill(conn, time.time())
    data = DataSource()
    icon.show_data(data.snapshot(full=False))
    assert "↓ 3 KB/s" in icon.toolTip()
    assert icon._collector.text() == "Stop collector"
    data.save_setting("capture_paused", "1")
    icon.show_data(data.snapshot(full=False))
    assert icon._pause.text() == "Resume capture"
    data.close()