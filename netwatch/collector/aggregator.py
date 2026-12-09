"""The collector's main loop: capture -> identify -> save, once per second."""
import ipaddress
import logging
import os
import sqlite3
import time

import win32api

from netwatch.alerts.rules import AlertRules
from netwatch.collector.etw_capture import CaptureError, EtwCapture
from netwatch.collector.fallback_capture import UNKNOWN_IP, FallbackCapture
from netwatch.collector.geo import GeoLookup
from netwatch.collector.network import active_network
from netwatch.collector.process_info import ProcessTable
from netwatch.collector.resolver import Resolver
from netwatch.db import models
from netwatch.db.models import Flow, TrafficRow

log = logging.getLogger(__name__)

TICK_SECONDS = 1
SLOW_TICK_SECONDS = 5           # settings, network name, capture health
ALERT_SECONDS = 15
MAINTENANCE_SECONDS = 600       # clean-up of old rows
MAX_WAITING_TICKS = 600         # cap if the database stays locked


def is_local_ip(ip: str) -> bool:
    """True for addresses on your own network, which do not use internet data."""
    if ip == UNKNOWN_IP:
        return False            # fallback traffic with no known destination
    a = ipaddress.ip_address(ip)
    return a.is_private or a.is_link_local or a.is_multicast or a.is_unspecified


def idle_seconds() -> float:
    """How long nobody has touched the mouse or keyboard."""
    try:
        return ((win32api.GetTickCount() - win32api.GetLastInputInfo()) & 0xFFFFFFFF) / 1000
    except win32api.error:
        return 0.0


