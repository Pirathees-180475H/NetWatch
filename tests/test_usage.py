"""Tests for the Apps and Destinations screens."""
import time
from datetime import date, datetime, timedelta

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from netwatch import domains
from netwatch.db import models, usage
from netwatch.db.models import TrafficRow
from netwatch.ui import formatting
from netwatch.ui.data import DataSource
from netwatch.ui.main_window import MainWindow
from tests.test_dashboard import app, conn     # noqa: F401  (shared fixtures)

NOON = datetime(2026, 12, 20, 12).timestamp()
DAY = 86400


def add(conn, when, exe, ip, down, up=0, domain=None, country=None, asn=None,
        local=False, protocol="TCP", port=443, first_seen=None):
    with conn:
        app_id = models.upsert_app(conn, exe, exe, f"C:\\Apps\\{exe}", None, first_seen or when)
        net = models.upsert_network(conn, "Home", "wifi")
        models.add_destination(conn, ip, local)
        if domain:
            models.set_domain(conn, ip, domain, "dns")
        models.set_geo(conn, ip, country, asn)
        models.write_traffic(conn, [TrafficRow(int(when), 1, app_id, ip, net, protocol, port,
                                               down, up)])
    return app_id


def test_site_names():
    assert domains.site("rr4---sn-x.googlevideo.com") == "googlevideo.com"
    assert domains.site("www.bbc.co.uk") == "bbc.co.uk"
    assert domains.site("eu.teams.microsoft.com") == "teams.microsoft.com"
    assert domains.site("www.microsoft.com") == domains.site("microsoft.com") == "microsoft.com"
    assert domains.site("localhost") == "localhost"
    assert domains.unnamed_group("104.18.3.4") == "104.18.x.x"
    assert domains.unnamed_group("2603:1063::5") == "2603:1063:…"
    assert domains.subnet("142.250.4.110") == "142.250.4.0/24"


def test_periods():
    cycle = (1, 2)
    today = datetime(2026, 12, 20).timestamp()
    assert usage.period("today", NOON, cycle) == (today, today + DAY)
    assert usage.period("week", NOON, cycle) == (today - 6 * DAY, today + DAY)
    assert usage.period("cycle", NOON, cycle) == cycle
    custom = date(2026, 12, 1), date(2026, 12, 2)
    start, end = usage.period("custom", NOON, cycle, custom)
    assert end - start == 2 * DAY


def test_apps_in_period(conn):
    add(conn, NOON, "a.exe", "8.8.8.8", 100, 10, "x.example.com")
    add(conn, NOON, "a.exe", "8.8.4.4", 100, 10, "x.example.com")
    add(conn, NOON, "a.exe", "192.168.1.2", 999, local=True)
    add(conn, NOON - 3 * DAY, "b.exe", "8.8.8.8", 50)
    today = usage.apps(conn, *usage.period("today", NOON, (0, 0)))
    assert [(r["exe_name"], r["down"], r["up"], r["hosts"]) for r in today] == [("a.exe", 200, 20, 1)]
    assert today[0]["last_active"] == NOON
    assert len(usage.apps(conn, *usage.period("week", NOON, (0, 0)))) == 2


def test_new_badge():
    start = NOON - 10 * DAY
    assert usage.is_new_app(NOON - 3600, start, NOON)
    assert not usage.is_new_app(NOON - 2 * DAY, start, NOON)
    assert not usage.is_new_app(NOON - 60, NOON - 3600, NOON)      # NetWatch's first day


def test_app_days_and_sites(conn):
    for i in range(5):
        app_id = add(conn, NOON - i * DAY, "a.exe", f"8.8.8.{i}", 100 * (i + 1),
                     domain=f"www.site{i}.com")
    days = usage.app_days(conn, app_id, NOON)
    assert len(days) == 14 and days[-1] == (date(2026, 12, 20), 100) and days[0][1] == 0
    sites = usage.app_sites(conn, app_id, 0, NOON + DAY)
    assert sites == [("site4.com", 500), ("site3.com", 400), ("site2.com", 300),
                     ("Other (2 hosts)", 300)]


