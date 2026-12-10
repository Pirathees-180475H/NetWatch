"""Read-only questions behind the dashboard and the tray.

"Internet" figures leave out destinations on your own network (is_local = 1),
because copying a file to a NAS does not use your data plan.
"""
import calendar
from datetime import date, datetime

from netwatch.db import reports
from netwatch.db.models import day_start

SPEED_WINDOW = 3    # average speeds over this many seconds so they do not flicker


def app_usage(conn, now, limit=15):
    """Per app: current speed and today's totals, busiest first."""
    return conn.execute(
        """
        WITH today AS (
            SELECT t.app_id, SUM(t.bytes_down) AS down, SUM(t.bytes_up) AS up
            FROM traffic_daily t JOIN destinations d ON d.ip = t.dest_ip
            WHERE t.ts = :day AND d.is_local = 0 GROUP BY t.app_id
        ), speed AS (
            SELECT t.app_id, SUM(t.bytes_down) / :win AS down_s, SUM(t.bytes_up) / :win AS up_s
            FROM traffic_live t JOIN destinations d ON d.ip = t.dest_ip
            WHERE t.ts > :since AND t.ts <= :now AND d.is_local = 0 GROUP BY t.app_id
        )
        SELECT a.id, a.exe_name, a.description, today.down, today.up,
               COALESCE(speed.down_s, 0) AS down_s, COALESCE(speed.up_s, 0) AS up_s
        FROM today JOIN apps a ON a.id = today.app_id
        LEFT JOIN speed ON speed.app_id = today.app_id
        ORDER BY down_s + up_s DESC, today.down + today.up DESC LIMIT :limit
        """,
        {"day": day_start(now), "win": SPEED_WINDOW, "now": int(now),
         "since": int(now) - SPEED_WINDOW, "limit": limit}).fetchall()


def active_connections(conn, now, limit=10, window=60):
    """Connections that moved data in the last minute, fastest first.

    The speed columns cover only the last few seconds, so a quiet connection
    stays listed with speed 0 instead of flickering in and out.
    """
    return conn.execute(
        """
        SELECT a.exe_name, t.dest_ip, t.remote_port, t.protocol, d.domain, d.country,
               d.asn_org, d.is_local,
               SUM(t.bytes_down * (t.ts > :fast)) / :win AS down_s,
               SUM(t.bytes_up   * (t.ts > :fast)) / :win AS up_s
        FROM traffic_live t JOIN apps a ON a.id = t.app_id
        JOIN destinations d ON d.ip = t.dest_ip
        WHERE t.ts > :since AND t.ts <= :now
        GROUP BY t.app_id, t.dest_ip, t.remote_port, t.protocol
        ORDER BY SUM((t.bytes_down + t.bytes_up) * (t.ts > :fast)) DESC,
                 SUM(t.bytes_down + t.bytes_up) DESC, t.dest_ip LIMIT :limit
        """,
        {"win": SPEED_WINDOW, "now": int(now), "since": int(now) - window,
         "fast": int(now) - SPEED_WINDOW, "limit": limit}).fetchall()


def top_apps(conn, now, limit=5):
    """Apps that used the most internet data today."""
    return conn.execute(
        """
        SELECT a.exe_name, SUM(t.bytes_down) AS down, SUM(t.bytes_up) AS up
        FROM traffic_daily t JOIN apps a ON a.id = t.app_id
        JOIN destinations d ON d.ip = t.dest_ip
        WHERE t.ts = ? AND d.is_local = 0
        GROUP BY t.app_id ORDER BY SUM(t.bytes_down + t.bytes_up) DESC LIMIT ?
        """, (day_start(now), limit)).fetchall()


def speed_history(conn, now, seconds=60):
    """Internet speed for each of the last N seconds: ([down...], [up...]).

    Every point is the average of the last few seconds, so the final point is
    the same number as the "Download now" card.
    """
    start = int(now) - seconds - SPEED_WINDOW + 1
    raw = {r["ts"]: (r["down"], r["up"]) for r in conn.execute(
        """
        SELECT t.ts, SUM(t.bytes_down) AS down, SUM(t.bytes_up) AS up
        FROM traffic_live t JOIN destinations d ON d.ip = t.dest_ip
        WHERE t.ts >= ? AND t.ts <= ? AND d.is_local = 0 GROUP BY t.ts
        """, (start, int(now)))}
    result = [], []
    for ts in range(int(now) - seconds + 1, int(now) + 1):
        points = [raw.get(ts - i, (0, 0)) for i in range(SPEED_WINDOW)]
        for side in (0, 1):
            result[side].append(sum(p[side] for p in points) / SPEED_WINDOW)
    return result


def cycle_bounds(now, start_day: int) -> tuple[int, int, int]:
    """(start, end, days left) of the billing cycle, as local midnights."""
    today = datetime.fromtimestamp(now).date()

    def starts(year, month):
        # A cycle starting on the 31st starts on the last day of short months.
        month0 = year * 12 + month - 1
        year, month = month0 // 12, month0 % 12 + 1
        return date(year, month, min(start_day, calendar.monthrange(year, month)[1]))

    start = starts(today.year, today.month)
    if today < start:
        start = starts(today.year, today.month - 1)
        end = starts(today.year, today.month)
    else:
        end = starts(today.year, today.month + 1)

    def midnight(d):
        return int(datetime(d.year, d.month, d.day).timestamp())
    return midnight(start), midnight(end), (end - today).days


def plan_usage(conn, start, end) -> int:
    """Internet bytes in a period, on networks that count toward the data plan."""
    return sum(total for _, total in reports.plan_hours(conn, start, end))

def today_alerts(conn, now, limit=3):
    return conn.execute("SELECT kind, message FROM alerts_log WHERE ts >= ? "
                        "ORDER BY ts DESC, id DESC LIMIT ?", (day_start(now), limit)).fetchall()


def today_totals(conn, now):
    """Today's bytes, split into internet and local-network traffic."""
    return conn.execute(
        """
        SELECT COALESCE(SUM(t.bytes_down * (1 - d.is_local)), 0) AS down,
               COALESCE(SUM(t.bytes_up   * (1 - d.is_local)), 0) AS up,
               COALESCE(SUM((t.bytes_down + t.bytes_up) * d.is_local), 0) AS local
        FROM traffic_daily t JOIN destinations d ON d.ip = t.dest_ip WHERE t.ts = ?
        """, (day_start(now),)).fetchone()


def today_peaks(conn, now):
    row = conn.execute("SELECT peak_down, peak_up FROM daily_peaks WHERE ts = ?",
                       (day_start(now),)).fetchone()
    return (row["peak_down"], row["peak_up"]) if row else (0, 0)