class Collector:
    def __init__(self, conn: sqlite3.Connection, capture=None):
        self.conn = conn
        self.capture = capture          # tests pass in a fake one
        self.capture_error = ""
        self.stop_requested = False     # set when the dashboard asks us to end
        self.processes = ProcessTable()
        self.resolver = Resolver()
        self.geo = GeoLookup()
        self.settings = models.get_settings(conn)
        self._app_ids: dict[str, int] = {}
        self._known_ips: set[str] = set()
        self._network = None            # (name, type)
        self._network_id = 0
        self._waiting: list[tuple[float, list[Flow]]] = []     # not saved yet
        self._last_tick = time.monotonic()
        self._next_slow = self._next_maintenance = self._next_alerts = 0.0
        self._alerts = AlertRules()
        self._compact = False           # shrink the file after "Clear all data"

    # --- life cycle ---------------------------------------------------------

    def start(self) -> None:
        self.geo.configure(self.settings["geoip_country_path"],
                           self.settings["geoip_asn_path"])
        self.resolver.start()
        with self.conn:
            models.set_settings(self.conn, {"status.started": int(time.time()),
                                            "collector_stop": 0})
        if self.capture is None:
            self._start_capture()
        self._last_tick = time.monotonic()

    def _start_capture(self) -> None:
        try:
            capture = EtwCapture()
            capture.start()
            self.capture_error = ""
        except CaptureError as exc:
            log.warning("%s Using estimated per-app numbers instead.", exc)
            self.capture_error = str(exc)
            capture = FallbackCapture()
            capture.start()
        self.capture = capture

    def stop(self) -> None:
        if self.capture:
            try:
                self.tick()             # save the last second
            except Exception:
                log.exception("Could not save the last second of traffic")
            self.capture.stop()
        self.resolver.stop()
        self.geo.close()
        with self.conn:
            models.set_settings(self.conn, {"status.heartbeat": 0})

    def run(self, should_stop, after_tick=None) -> None:
        """Tick once per second until should_stop() returns True."""
        next_tick = time.monotonic() + TICK_SECONDS
        while not should_stop():
            time.sleep(max(0.0, next_tick - time.monotonic()))
            # After sleep/hibernate do not try to catch up on missed ticks.
            next_tick = max(next_tick + TICK_SECONDS, time.monotonic())
            self.tick()
            if after_tick:
                after_tick()

    # --- one tick -----------------------------------------------------------

    def tick(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        clock = time.monotonic()
        elapsed = max(0.5, clock - self._last_tick)
        self._last_tick = clock
        flows = self.capture.drain()
        if flows and self.settings["capture_paused"] != "1":
            self._waiting.append((now, flows))
        try:
            with self.conn:     # one transaction = one disk write
                if clock >= self._next_slow:
                    self._slow_tick()
                    self._next_slow = clock + SLOW_TICK_SECONDS
                if self.settings["capture_paused"] == "1":
                    self._waiting.clear()
                for ts, batch in self._waiting:
                    models.write_traffic(self.conn, self._identify(batch, ts))
                self._save_names()
                self._save_peak(flows, now, elapsed)
                models.trim_live(self.conn, now)
                if clock >= self._next_maintenance:
                    self._maintenance(now)
                    self._next_maintenance = clock + MAINTENANCE_SECONDS
                if clock >= self._next_alerts:
                    self._alerts.check(self.conn, self.settings, now, idle_seconds())
                    self._next_alerts = clock + ALERT_SECONDS
                models.set_settings(self.conn, {"status.heartbeat": int(now)})
        except sqlite3.OperationalError as exc:
            # Usually "database is locked". Everything in this transaction was
            # undone, so keep the traffic and forget ids that were never saved.
            log.warning("Could not save, will retry: %s", exc)
            self._app_ids.clear()
            self._known_ips.clear()
            self._network = None
            self._next_slow = 0.0
            self._waiting = self._waiting[-MAX_WAITING_TICKS:]
        else:
            self._waiting = []
            if self._compact:
                self._compact = False
                self._shrink_file()

    def _shrink_file(self) -> None:
        try:
            self.conn.execute("VACUUM")
        except sqlite3.OperationalError as exc:
            log.warning("Could not shrink the database file: %s", exc)

    def _identify(self, flows: list[Flow], now: float) -> list[TrafficRow]:
        rows = []
        for f in flows:
            self._note_destination(f.remote_ip)
            rows.append(TrafficRow(int(now), f.pid, self._app_id(f.pid, now), f.remote_ip,
                                   self._network_id, f.protocol, f.remote_port, f.down, f.up))
        return rows

    def _app_id(self, pid: int, now: float) -> int:
        info = self.processes.lookup(pid)
        if info.identity not in self._app_ids:
            self._app_ids[info.identity] = models.upsert_app(
                self.conn, info.identity, info.exe_name, info.path, info.description, now)
        return self._app_ids[info.identity]

    def _note_destination(self, ip: str) -> None:
        """First time we see an address: store it and look up what it is."""
        if ip in self._known_ips:
            return
        if len(self._known_ips) > 20_000:
            self._known_ips.clear()
        self._known_ips.add(ip)
        local = is_local_ip(ip)
        models.add_destination(self.conn, ip, local)
        if local or ip == UNKNOWN_IP:
            return
        row = self.conn.execute("SELECT domain_source, country, asn_org FROM destinations "
                                "WHERE ip = ?", (ip,)).fetchone()
        if row["domain_source"] != "dns" and self.settings["lookup_domains"] == "1":
            self.resolver.request(ip)
        if (row["country"] is None or row["asn_org"] is None) \
                and self.settings["lookup_geo"] == "1" and self.geo.available():
            models.set_geo(self.conn, ip, *self.geo.lookup(ip))

    def _save_names(self) -> None:
        for ip, domain, source in self.resolver.results():
            models.set_domain(self.conn, ip, domain, source)

    def _save_peak(self, flows, now, elapsed) -> None:
        if self.settings["capture_paused"] == "1":
            return
        internet = [f for f in flows if not is_local_ip(f.remote_ip)]
        down, up = sum(f.down for f in internet), sum(f.up for f in internet)
        if down or up:
            models.update_peak(self.conn, now, down / elapsed, up / elapsed)

    # --- less frequent work -------------------------------------------------

    def _slow_tick(self) -> None:
        before = self.settings
        self.settings = s = models.get_settings(self.conn)
        self.stop_requested = s["collector_stop"] == "1"
        if s["clear_data"] == "1":
            log.info("Clearing all data, as asked by the dashboard")
            models.clear_all_data(self.conn)
            s["clear_data"] = "0"
            self._app_ids.clear()
            self._known_ips.clear()
            self._waiting.clear()
            self._compact = True
        self.resolver.enabled = s["lookup_domains"] == "1"
        geo_changed = self.geo.configure(s["geoip_country_path"], s["geoip_asn_path"])
        if geo_changed or any(before[k] != s[k] for k in ("lookup_domains", "lookup_geo")):
            self._known_ips.clear()     # look everything up again

        if not self.capture.healthy():
            log.warning("Windows ended the capture session; starting it again")
            self.capture.stop()
            self._start_capture()

        network = active_network()
        if network != self._network:
            self._network = network
            self._network_id = models.upsert_network(self.conn, *network)
            log.info("Network: %s (%s)", *network)

        models.set_settings(self.conn, {
            "status.pid": os.getpid(),
            "status.capture_mode": self.capture.mode,
            "status.capture_error": self.capture_error,
            "status.events_lost": self.capture.events_lost(),
            "status.geo_error": "; ".join(self.geo.problems.values()),
            "status.network": network[0],
            "status.network_type": network[1],
            "status.dns_names": self.resolver.known_names(),
        })

    def _maintenance(self, now: float) -> None:
        try:
            days = max(1, int(self.settings["retention_days"]))
        except ValueError:
            days = int(models.DEFAULT_SETTINGS["retention_days"])
        models.apply_retention(self.conn, now, days)
        self.processes.forget_closed()
