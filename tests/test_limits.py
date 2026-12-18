"""Tests for alerts, limits, settings, blocking and the history import.

Nothing here changes Windows: the firewall is never touched.
"""
import time

import pytest
from PySide6.QtCore import Qt

from netwatch import firewall, srum
from netwatch.alerts import notifier
from netwatch.alerts.rules import AlertRules
from netwatch.collector.aggregator import Collector
from netwatch.db import models, reports, usage
from netwatch.db.models import Flow
from netwatch.ui.data import DataSource
from netwatch.ui.main_window import MainWindow
from netwatch.ui.pages.apps import LimitDialog
from tests.test_dashboard import app, conn     # noqa: F401  (shared fixtures)
from tests.test_usage import DAY, NOON, add


def settings(**changes):
    return {**models.DEFAULT_SETTINGS, **changes}


def titles(conn):
    return [r["message"].split("\n")[0] for r in conn.execute("SELECT message FROM alerts_log ORDER BY id")]


def check(conn, rules, s, now=NOON, idle=0):
    with conn:
        rules.check(conn, s, now, idle)
    return titles(conn)


def test_plan_alerts_come_once_per_level(conn):
    s, rules = settings(plan_cap_gb="1", alert_upload="0"), AlertRules()
    add(conn, NOON - 60 * DAY, "a.exe", "8.8.8.8", 1)
    add(conn, NOON, "a.exe", "8.8.8.8", 700_000_000)
    assert check(conn, rules, s) == []
    add(conn, NOON, "a.exe", "8.8.8.8", 60_000_000)
    assert check(conn, rules, s) == ["75% of your data plan is used"]
    assert len(check(conn, AlertRules(), s)) == 1           # also after a restart
    add(conn, NOON, "a.exe", "8.8.8.8", 300_000_000)        # straight past 90%
    assert check(conn, rules, s)[1:] == ["You have used all of your data plan"]
    with conn:
        conn.execute("DELETE FROM alerts_log")
        conn.execute("UPDATE networks SET counts = 0")
    assert check(conn, rules, s) == []                      # this network is not part of it


def test_peak_data_alert(conn):
    s = settings(plan_offpeak="1", plan_peak_gb="1", alert_upload="0")
    night = NOON - 9 * 3600
    add(conn, NOON - 60 * DAY, "a.exe", "8.8.8.8", 1)
    add(conn, night, "a.exe", "8.8.8.8", 5_000_000_000)
    assert check(conn, AlertRules(), s) == []
    add(conn, NOON, "a.exe", "8.8.8.8", 950_000_000)
    assert check(conn, AlertRules(), s) == ["90% of your peak data is used"]


def test_upload_new_app_and_limit_alerts(conn):
    rules = AlertRules()
    add(conn, NOON - 10 * DAY, "old.exe", "8.8.8.8", 1)
    app_id = add(conn, NOON, "sync.exe", "8.8.8.8", 5, 300_000_000)
    assert check(conn, rules, settings()) == ["sync.exe uploaded 300 MB today", "New app: sync.exe"]
    with conn:
        models.set_app_limit(conn, app_id, 200_000_000, "day")
    assert check(conn, rules, settings())[2:] == ["sync.exe reached its limit"]
    assert len(check(conn, rules, settings())) == 3
    assert check(conn, rules, settings(), NOON + DAY)[3:] == []     # nothing used the next day
    with conn:
        models.set_app_limit(conn, app_id, 0, "day")
    assert usage.app_limit(conn, app_id) is None


def test_no_new_app_alerts_on_the_first_day(conn):
    add(conn, NOON, "a.exe", "8.8.8.8", 5)
    assert check(conn, AlertRules(), settings()) == []


def test_idle_alert_once_per_absence(conn):
    s, rules = settings(alert_idle="1"), AlertRules()
    add(conn, NOON - 60 * DAY, "big.exe", "8.8.8.8", 1)
    add(conn, NOON - 120, "big.exe", "8.8.8.8", 150_000_000)
    assert check(conn, rules, s, idle=60) == []
    assert check(conn, rules, s, idle=700) == ["Heavy traffic while the PC is idle"]
    assert len(check(conn, rules, s, idle=715)) == 1
    check(conn, rules, s, idle=0)
    assert len(check(conn, rules, s, idle=700)) == 2


class FakeTray:
    class messageClicked:
        connect = staticmethod(lambda *_: None)


def test_notifications_are_shown_once(app, conn):
    data = DataSource()
    n = notifier.Notifier(data, FakeTray())
    shown = []
    n.show = lambda title, detail: shown.append((title, detail))
    with conn:
        for i in range(5):
            models.add_alert(conn, NOON, "plan", f"Title {i}\nDetail")
    n.check(settings())
    n.check(settings())
    assert [t for t, _ in shown] == ["Title 2", "Title 3", "Title 4"]
    with conn:
        models.add_alert(conn, NOON, "plan", "Quiet")
    n.check(settings(alert_toast="0"))
    n.check(settings())
    assert len(shown) == 3
    data.close()


class FakeCapture:
    mode = "etw"

    def __init__(self):
        self.flows = []

    def drain(self):
        flows, self.flows = self.flows, []
        return flows

    healthy = staticmethod(lambda: True)
    events_lost = staticmethod(lambda: 0)
    stop = staticmethod(lambda: None)


