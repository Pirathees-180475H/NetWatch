"""Database connection, record types, settings and all WRITE operations.

Read-only questions ("what did each app use today?") are in queries.py.
"""
import json
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from netwatch import paths

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
LIVE_SECONDS = 300          # how long raw per-second records are kept
HOURLY_DAYS = 400           # hourly rows are kept a little over a year
EPHEMERAL_PORT = 49152      # ports from here up are random, not a service

DEFAULT_SETTINGS = {
    "retention_days": "30",
    "lookup_domains": "1",
    "lookup_geo": "1",
    "geoip_country_path": "",   # empty = <data folder>\geoip\GeoLite2-Country.mmdb
    "geoip_asn_path": "",       # empty = <data folder>\geoip\GeoLite2-ASN.mmdb
    "capture_paused": "0",
    "collector_stop": "0",      # the dashboard sets 1 to ask the collector to end
    "plan_cap_gb": "",          # empty = no data cap
    "cycle_start_day": "1",     # day of the month the billing cycle starts
    "units": "MB/s",            # or "Mbps"
    "plan_offpeak": "0",        # 1 = separate peak and off-peak data
    "plan_peak_gb": "",
    "offpeak_hours": "00:00 – 08:00",
    "tray_speed": "1",
    "alert_plan": "1",
    "alert_upload": "1",
    "alert_upload_mb": "250",
    "alert_new_app": "1",
    "alert_idle": "0",
    "alert_toast": "1",         # show alerts as Windows notifications
    "clear_data": "0",          # the dashboard sets 1 to ask for "Clear all data"
    "schedule_every": "week",   # "off", "day", "week" or "month"
    "schedule_weekday": "0",    # 0 = Monday
    "schedule_time": "09:00",
    "schedule_format": "pdf",   # "pdf", "xlsx" or "csv"
    "schedule_folder": "",      # empty = Documents\NetWatch
    "schedule_last": "",        # time of the last report that was due
}


@dataclass(slots=True)
class Flow:
    """Traffic of one process with one remote endpoint since the last tick."""
    pid: int
    protocol: str       # 'TCP' or 'UDP'
    remote_ip: str
    remote_port: int
    down: int
    up: int


@dataclass(slots=True)
class TrafficRow:
    """A Flow after the PID and network were turned into database ids."""
    ts: int
    pid: int
    app_id: int
    dest_ip: str
    network_id: int
    protocol: str
    remote_port: int
    down: int
    up: int


# --- time buckets -----------------------------------------------------------

def minute_start(ts: float) -> int:
    return int(ts) // 60 * 60


def hour_start(ts: float) -> int:
    """Start of the LOCAL hour (matters in zones such as UTC+5:30)."""
    offset = time.localtime(ts).tm_gmtoff
    return (int(ts) + offset) // 3600 * 3600 - offset


def day_start(ts: float) -> int:
    """Local midnight. Going through datetime keeps it right on DST days."""
    d = datetime.fromtimestamp(ts)
    return int(datetime(d.year, d.month, d.day).timestamp())


# --- connections ------------------------------------------------------------

