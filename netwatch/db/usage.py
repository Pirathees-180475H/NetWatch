"""Read-only questions behind the Apps and Destinations screens.

A period is (start, end): local midnights, the end not included. All totals are
internet traffic only; your home network is left out.
"""
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from netwatch import domains
from netwatch.db.models import day_start

DAY = 86400
PROTOCOL_NAMES = {("UDP", 443): "QUIC"}


def midnight(d: date) -> int:
    return int(datetime(d.year, d.month, d.day).timestamp())


# --- apps -------------------------------------------------------------------

def apps(conn, start, end):
    """Every app that used the internet in the period."""
    return conn.execute(
        """
        SELECT a.id, a.exe_name, a.path, a.description, a.first_seen,
               SUM(t.bytes_down) AS down, SUM(t.bytes_up) AS up,
               COUNT(DISTINCT COALESCE(d.domain, t.dest_ip)) AS hosts,
               -- Minutes are more precise, but old ones have been deleted.
               COALESCE((SELECT MAX(m.ts) FROM traffic_minute m WHERE m.app_id = a.id),
                        MAX(t.ts)) AS last_active
        FROM traffic_daily t JOIN apps a ON a.id = t.app_id
        JOIN destinations d ON d.ip = t.dest_ip
        WHERE t.ts >= ? AND t.ts < ? AND d.is_local = 0
        GROUP BY t.app_id
        """, (start, end)).fetchall()


def monitoring_since(conn) -> int:
    """When NetWatch saw its very first app."""
    return conn.execute("SELECT COALESCE(MIN(first_seen), 0) FROM apps").fetchone()[0]


def is_new_app(first_seen, monitoring_start, now) -> bool:
    """First seen in the last 24 hours. On NetWatch's own first day nothing is
    marked, because then every app would be "new"."""
    return first_seen > now - DAY and first_seen > monitoring_start + DAY


def app_days(conn, app_id, now, days=14) -> list[tuple[date, int]]:
    """Total bytes for each of the last N days, oldest first."""
    today = datetime.fromtimestamp(now).date()
    first = today - timedelta(days=days - 1)
    totals = {r["ts"]: r["total"] for r in conn.execute(
        """
        SELECT t.ts, SUM(t.bytes_down + t.bytes_up) AS total
        FROM traffic_daily t JOIN destinations d ON d.ip = t.dest_ip
        WHERE t.app_id = ? AND t.ts >= ? AND d.is_local = 0 GROUP BY t.ts
        """, (app_id, midnight(first)))}
    return [(d, totals.get(midnight(d), 0))
            for d in (first + timedelta(days=i) for i in range(days))]


def app_sites(conn, app_id, start, end, top=3) -> list[tuple[str, int]]:
    """The app's biggest sites; the rest is added up as "Other (n hosts)"."""
    totals, hosts = Counter(), defaultdict(set)
    for r in conn.execute(
            """
            SELECT t.dest_ip, d.domain, SUM(t.bytes_down + t.bytes_up) AS total
            FROM traffic_daily t JOIN destinations d ON d.ip = t.dest_ip
            WHERE t.app_id = ? AND t.ts >= ? AND t.ts < ? AND d.is_local = 0
            GROUP BY t.dest_ip
            """, (app_id, start, end)):
        name = domains.site(r["domain"]) if r["domain"] else domains.unnamed_group(r["dest_ip"])
        totals[name] += r["total"]
        hosts[name].add(r["domain"] or r["dest_ip"])
    ranked = totals.most_common()
    result = ranked[:top]
    if len(ranked) > top:
        count = sum(len(hosts[name]) for name, _ in ranked[top:])
        result.append((f"Other ({count} host{'' if count == 1 else 's'})",
                       sum(total for _, total in ranked[top:])))
    return result


def app_limit(conn, app_id):
    return conn.execute("SELECT limit_bytes, period FROM app_limits WHERE app_id = ?",
                        (app_id,)).fetchone()


def recent_bytes(conn, app_id, since) -> int:
    """Internet bytes of an app in the last few seconds."""
    return conn.execute(
        "SELECT COALESCE(SUM(t.bytes_down + t.bytes_up), 0) FROM traffic_live t "
        "JOIN destinations d ON d.ip = t.dest_ip "
        "WHERE t.app_id = ? AND t.ts > ? AND d.is_local = 0", (app_id, int(since))).fetchone()[0]


# --- destinations -----------------------------------------------------------