def test_clear_all_data_while_recording(conn):
    capture = FakeCapture()
    collector = Collector(conn, capture)
    capture.flows = [Flow(4, "TCP", "8.8.8.8", 443, 1000, 10)]
    collector.tick()
    assert reports.first_hour(conn) is not None
    with conn:
        models.set_settings(conn, {"clear_data": 1, "plan_cap_gb": 77})
    collector._next_slow = 0
    collector.tick()
    for table in ("apps", "destinations", "traffic_live", "traffic_daily", "usage_hourly"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    s = models.get_settings(conn)
    assert s["clear_data"] == "0" and s["plan_cap_gb"] == "77"
    capture.flows = [Flow(4, "TCP", "8.8.8.8", 443, 500, 5)]
    collector.tick()        # goes on recording, with a fresh app row
    assert [tuple(r) for r in conn.execute("SELECT a.exe_name, u.bytes_down FROM usage_hourly u "
                                           "JOIN apps a ON a.id = u.app_id")] == [("System", 500)]


def test_which_apps_can_be_blocked():
    assert firewall.why_not(r"C:\Apps\a.exe") == ""
    assert "services" in firewall.why_not(r"C:\Windows\System32\svchost.exe")
    for path in (None, "", "a.exe", 'C:\\a" b.exe'):
        assert "cannot be blocked" in firewall.why_not(path)
    with pytest.raises(ValueError):
        firewall.block(r"C:\Windows\System32\svchost.exe")


def test_history_import(conn):
    drives = {"\\device\\harddiskvolume3": "C:"}
    name = r"\Device\HarddiskVolume3\Apps\App-1.2.3\a.exe"
    assert srum.identify(name, drives)[:3] == (r"c:\apps\app-*\a.exe", "a.exe", r"C:\Apps\App-1.2.3\a.exe")
    assert srum.identify("Microsoft.WindowsStore_1.0_x64__8wekyb", drives)[1] == "Microsoft.WindowsStore"
    assert srum.identify("System", drives)[0] == "system"
    add(conn, NOON, "own.exe", "8.8.8.8", 100)
    hour = models.hour_start(NOON)
    totals = {(hour - 5 * 3600, "x.exe"): [70, 7], (hour - 9 * DAY, "x.exe"): [30, 3],
              (hour, "x.exe"): [9999, 0]}       # this hour was recorded by NetWatch itself
    for _ in range(2):      # importing twice must not count twice
        with conn:
            assert srum.store(conn, totals)[:2] == (1, 110)
        assert conn.execute("SELECT SUM(bytes_down + bytes_up) FROM usage_hourly").fetchone()[0] == 210
        assert conn.execute("SELECT SUM(bytes_down + bytes_up) FROM traffic_daily").fetchone()[0] == 210
    assert usage.monitoring_since(conn) == hour - 9 * DAY
    rows = usage.destination_rows(conn, 0, NOON + DAY)
    assert "Unknown destination" in [g.key for g in usage.group_destinations(rows, "domain")]


def test_history_total_is_not_counted_twice():
    """Real example: each hour also has a record without a name, the total of all apps."""
    hour = models.hour_start(NOON)
    records = [(hour + 600, "wifi", "chrome", 900, 90), (hour + 600, "wifi", "drift", 50, 5),
               (hour + 600, "wifi", None, 1000, 94),        # 50 bytes belong to no known app
               (hour + 600, "cable", "chrome", 7, 0), (hour + 600, "cable", None, 7, 0)]
    assert srum.combine(records) == {(hour, "chrome"): [907, 90], (hour, "drift"): [50, 5],
                                     (hour, "Unknown"): [50, 0]}


def test_services_are_named_like_the_collector_does():
    identity, name, path, _ = srum.identify("Dnscache", {})
    assert name.startswith("svchost (") and identity.startswith(path.lower() + "|")


def test_settings_screen(app, conn):
    now = time.time()
    app_id = add(conn, now, "a.exe", "8.8.8.8", 5000)
    data = DataSource()
    window = MainWindow(data)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.show_data(data.snapshot())
    window.open_page("settings")
    page = window._pages["settings"]
    assert not page._save.isEnabled() and page._upload_mb.text() == "250"
    page._autostart = page._start.isChecked()
    page._cap.setText("100")
    page._cap.textEdited.emit("100")
    window.show_data(data.snapshot())
    assert page._cap.text() == "100" and page._save.isEnabled()     # typing is not overwritten
    page._off_peak.setChecked(True)
    page._hours.setText("midnight")
    page.save()
    assert "whole hours" in page._message_text.text()
    assert models.get_settings(conn)["plan_cap_gb"] == ""
    page._hours.setText("22-6")
    page._peak_gb.setText("40")
    next(iter(page._network_boxes.values())).setChecked(False)
    page._units.setCurrentIndex(1)
    page.save()
    s = models.get_settings(conn)
    assert (s["plan_cap_gb"], s["offpeak_hours"], s["units"]) == ("100", "22:00 – 06:00", "Mbps")
    assert conn.execute("SELECT counts FROM networks").fetchone()[0] == 0
    window.show_data(data.snapshot())
    assert not page._save.isEnabled() and data.snapshot().cycle_used == 0

    window.open_page("reports")
    page = window._pages["reports"]
    page.refresh()
    assert page._report.total == 5000 and page._exports[0].isEnabled()
    page._app.setCurrentIndex(1)
    page.refresh()
    assert page.options().app == "a.exe" and page._report.total == 5000

    dialog = LimitDialog(window, "a.exe", None)
    assert dialog.values() == (1_000_000_000, "day")
    data.change(models.set_app_limit, app_id, *dialog.values())
    window.open_page("apps")
    page = window._pages["apps"]
    page.refresh()
    assert "1.00 GB per day" in page._status.text() and page._block_button.isEnabled()
    window.hide()
    data.close()