def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open the database, creating tables and default settings if needed."""
    if path is None:
        paths.ensure_data_dir()
        path = paths.db_path()
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    # WAL lets the dashboard read while the collector writes.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    old = _has_table(conn, "traffic_hourly") and not _has_table(conn, "usage_hourly")
    conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
    with conn:
        if old:     # a database from before phase 4: add up what is there
            _fill_usage(conn)
        if "key" not in [r["name"] for r in conn.execute("PRAGMA table_info(alerts_log)")]:
            conn.execute("ALTER TABLE alerts_log ADD COLUMN key TEXT")
        # Rows without a key may repeat: NULLs never count as equal.
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_alerts_key ON alerts_log (key)")
        conn.executemany("INSERT OR IGNORE INTO settings VALUES (?, ?)",
                         DEFAULT_SETTINGS.items())
    return conn


def _has_table(conn, name) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                             (name,)).fetchone())


def _fill_usage(conn) -> None:
    conn.execute(
        """
        INSERT INTO usage_hourly
        SELECT t.ts, t.app_id, t.network_id, SUM(t.bytes_down), SUM(t.bytes_up)
        FROM traffic_hourly t JOIN destinations d ON d.ip = t.dest_ip
        WHERE d.is_local = 0 GROUP BY t.ts, t.app_id, t.network_id
        """)


# --- settings ---------------------------------------------------------------

def get_settings(conn) -> dict[str, str]:
    return {**DEFAULT_SETTINGS,
            **{r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}}


def set_settings(conn, values: dict) -> None:
    """Does not commit: wrap it in "with conn:" like the other writers."""
    conn.executemany(
        "INSERT INTO settings VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        [(k, "" if v is None else str(v)) for k, v in values.items()])


# --- apps, networks, destinations -------------------------------------------

def upsert_app(conn, identity, exe_name, path, description, now) -> int:
    row = conn.execute(
        "INSERT INTO apps (identity, exe_name, path, description, first_seen) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (identity) DO UPDATE SET "
        "path = COALESCE(excluded.path, path), "
        "description = COALESCE(excluded.description, description) RETURNING id",
        (identity, exe_name, path, description, int(now))).fetchone()
    return row["id"]


def upsert_network(conn, name, kind) -> int:
    conn.execute("INSERT OR IGNORE INTO networks (name, type) VALUES (?, ?)", (name, kind))
    return conn.execute("SELECT id FROM networks WHERE name = ? AND type = ?",
                        (name, kind)).fetchone()["id"]


def add_destination(conn, ip, is_local) -> None:
    conn.execute("INSERT OR IGNORE INTO destinations (ip, is_local) VALUES (?, ?)",
                 (ip, int(is_local)))


def set_domain(conn, ip, domain, source) -> None:
    """Save a name. A reverse-DNS guess never replaces a real DNS name."""
    conn.execute(
        "UPDATE destinations SET domain = ?, domain_source = ? WHERE ip = ? "
        "AND (domain IS NULL OR (domain_source = 'rdns' AND ? = 'dns'))",
        (domain, source, ip, source))


def set_geo(conn, ip, country, asn_org) -> None:
    conn.execute(
        "UPDATE destinations SET country = COALESCE(?, country), "
        "asn_org = COALESCE(?, asn_org) WHERE ip = ?", (country, asn_org, ip))


# --- traffic ----------------------------------------------------------------

def write_traffic(conn, rows: list[TrafficRow]) -> None:
    """Store one batch: raw records, plus running minute/hour/day totals.

    Updating every level at once means the totals always agree with each other
    and nothing is lost if the PC loses power between roll-ups.
    """
    if not rows:
        return
    conn.executemany(
        "INSERT INTO traffic_live VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(r.ts, r.pid, r.app_id, r.dest_ip, r.network_id, r.protocol,
          r.remote_port, r.down, r.up) for r in rows])

    for table, bucket in (("traffic_minute", minute_start),
                          ("traffic_hourly", hour_start),
                          ("traffic_daily", day_start)):
        totals: dict[tuple, list[int]] = {}
        starts: dict[int, int] = {}
        for r in rows:
            if r.ts not in starts:
                starts[r.ts] = bucket(r.ts)
            port = r.remote_port
            if table != "traffic_minute" and port >= EPHEMERAL_PORT:
                port = 0    # random ports would only bloat long-term history
            key = (starts[r.ts], r.app_id, r.dest_ip, r.network_id, r.protocol, port)
            total = totals.setdefault(key, [0, 0])
            total[0] += r.down
            total[1] += r.up
        conn.executemany(
            f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT DO UPDATE SET bytes_down = bytes_down + excluded.bytes_down, "
            "bytes_up = bytes_up + excluded.bytes_up",
            [(*key, *total) for key, total in totals.items()])
    _add_usage(conn, rows)


def _add_usage(conn, rows: list[TrafficRow]) -> None:
    """The same batch per hour and app, leaving out the home network."""
    ips = json.dumps(sorted({r.dest_ip for r in rows}))
    local = {r["ip"] for r in conn.execute(
        "SELECT ip FROM destinations WHERE is_local = 1 "
        "AND ip IN (SELECT value FROM json_each(?))", (ips,))}
    totals: dict[tuple, list[int]] = {}
    for r in rows:
        if r.dest_ip not in local:
            total = totals.setdefault((hour_start(r.ts), r.app_id, r.network_id), [0, 0])
            total[0] += r.down
            total[1] += r.up
    add_usage(conn, [(*key, *total) for key, total in totals.items()])


def add_usage(conn, rows) -> None:
    """rows: (hour, app id, network id, down, up)"""
    conn.executemany(
        "INSERT INTO usage_hourly VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT DO UPDATE SET bytes_down = bytes_down + excluded.bytes_down, "
        "bytes_up = bytes_up + excluded.bytes_up", rows)


def update_peak(conn, ts, down_per_s, up_per_s) -> None:
    conn.execute(
        "INSERT INTO daily_peaks VALUES (?, ?, ?) ON CONFLICT (ts) DO UPDATE SET "
        "peak_down = MAX(peak_down, excluded.peak_down), "
        "peak_up = MAX(peak_up, excluded.peak_up)",
        (day_start(ts), int(down_per_s), int(up_per_s)))


def trim_live(conn, now) -> None:
    conn.execute("DELETE FROM traffic_live WHERE ts < ?", (int(now) - LIVE_SECONDS,))


def apply_retention(conn, now, retention_days: int) -> None:
    """Delete old detail. Daily totals are never deleted."""
    conn.execute("DELETE FROM traffic_minute WHERE ts < ?",
                 (int(now) - retention_days * 86400,))
    conn.execute("DELETE FROM traffic_hourly WHERE ts < ?",
                 (int(now) - HOURLY_DAYS * 86400,))


# --- alerts and limits ------------------------------------------------------

def add_alert(conn, now, kind, message, key=None, app_id=None) -> bool:
    """False if an alert with this key was already given."""
    return conn.execute(
        "INSERT OR IGNORE INTO alerts_log (ts, kind, app_id, message, key) "
        "VALUES (?, ?, ?, ?, ?)", (int(now), kind, app_id, message, key)).rowcount > 0


def set_app_limit(conn, app_id, limit_bytes: int, period: str) -> None:
    """A limit of 0 removes it."""
    conn.execute("DELETE FROM app_limits WHERE app_id = ?", (app_id,))
    if limit_bytes > 0:
        conn.execute("INSERT INTO app_limits VALUES (?, ?, ?)", (app_id, limit_bytes, period))


def set_network_counts(conn, network_id, counts: bool) -> None:
    conn.execute("UPDATE networks SET counts = ? WHERE id = ?", (int(counts), network_id))


def clear_all_data(conn) -> None:
    """Delete everything recorded. Settings and the list of networks stay."""
    for table in ("traffic_live", "traffic_minute", "traffic_hourly", "traffic_daily",
                  "usage_hourly", "daily_peaks", "alerts_log", "app_limits",
                  "destinations", "apps"):
        conn.execute(f"DELETE FROM {table}")
    set_settings(conn, {"clear_data": 0})
