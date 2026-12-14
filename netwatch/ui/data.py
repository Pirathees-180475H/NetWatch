"""Reads everything the dashboard shows from the database.

The dashboard never captures anything itself. The only thing it writes is
settings, such as "capture_paused".
"""
import logging
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

from netwatch import paths
from netwatch.db import models, queries, reports, usage

log = logging.getLogger(__name__)

ALIVE_SECONDS = 6       # the collector reports in every second
PLAN_SECONDS = 10       # adding up the whole billing cycle can wait a little


@dataclass
class Snapshot:
    """One moment of data. The default values are "nothing known yet"."""
    has_database: bool = False
    collector_alive: bool = False
    settings: dict = field(default_factory=lambda: dict(models.DEFAULT_SETTINGS))
    down_history: list = field(default_factory=lambda: [0.0] * 60)
    up_history: list = field(default_factory=lambda: [0.0] * 60)
    peaks: tuple = (0, 0)
    today_down: int = 0
    today_up: int = 0
    cycle_used: int = 0
    cycle_days_left: int = 0
    peak_used: int = 0              # outside the off-peak hours
    apps: list = field(default_factory=list)
    connections: list = field(default_factory=list)
    alerts: list = field(default_factory=list)

    @property
    def paused(self) -> bool:
        return self.settings["capture_paused"] == "1"

    @property
    def units(self) -> str:
        return self.settings["units"]

    @property
    def speed(self) -> tuple[float, float]:
        return self.down_history[-1], self.up_history[-1]


class DataSource:
    def __init__(self):
        self._conn: sqlite3.Connection | None = None
        self._plan = (0, 0, 0)          # (bytes used, days left, peak bytes)
        self._plan_key = None
        self._plan_expires = 0.0

    def _connection(self) -> sqlite3.Connection | None:
        if self._conn is None and paths.db_path().exists():
            # mode=rw opens an existing file but never creates one: creating
            # the database, with the right permissions, is the collector's job.
            uri = paths.db_path().as_uri() + "?mode=rw"
            self._conn = sqlite3.connect(uri, uri=True, timeout=1)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def snapshot(self, full: bool = True) -> Snapshot:
        """Read the current data. full=False reads only what the tray needs."""
        try:
            conn = self._connection()
            return self._read(conn, full) if conn else Snapshot()
        except sqlite3.Error as exc:
            log.warning("Could not read the database: %s", exc)
            self.close()
            return Snapshot()

    def _read(self, conn, full) -> Snapshot:
        s = Snapshot(has_database=True, settings=models.get_settings(conn))
        now = time.time()
        heartbeat = int(s.settings.get("status.heartbeat") or 0)
        s.collector_alive = now - heartbeat < ALIVE_SECONDS
        if s.collector_alive:
            now = heartbeat     # newest complete second; our own clock is ahead of it
        s.down_history, s.up_history = queries.speed_history(conn, now)
        if not full:
            return s
        s.peaks = queries.today_peaks(conn, now)
        totals = queries.today_totals(conn, now)
        s.today_down, s.today_up = totals["down"], totals["up"]
        s.cycle_used, s.cycle_days_left, s.peak_used = self._plan_usage(conn, now, s.settings)
        s.apps = queries.top_apps(conn, now, 5)
        s.connections = queries.active_connections(conn, now, limit=500)
        s.alerts = queries.today_alerts(conn, now)
        return s

    def _plan_usage(self, conn, now, settings) -> tuple[int, int, int]:
        day = cycle_day(settings)
        if self._plan_key != day or time.monotonic() >= self._plan_expires:
            start, end, days_left = queries.cycle_bounds(now, day)
            hours = reports.plan_hours(conn, start, end)
            off_peak = reports.parse_hours(settings["offpeak_hours"])
            self._plan = (sum(total for _, total in hours), days_left,
                          reports.peak_bytes(hours, off_peak) if off_peak else 0)
            self._plan_key, self._plan_expires = day, time.monotonic() + PLAN_SECONDS
        return self._plan

    def ask(self, question, *args, default=None):
        """Run a query function from netwatch.db; "default" if there is no data yet."""
        try:
            conn = self._connection()
            return question(conn, *args) if conn else default
        except sqlite3.Error as exc:
            log.warning("Could not read the database: %s", exc)
            self.close()
            return default

    @staticmethod
    def period(kind: str, settings: dict, custom=None) -> tuple[int, int]:
        """(start, end) of a period chosen on screen."""
        now = time.time()
        cycle = queries.cycle_bounds(now, cycle_day(settings))[:2]
        return usage.period(kind, now, cycle, custom)

    @contextmanager
    def reading(self):
        """The connection itself. Unlike ask(), errors reach the caller."""
        conn = self._connection()
        if conn is None:
            raise RuntimeError("There is no data yet. Start the collector first.")
        yield conn

    def change(self, action, *args) -> bool:
        """Run a writing function from netwatch.db.models. False if it failed."""
        try:
            conn = self._connection()
            if conn is None:
                return False
            with conn:
                action(conn, *args)
            return True
        except sqlite3.Error as exc:
            log.warning("Could not save (%s): %s", action.__name__, exc)
            return False

    def save_settings(self, values: dict, networks: dict[int, bool] | None = None) -> bool:
        """networks: {id: counts toward the data plan}. Saves all of it or nothing."""
        def write(conn):
            models.set_settings(conn, values)
            for network_id, counts in (networks or {}).items():
                models.set_network_counts(conn, network_id, counts)
        self._plan_expires = 0.0        # the data plan may have changed
        return self.change(write)

    def save_setting(self, key: str, value) -> bool:
        return self.save_settings({key: value})


def cycle_day(settings) -> int:
    try:
        return min(31, max(1, int(settings["cycle_start_day"])))
    except ValueError:
        return 1


def plan_cap_bytes(settings) -> float:
    """The data cap in bytes; 0 means no cap."""
    try:
        return max(0.0, float(settings["plan_cap_gb"])) * 1e9
    except ValueError:
        return 0.0
