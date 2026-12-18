"""Decides when to warn you. The collector runs this every few seconds.

An alert is a row in alerts_log: the first line of the message is its title. Its
key makes sure that you get each alert only once, e.g. once per day and app.
"""
from datetime import datetime

from netwatch.db import models, queries, reports, usage
from netwatch.db.models import day_start

THRESHOLDS = (100, 90, 75)      # percent of the data plan
IDLE_SECONDS = 600              # nobody touched the PC for 10 minutes
IDLE_BYTES = 100e6              # "heavy traffic": this much in those 10 minutes
NEW_APP_SECONDS = 600


def size(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def number(text: str) -> float:
    try:
        return max(0.0, float(text))
    except ValueError:
        return 0.0


def cycle(settings, now) -> tuple[int, int]:
    day = min(31, max(1, int(number(settings["cycle_start_day"]) or 1)))
    return queries.cycle_bounds(now, day)[:2]


class AlertRules:
    def __init__(self):
        self._idle_alert_given = False

    def check(self, conn, settings: dict, now: float, idle_seconds: float) -> None:
        if settings["alert_plan"] == "1":
            self._plan(conn, settings, now)
        if settings["alert_upload"] == "1":
            self._upload(conn, settings, now)
        if settings["alert_new_app"] == "1":
            self._new_apps(conn, now)
        self._limits(conn, settings, now)
        if idle_seconds < IDLE_SECONDS:
            self._idle_alert_given = False
        elif settings["alert_idle"] == "1" and not self._idle_alert_given:
            self._idle(conn, now)

    @staticmethod
    def _plan(conn, settings, now) -> None:
        start, end = cycle(settings, now)
        plans = [("plan", "data plan", number(settings["plan_cap_gb"]) * 1e9)]
        off_peak = reports.parse_hours(settings["offpeak_hours"])
        if settings["plan_offpeak"] == "1" and off_peak:
            plans.append(("peak", "peak data", number(settings["plan_peak_gb"]) * 1e9))
        if not any(cap for _, _, cap in plans):
            return
        hours = reports.plan_hours(conn, start, end)
        for name, text, cap in plans:
            if not cap:
                continue
            used = reports.peak_bytes(hours, off_peak) if name == "peak" \
                else sum(total for _, total in hours)
            reached = next((t for t in THRESHOLDS if used >= cap * t / 100), None)
            if reached is None:
                continue
            # Going straight past 75% and 90% gives one alert, not three.
            prefix = f"{name}:{start}:{cap:.0f}:"
            given = [int(r["key"].rsplit(":", 1)[1]) for r in conn.execute(
                "SELECT key FROM alerts_log WHERE key LIKE ?", (prefix + "%",))]
            if max(given, default=0) >= reached:
                continue
            title = f"You have used all of your {text}" if reached == 100 \
                else f"{reached}% of your {text} is used"
            until = datetime.fromtimestamp(end)
            models.add_alert(conn, now, "plan", f"{title}\n{size(used)} of {size(cap)}. The next "
                             f"billing cycle starts on {until.day} {until:%b}.",
                             prefix + str(reached))

    @staticmethod
    def _upload(conn, settings, now) -> None:
        limit = number(settings["alert_upload_mb"]) * 1e6
        if not limit:
            return
        today = day_start(now)
        for r in conn.execute(
                """
                SELECT a.id, a.exe_name, SUM(u.bytes_up) AS up FROM usage_hourly u
                JOIN apps a ON a.id = u.app_id WHERE u.ts >= ?
                GROUP BY u.app_id HAVING SUM(u.bytes_up) > ?
                """, (today, limit)).fetchall():
            models.add_alert(conn, now, "upload",
                             f"{r['exe_name']} uploaded {size(r['up'])} today\n"
                             f"Your warning level is {size(limit)} per app and day.",
                             f"upload:{r['id']}:{today}", r["id"])

    @staticmethod
    def _new_apps(conn, now) -> None:
        began = usage.monitoring_since(conn)
        for r in conn.execute(
                "SELECT id, exe_name, path, description, first_seen FROM apps "
                "WHERE first_seen > ? AND id IN (SELECT app_id FROM usage_hourly WHERE ts > ?)",
                (int(now) - NEW_APP_SECONDS, int(now) - 7200)).fetchall():
            if usage.is_new_app(r["first_seen"], began, now):
                models.add_alert(conn, now, "new_app",
                                 f"New app: {r['exe_name']}\nIt used the internet for the first "
                                 f"time. {r['path'] or r['description'] or ''}".rstrip(),
                                 f"new_app:{r['id']}", r["id"])

    @staticmethod
    def _limits(conn, settings, now) -> None:
        limits = conn.execute("SELECT l.app_id, l.limit_bytes, l.period, a.exe_name FROM "
                              "app_limits l JOIN apps a ON a.id = l.app_id").fetchall()
        for r in limits:
            start = day_start(now) if r["period"] == "day" else cycle(settings, now)[0]
            used = conn.execute("SELECT COALESCE(SUM(bytes_down + bytes_up), 0) FROM usage_hourly "
                                "WHERE app_id = ? AND ts >= ?", (r["app_id"], start)).fetchone()[0]
            if used >= r["limit_bytes"]:
                when = "today" if r["period"] == "day" else "in this billing cycle"
                models.add_alert(conn, now, "limit",
                                 f"{r['exe_name']} reached its limit\nIt used {size(used)} {when}. "
                                 f"The limit you set is {size(r['limit_bytes'])}.",
                                 f"limit:{r['app_id']}:{start}:{r['limit_bytes']}", r["app_id"])

    def _idle(self, conn, now) -> None:
        rows = conn.execute(
            """
            SELECT a.id, a.exe_name, SUM(t.bytes_down + t.bytes_up) AS total
            FROM traffic_minute t JOIN apps a ON a.id = t.app_id
            JOIN destinations d ON d.ip = t.dest_ip
            WHERE t.ts > ? AND d.is_local = 0 GROUP BY t.app_id ORDER BY total DESC
            """, (int(now) - IDLE_SECONDS,)).fetchall()
        total = sum(r["total"] for r in rows)
        if total >= IDLE_BYTES:
            self._idle_alert_given = True
            models.add_alert(conn, now, "idle",
                             f"Heavy traffic while the PC is idle\n{size(total)} in the last 10 "
                             f"minutes, mostly by {rows[0]['exe_name']}.", None, rows[0]["id"])
