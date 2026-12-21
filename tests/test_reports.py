"""Tests for reports, exports and the schedule."""
import csv
import time
from datetime import date, datetime

import pytest
from openpyxl import load_workbook

from netwatch.db import models, reports
from netwatch.reports import builder, exporters, scheduler
from netwatch.reports.builder import Options
from netwatch.reports.export_csv import safe_text
from netwatch.ui.data import DataSource
from tests.test_dashboard import app, conn     # noqa: F401  (shared fixtures)
from tests.test_usage import DAY, NOON, add


def fill(conn):
    add(conn, NOON, "a.exe", "8.8.8.8", 3_000_000, 1_000_000)
    add(conn, NOON, "a.exe", "192.168.1.2", 999_000_000, local=True)
    add(conn, NOON - DAY, "b.exe", "8.8.8.8", 6_000_000, 0)
    add(conn, NOON - 2 * DAY, "a.exe", "8.8.8.8", 2_000_000, 0)


def test_totals_and_filters(conn):
    fill(conn)
    r = builder.build(conn, Options(), NOON)
    assert (r.total, r.down, r.up) == (12_000_000, 11_000_000, 1_000_000)
    assert r.daily_average == 4_000_000                     # 3 days with data, not 20
    assert r.busiest == (date(2026, 12, 19), 6_000_000)
    assert r.title == "Daily usage · 1 Dec – 20 Dec 2026" and len(r.buckets) == 20
    assert [a[0] for a in r.apps] == ["a.exe", "b.exe"]
    assert sum(b.total for b in r.buckets) == sum(r.hours) == r.total
    assert builder.build(conn, Options(app="b.exe"), NOON).total == 6_000_000
    assert builder.build(conn, Options(direction="up"), NOON).total == 1_000_000
    assert builder.build(conn, Options(period="today"), NOON).total == 4_000_000
    assert builder.build(conn, Options(period="month"), NOON).total == 0
    for group in builder.GROUPS:
        assert sum(b.total for b in builder.build(conn, Options(group=group), NOON).buckets) == r.total


def test_grouping_dates():
    when = datetime(2026, 12, 17, 15, 30)       # a Thursday
    assert reports.bucket_start(when, "week") == datetime(2026, 12, 14)
    assert reports.bucket_start(when, "month") == datetime(2026, 12, 1)
    assert reports.next_bucket(datetime(2026, 12, 1), "month") == datetime(2027, 1, 1)


def test_projection():
    start, end = NOON - 10 * DAY, NOON + 10 * DAY
    assert reports.projection(100, NOON, start, end, start) == pytest.approx(200)
    # Installed five days ago: the same 100 bytes mean a faster pace.
    assert reports.projection(100, NOON, start, end, NOON - 5 * DAY) == pytest.approx(300)
    assert reports.projection(100, NOON, start, end, NOON - 3600) is None
    assert reports.projection(0, NOON, start, end, None) is None


def test_off_peak_hours():
    assert reports.parse_hours("00:00 – 08:00") == (0, 8)
    assert reports.parse_hours("22-6") == (22, 6)
    assert reports.parse_hours("20:00 - 24:00") == (20, 0)
    for wrong in ("", "8", "08:30 – 09:00", "25 – 3", "5 – 5", "night"):
        assert reports.parse_hours(wrong) is None
    assert [h for h in range(24) if reports.is_off_peak(h, (22, 2))] == [0, 1, 22, 23]
    assert reports.is_off_peak(23, (20, 0)) and not reports.is_off_peak(0, (20, 0))


def test_old_database_is_upgraded(conn):
    fill(conn)
    before = conn.execute("SELECT SUM(bytes_down + bytes_up) FROM usage_hourly").fetchone()[0]
    with conn:
        conn.execute("DROP TABLE usage_hourly")
    again = models.connect()
    assert again.execute("SELECT SUM(bytes_down + bytes_up) FROM usage_hourly").fetchone()[0] == before
    again.close()


def test_exports_agree(app, conn, tmp_path):
    fill(conn)
    add(conn, NOON, "=evil.exe", "8.8.8.8", 5_000_000)
    data = DataSource()
    r = data.ask(builder.build, Options(), NOON)
    for kind in ("csv", "xlsx", "pdf"):
        exporters.export(data, r, tmp_path / f"r.{kind}")
    with open(tmp_path / "r.csv", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert sum(int(x["Total (bytes)"]) for x in rows) == r.total
    assert "'=evil.exe" in {x["App"] for x in rows}
    book = load_workbook(tmp_path / "r.xlsx")
    assert book.sheetnames == ["Summary", "Usage", "Apps", "Hours", "Charts"]
    assert sum(c.value for c in book["Usage"]["D"][1:]) == pytest.approx(r.total / 1e6)
    evil = next(c for c in book["Apps"]["A"] if c.value == "=evil.exe")
    assert evil.data_type != "f"
    assert (tmp_path / "r.pdf").read_bytes().startswith(b"%PDF")
    assert not list(tmp_path.glob("*.part"))
    data.close()


def test_empty_report_can_be_built(conn):
    r = builder.build(conn, Options(), NOON)
    assert r.total == 0 and r.busiest is None and r.hours_note == "No usage in this period."


def test_formula_guard():
    assert safe_text("=1+1") == "'=1+1" and safe_text("chrome.exe") == "chrome.exe"


def test_schedule_dates():
    s = dict(models.DEFAULT_SETTINGS)
    monday = datetime(2026, 12, 21, 9, 0)
    assert scheduler.last_slot(s, monday) == (monday, date(2026, 12, 14), date(2026, 12, 20))
    assert scheduler.last_slot(s, datetime(2026, 12, 21, 8, 59))[0] == datetime(2026, 12, 14, 9)
    s["schedule_every"] = "month"
    assert scheduler.last_slot(s, monday)[1:] == (date(2026, 11, 1), date(2026, 11, 30))
    s["schedule_every"] = "day"
    assert scheduler.last_slot(s, monday)[1:] == (date(2026, 12, 20), date(2026, 12, 20))
    s["schedule_every"] = "off"
    assert scheduler.last_slot(s, monday) is None and scheduler.describe(s).startswith("Off")


def test_scheduled_report_is_made_once(app, conn, tmp_path):
    fill(conn)
    place = tmp_path / "out"
    data = DataSource()
    data.save_settings({"schedule_folder": str(place)})
    job = scheduler.Scheduler(data)

    def run(now):
        return job.run_if_due(models.get_settings(conn), now)
    assert run(NOON) is None                            # only remembers when it began
    assert run(NOON + 3600) is None and not place.exists()
    worked, message = run(NOON + DAY)                   # Monday 12:00, so 09:00 was missed
    assert worked and "weekly report" in message
    assert [p.name for p in place.iterdir()] == ["NetWatch 2026-12-14 to 2026-12-20.pdf"]
    assert run(NOON + DAY + 60) is None
    # A folder that cannot be used: one message, then wait before trying again.
    (tmp_path / "file").write_text("x")
    data.save_settings({"schedule_folder": str(tmp_path / "file")})
    add(conn, NOON + 7 * DAY, "a.exe", "8.8.8.8", 10)
    assert run(NOON + 8 * DAY)[0] is False and run(NOON + 8 * DAY + 60) is None
    data.close()


def test_time_zone_is_local(conn):
    add(conn, NOON, "a.exe", "8.8.8.8", 10)
    assert builder.build(conn, Options(period="today"), NOON).hours[12] == 10
    assert time.localtime(NOON).tm_hour == 12