@dataclass
class Destination:
    """One row of the Destinations table, for any way of grouping."""
    key: str
    named: bool = True
    down: int = 0
    up: int = 0
    apps: Counter = field(default_factory=Counter)
    providers: Counter = field(default_factory=Counter)
    countries: Counter = field(default_factory=Counter)
    ips: Counter = field(default_factory=Counter)
    names: set = field(default_factory=set)

    @property
    def total(self) -> int:
        return self.down + self.up

    @property
    def provider(self) -> str | None:
        return self.providers.most_common(1)[0][0] if self.providers else None

    @property
    def country(self) -> str | None:
        return self.countries.most_common(1)[0][0] if self.countries else None

    @property
    def used_by(self) -> str:
        names = [name for name, _ in self.apps.most_common()]
        return ", ".join(names) if len(names) <= 2 else f"{len(names)} apps"


def destination_rows(conn, start, end):
    """Bytes per app and IP address: the raw material for every grouping."""
    return conn.execute(
        """
        SELECT t.dest_ip, a.exe_name, d.domain, d.country, d.asn_org,
               SUM(t.bytes_down) AS down, SUM(t.bytes_up) AS up
        FROM traffic_daily t JOIN apps a ON a.id = t.app_id
        JOIN destinations d ON d.ip = t.dest_ip
        WHERE t.ts >= ? AND t.ts < ? AND d.is_local = 0
        GROUP BY t.dest_ip, t.app_id
        """, (start, end)).fetchall()


def group_destinations(rows, by: str) -> list[Destination]:
    """by is "domain", "ip", "country" (ISO code) or "provider". Biggest first."""
    groups: dict[tuple, Destination] = {}
    for r in rows:
        if by == "domain":
            named = bool(r["domain"])
            key = domains.site(r["domain"]) if named else domains.unnamed_group(r["dest_ip"])
        elif by == "ip":
            named = r["dest_ip"] != "0.0.0.0"
            key = r["dest_ip"] if named else domains.UNKNOWN
        else:
            value = r["country"] if by == "country" else r["asn_org"]
            key, named = value or "Unknown", bool(value)
        g = groups.setdefault((key, named), Destination(key, named))
        total = r["down"] + r["up"]
        g.down += r["down"]
        g.up += r["up"]
        g.apps[r["exe_name"]] += total
        g.ips[r["dest_ip"]] += total
        if r["asn_org"]:
            g.providers[r["asn_org"]] += total
        if r["country"]:
            g.countries[r["country"]] += total
        if r["domain"]:
            g.names.add(r["domain"])
    return sorted(groups.values(), key=lambda g: (-g.total, g.key))


def protocol_shares(conn, ips, start, end) -> list[tuple[str, float]]:
    """[("QUIC", 0.82), ("TCP 443", 0.18)] for a set of addresses."""
    totals = Counter()
    for r in conn.execute(
            """
            SELECT protocol, remote_port, SUM(bytes_down + bytes_up) AS total
            FROM traffic_daily
            WHERE dest_ip IN (SELECT value FROM json_each(?)) AND ts >= ? AND ts < ?
            GROUP BY protocol, remote_port
            """, (json.dumps(list(ips)), start, end)):
        port = r["remote_port"]
        name = PROTOCOL_NAMES.get((r["protocol"], port)) or (
            f"{r['protocol']} {port}" if port else f"{r['protocol']} other")
        totals[name] += r["total"]
    everything = sum(totals.values())
    return [(name, total / everything) for name, total in totals.most_common()] if everything else []


def peak_hour(conn, ips, start, end) -> int | None:
    """First hour (0-23) of the busiest two hours of the day, in local time."""
    hours = [0] * 24
    for r in conn.execute(
            """
            SELECT ts, SUM(bytes_down + bytes_up) AS total FROM traffic_hourly
            WHERE dest_ip IN (SELECT value FROM json_each(?)) AND ts >= ? AND ts < ?
            GROUP BY ts
            """, (json.dumps(list(ips)), start, end)):
        hours[datetime.fromtimestamp(r["ts"]).hour] += r["total"]
    if not any(hours):
        return None
    return max(range(24), key=lambda h: (hours[h] + hours[(h + 1) % 24], hours[h]))


# --- periods ----------------------------------------------------------------

def period(kind: str, now: float, cycle: tuple[int, int], custom=None) -> tuple[int, int]:
    """(start, end) for "today", "week", "cycle" or "custom" (two dates)."""
    today = datetime.fromtimestamp(now).date()
    tomorrow = midnight(today + timedelta(days=1))
    if kind == "today":
        return day_start(now), tomorrow
    if kind == "week":
        return midnight(today - timedelta(days=6)), tomorrow
    if kind == "custom" and custom:
        return midnight(custom[0]), midnight(custom[1] + timedelta(days=1))
    return cycle