def test_grouping_never_loses_traffic(conn):
    add(conn, NOON, "a.exe", "142.250.4.1", 1000, 1, "r1.googlevideo.com", "SG", "Google LLC",
        protocol="UDP")
    add(conn, NOON, "b.exe", "142.250.4.2", 500, 1, "r2.googlevideo.com", "SG", "Google LLC")
    add(conn, NOON, "c.exe", "104.18.1.1", 70)
    add(conn, NOON, "c.exe", "104.18.2.2", 30)
    rows = usage.destination_rows(conn, 0, NOON + DAY)
    for by, count in (("domain", 2), ("ip", 4), ("country", 2), ("provider", 2)):
        groups = usage.group_destinations(rows, by)
        assert len(groups) == count and sum(g.total for g in groups) == 1602
    video, unnamed = usage.group_destinations(rows, "domain")
    assert (video.key, video.provider, video.used_by) == ("googlevideo.com", "Google LLC", "a.exe, b.exe")
    assert (unnamed.key, unnamed.named, len(unnamed.ips)) == ("104.18.x.x", False, 2)
    shares = usage.protocol_shares(conn, video.ips, 0, NOON + DAY)
    assert [name for name, _ in shares] == ["QUIC", "TCP 443"]
    assert sum(share for _, share in shares) == pytest.approx(1)


def test_peak_hours(conn):
    evening = datetime(2026, 12, 19, 21, 30).timestamp()
    add(conn, evening, "a.exe", "8.8.8.8", 900)
    add(conn, evening + 3600, "a.exe", "8.8.8.8", 800)
    add(conn, NOON, "a.exe", "8.8.8.8", 1000)
    assert usage.peak_hour(conn, ["8.8.8.8"], 0, NOON + DAY) == 21
    assert usage.peak_hour(conn, ["1.1.1.1"], 0, NOON + DAY) is None


def test_time_texts():
    assert formatting.last_active(NOON - 70, NOON) == "Now"
    assert formatting.last_active(NOON - 720, NOON) == "12 min ago"
    assert formatting.last_active(NOON - 7300, NOON) == "2 h ago"
    assert formatting.last_active(NOON - 6 * 3600, NOON) == "Today 06:00"
    assert formatting.last_active(NOON - DAY, NOON) == "Yesterday"
    assert formatting.last_active(NOON - 15 * DAY, NOON) == "5 Dec"
    assert formatting.two_hours(21) == "9–11 PM"
    assert formatting.two_hours(23) == "11 PM – 1 AM"
    assert formatting.two_hours(11) == "11 AM – 1 PM"


def test_screens_work_together(app, conn):
    now = time.time()
    add(conn, now, "big.exe", "8.8.8.8", 5000, 5, "www.big.com", "US", "Big Inc")
    add(conn, now, "small.exe", "9.9.9.9", 100, 900, "www.small.com", "SG", "Small Ltd")
    data = DataSource()
    window = MainWindow(data)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.resize(1280, 900)
    window.show()
    window.show_data(data.snapshot())

    window.open_page("apps")
    page = window._pages["apps"]
    app.processEvents()
    assert "2 apps" in page.subtitle.toolTip()
    assert page._name.toolTip() == "big.exe"
    page._sort.setCurrentText("Upload")
    assert page._table._model.rows[0]["exe_name"] == "small.exe"
    assert page._name.toolTip() == "big.exe"            # the selection stays put
    QTest.mouseClick(page._table.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(60, 20))
    assert page._name.toolTip() == "small.exe"
    QTest.keyClick(page._table, Qt.Key.Key_Down)
    assert page._name.toolTip() == "big.exe"
    page._search.setText("zzz")
    assert "No app matches" in page._note.text()
    page._search.clear()
    page._custom = (date.today() - timedelta(days=9), date.today() - timedelta(days=8))
    page._period = "custom"
    page.refresh()
    assert "0 apps" in page.subtitle.toolTip() and page._details.isHidden()

    window.open_page("destinations")
    page = window._pages["destinations"]
    assert page._heading.toolTip() == "Selected: big.com"
    assert [b.isHidden() for b in page._countries] == [False, False, True, True, True]
    for by in ("ip", "country", "provider", "domain"):
        page._choose_group(by)
        assert len(page._table._model.rows) == 2
    page._search.setText("small ltd")
    assert len(page._table._model.rows) == 1
    window.hide()
    data.close()