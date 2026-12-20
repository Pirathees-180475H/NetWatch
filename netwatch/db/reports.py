"""Read-only questions behind the Reports screen, the data plan and the alerts.

Everything here reads usage_hourly: internet bytes per hour, app and network.
It has no destinations, so it stays small and fast, and it is kept forever.
"""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from netwatch.db.models import day_start

HOUR = 3600
DAY = 86400


@dataclass(frozen=True)
class Filters:
    start: int
    end: int                        # not included
    app: str | None = None          # exe name; None = all
    network_id: int | None = None
    direction: str = "both"         # or "down", "up"


@dataclass
class Bucket:
    """One bar of the main chart."""
    start: datetime
    down: int = 0
    up: int = 0

    @property
    def total(self) -> int:
        return self.down + self.up


def _where(f: Filters) -> tuple[str, list]:
    sql, values = "u.ts >= ? AND u.ts < ?", [f.start, f.end]
    if f.app is not None:
        sql += " AND u.app_id IN (SELECT id FROM apps WHERE exe_name = ?)"
        values.append(f.app)
    if f.network_id is not None:
        sql += " AND u.network_id = ?"
        values.append(f.network_id)
    return sql, values


def _bytes(f: Filters) -> tuple[str, str]:
    """The SQL for download and upload; the side you filtered out becomes 0."""
    return ("0" if f.direction == "up" else "SUM(u.bytes_down)",
            "0" if f.direction == "down" else "SUM(u.bytes_up)")


def hourly(conn, f: Filters) -> list[tuple[int, int, int]]:
    """(hour, down, up) for every hour with traffic."""
    where, values = _where(f)
    down, up = _bytes(f)
    return [tuple(r) for r in conn.execute(
        f"SELECT u.ts, {down}, {up} FROM usage_hourly u WHERE {where} "
        "GROUP BY u.ts ORDER BY u.ts", values)]


def app_totals(conn, f: Filters) -> list[tuple[str, int, int]]:
    """(app, down, up), biggest first."""
    where, values = _where(f)
    down, up = _bytes(f)
    rows = [(r[0], r[1], r[2]) for r in conn.execute(
        f"SELECT a.exe_name, {down}, {up} FROM usage_hourly u JOIN apps a ON a.id = u.app_id "
        f"WHERE {where} GROUP BY a.exe_name", values)]
    return sorted((r for r in rows if r[1] + r[2]), key=lambda r: (-(r[1] + r[2]), r[0]))


def details(conn, f: Filters) -> list[tuple[int, str, str, int, int]]:
    """(hour, app, network, down, up): the finest level, for the CSV file."""
    where, values = _where(f)
    down, up = _bytes(f)
    return [tuple(r) for r in conn.execute(
        f"""
        SELECT u.ts, a.exe_name, n.name, {down}, {up} FROM usage_hourly u
        JOIN apps a ON a.id = u.app_id JOIN networks n ON n.id = u.network_id
        WHERE {where} GROUP BY u.ts, a.exe_name, u.network_id ORDER BY u.ts, a.exe_name
        """, values)]


def first_hour(conn) -> int | None:
    """The first hour with any recorded usage."""
    return conn.execute("SELECT MIN(ts) FROM usage_hourly").fetchone()[0]


# --- grouping ---------------------------------------------------------------

def bucket_start(when: datetime, group: str) -> datetime:
    if group == "hour":
        return when.replace(minute=0, second=0, microsecond=0)
    day = when.replace(hour=0, minute=0, second=0, microsecond=0)
    if group == "week":
        return day - timedelta(days=day.weekday())      # Monday
    return day.replace(day=1) if group == "month" else day


def next_bucket(start: datetime, group: str) -> datetime:
    if group == "month":
        return (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start + {"hour": timedelta(hours=1), "day": timedelta(days=1),
                    "week": timedelta(days=7)}[group]


def buckets(rows, group: str, start: int, end: int) -> list[Bucket]:
    """Adds hours up to days, weeks or months. Empty ones are included."""
    found: dict[datetime, Bucket] = {}
    at, last = bucket_start(datetime.fromtimestamp(start), group), datetime.fromtimestamp(end)
    while at < last:
        found[at] = Bucket(at)
        at = next_bucket(at, group)
    for ts, down, up in rows:
        b = found.get(bucket_start(datetime.fromtimestamp(ts), group))
        if b:
            b.down += down
            b.up += up
    return list(found.values())


def by_hour_of_day(rows) -> list[int]:
    hours = [0] * 24
    for ts, down, up in rows:
        hours[datetime.fromtimestamp(ts).hour] += down + up
    return hours


# --- data plan --------------------------------------------------------------

def parse_hours(text: str) -> tuple[int, int] | None:
    """"00:00 – 08:00" -> (0, 8). Whole hours only; None if it makes no sense."""
    m = re.fullmatch(r"\s*(\d{1,2})(?::00)?\s*(?:-|–|—|to)\s*(\d{1,2})(?::00)?\s*", text)
    if not m:
        return None
    first, last = int(m[1]), int(m[2]) % 24
    return (first, last) if first < 24 and int(m[2]) <= 24 and first != last else None


def is_off_peak(hour: int, hours: tuple[int, int]) -> bool:
    first, last = hours
    return first <= hour < last if first < last else hour >= first or hour < last


def plan_hours(conn, start, end) -> list[tuple[int, int]]:
    """(hour, bytes) on the networks that count toward the data plan."""
    return [tuple(r) for r in conn.execute(
        """
        SELECT u.ts, SUM(u.bytes_down + u.bytes_up) FROM usage_hourly u
        JOIN networks n ON n.id = u.network_id
        WHERE u.ts >= ? AND u.ts < ? AND n.counts = 1 GROUP BY u.ts
        """, (start, end))]


def peak_bytes(hours: list[tuple[int, int]], off_peak: tuple[int, int]) -> int:
    return sum(total for ts, total in hours
               if not is_off_peak(datetime.fromtimestamp(ts).hour, off_peak))


def projection(used: int, now: float, start: int, end: int, first: int | None) -> float | None:
    """Expected bytes for the whole cycle if usage goes on at the same pace.

    None while there is less than one day to go by. NetWatch may have been
    installed halfway through a cycle, so the pace counts from its first data.
    """
    since = max(start, first) if first else now
    elapsed = now - since
    if elapsed < DAY:
        return None
    return used + used / elapsed * max(0, end - now)


def days_with_data(start: int, end: int, first: int | None, now: float) -> int:
    """Days to divide by for an average: not before the first data, not the future."""
    if first is None:
        return 1
    begin = day_start(max(start, first))
    return max(1, round((min(end, day_start(now) + DAY) - begin) / DAY))


# --- lists ------------------------------------------------------------------

def networks(conn):
    """Every network, the most recently used first."""
    return conn.execute(
        """
        SELECT n.id, n.name, n.type, n.counts, MAX(u.ts) AS last_used,
               COALESCE(SUM(u.bytes_down + u.bytes_up), 0) AS total
        FROM networks n LEFT JOIN usage_hourly u ON u.network_id = n.id
        GROUP BY n.id ORDER BY last_used DESC, n.name
        """).fetchall()


def app_names(conn) -> list[str]:
    """Every app with internet use, for the App filter."""
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT exe_name FROM apps WHERE id IN (SELECT app_id FROM usage_hourly) "
        "ORDER BY exe_name COLLATE NOCASE")]
