"""Tests for phase 1. Run with:  python -m pytest"""
import ctypes
import ipaddress
import sqlite3
import struct
import time
from datetime import datetime, timedelta

import pytest
from etw import evntcons

from netwatch.collector import aggregator, resolver
from netwatch.collector.aggregator import Collector, is_local_ip
from netwatch.collector.etw_capture import EtwCapture, decode
from netwatch.collector.fallback_capture import split_traffic
from netwatch.collector.process_info import app_identity
from netwatch.db import models, queries
from netwatch.db.models import Flow

ME = {"192.168.1.10", "127.0.0.1", "::1", "2001:db8::10"}


def payload(pid, size, daddr, saddr, dport, sport):
    """Bytes of a Kernel-Network event, as laid out in the provider manifest."""
    return (struct.pack("<II", pid, size) + ipaddress.ip_address(daddr).packed
            + ipaddress.ip_address(saddr).packed + struct.pack(">HH", dport, sport)
            + bytes(16))


def key(*args):
    data = payload(*args)
    return data[:4] + data[8:-16]


# --- decoding ---------------------------------------------------------------

def test_decode_send_and_receive():
    args = (7, 100, "142.250.1.1", "192.168.1.10", 443, 50000)
    assert decode(10, key(*args), ME) == (7, "TCP", "142.250.1.1", 443, False)
    assert decode(11, key(*args), ME) == (7, "TCP", "142.250.1.1", 443, True)


def test_decode_receive_with_swapped_sides():
    args = (7, 100, "192.168.1.10", "142.250.1.1", 50000, 443)
    assert decode(43, key(*args), ME) == (7, "UDP", "142.250.1.1", 443, True)


def test_decode_ipv6_and_mapped_ipv4():
    assert decode(26, key(7, 1, "2606:4700::1", "2001:db8::10", 443, 5), ME)[2] == "2606:4700::1"
    assert decode(26, key(7, 1, "::ffff:1.2.3.4", "::ffff:192.168.1.10", 443, 5), ME)[2] == "1.2.3.4"


def test_decode_ignores_traffic_inside_this_pc():
    assert decode(10, key(7, 1, "127.0.0.1", "127.0.0.1", 80, 5), ME) is None
    assert decode(10, key(7, 1, "192.168.1.10", "192.168.1.10", 80, 5), ME) is None


def test_decode_incoming_multicast_is_from_the_sender():
    args = (7, 1, "224.0.0.251", "192.168.1.77", 5353, 5353)
    assert decode(43, key(*args), ME)[2] == "192.168.1.77"


def test_callback_reads_real_event_structures(monkeypatch):
    """Feeds the callback the same C structure Windows hands over."""
    monkeypatch.setattr("netwatch.collector.etw_capture.local_addresses", lambda: ME)
    capture = EtwCapture()

    def fire(event_id, data):
        buffer = ctypes.create_string_buffer(data, len(data))
        record = evntcons.EVENT_RECORD()
        record.EventHeader.EventDescriptor.Id = event_id
        record.UserData = ctypes.addressof(buffer)
        record.UserDataLength = len(data)
        capture._on_event((0, ctypes.pointer(record)))

    remote = ("142.250.1.1", "192.168.1.10", 443, 50000)
    fire(11, payload(7, 1000, *remote))
    fire(11, payload(7, 500, *remote))
    fire(10, payload(7, 20, *remote))
    fire(18, payload(7, 999, *remote))      # TCPCOPY must not count twice
    fire(11, b"short")
    assert capture.drain() == [Flow(7, "TCP", "142.250.1.1", 443, 1500, 20)]
    assert capture.drain() == []


# --- helpers ----------------------------------------------------------------

def test_fallback_split_keeps_every_byte():
    peers = {1: [("1.1.1.1", 443), ("1.1.1.2", 443)], 2: [("8.8.8.8", 443)]}
    flows = split_traffic(1001, 77, peers, {1: 300, 2: 100})
    assert sum(f.down for f in flows) == 1001 and sum(f.up for f in flows) == 77
    assert sum(f.down for f in flows if f.pid == 1) == pytest.approx(750, abs=2)
    assert split_traffic(5, 5, peers, {})[0].pid == 0


def test_app_identity_survives_updates():
    a = app_identity(r"C:\Users\me\Discord\app-1.0.9001\Discord.exe")
    assert a == app_identity(r"C:\Users\me\Discord\app-1.0.9002\Discord.exe")
    assert a != app_identity(r"C:\Users\me\Discord\app-1.0.9002\Update.exe")


def test_local_addresses():
    assert is_local_ip("192.168.1.1") and is_local_ip("fe80::1") and is_local_ip("239.1.1.1")
    assert not is_local_ip("8.8.8.8") and not is_local_ip("0.0.0.0")


def test_day_and_hour_buckets_are_local():
    moment = datetime(2026, 12, 20, 13, 45, 10)
    assert models.day_start(moment.timestamp()) == datetime(2026, 12, 20).timestamp()
    assert models.hour_start(moment.timestamp()) == datetime(2026, 12, 20, 13).timestamp()


# --- collector and database -------------------------------------------------

class FakeCapture:
    mode = "etw"

    def __init__(self):
        self.flows = []

    def drain(self):
        flows, self.flows = self.flows, []
        return flows

    def healthy(self): return True
    def events_lost(self): return 0
    def stop(self): pass


@pytest.fixture
def collector(tmp_path, monkeypatch):
    monkeypatch.setenv("NETWATCH_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(aggregator, "active_network", lambda: ("TestNet", "wifi"))
    conn = models.connect()
    c = Collector(conn, FakeCapture())
    yield c
    conn.close()


NOON = datetime(2026, 12, 20, 12, 0, 0).timestamp()


def sums(conn, table):
    return tuple(conn.execute(f"SELECT COUNT(*), SUM(bytes_down), SUM(bytes_up) FROM {table}").fetchone())


def test_totals_agree_on_every_level(collector):
    for second in range(0, 7200, 600):
        collector.capture.flows = [Flow(4, "TCP", "8.8.8.8", 443, 100, 10)]
        collector.tick(NOON + second)
    assert sums(collector.conn, "traffic_minute") == (12, 1200, 120)
    assert sums(collector.conn, "traffic_hourly") == (2, 1200, 120)
    assert sums(collector.conn, "traffic_daily") == (1, 1200, 120)


def test_usage_queries_leave_out_home_network(collector):
    collector.capture.flows = [Flow(4, "TCP", "8.8.8.8", 443, 3000, 300),
                               Flow(4, "TCP", "192.168.1.5", 445, 9999, 1)]
    collector.tick(NOON)
    app, = queries.app_usage(collector.conn, NOON)
    assert (app["exe_name"], app["down"], app["up"], app["down_s"]) == ("System", 3000, 300, 1000)
    totals = queries.today_totals(collector.conn, NOON)
    assert tuple(totals) == (3000, 300, 10000)
    assert len(queries.active_connections(collector.conn, NOON)) == 2


def test_nothing_is_lost_or_doubled_when_database_is_locked(collector):
    collector.conn.execute("PRAGMA busy_timeout = 10")
    blocker = sqlite3.connect(models.paths.db_path())
    blocker.execute("BEGIN IMMEDIATE")
    collector.capture.flows = [Flow(4, "TCP", "8.8.8.8", 443, 100, 10)]
    collector.tick(NOON)
    blocker.rollback()
    blocker.close()
    collector.capture.flows = [Flow(4, "TCP", "8.8.8.8", 443, 1, 1)]
    collector.tick(NOON + 1)
    collector.tick(NOON + 2)
    assert sums(collector.conn, "traffic_daily") == (1, 101, 11)
    row = collector.conn.execute(
        "SELECT a.exe_name, n.name FROM traffic_daily t JOIN apps a ON a.id = t.app_id "
        "JOIN networks n ON n.id = t.network_id").fetchone()
    assert tuple(row) == ("System", "TestNet")


def test_pause_stops_recording(collector):
    with collector.conn:
        models.set_settings(collector.conn, {"capture_paused": 1})
    collector.capture.flows = [Flow(4, "TCP", "8.8.8.8", 443, 100, 10)]
    collector.tick(NOON)
    assert sums(collector.conn, "traffic_daily")[0] == 0
    assert queries.today_peaks(collector.conn, NOON) == (0, 0)


def test_retention_keeps_daily_totals(collector):
    old = NOON - timedelta(days=31).total_seconds()
    collector.capture.flows = [Flow(4, "TCP", "8.8.8.8", 443, 100, 10)]
    collector.tick(old)
    with collector.conn:
        models.apply_retention(collector.conn, NOON, 30)
        models.trim_live(collector.conn, NOON)
    assert sums(collector.conn, "traffic_minute")[0] == 0
    assert sums(collector.conn, "traffic_live")[0] == 0
    assert sums(collector.conn, "traffic_daily") == (1, 100, 10)


def test_real_dns_name_beats_reverse_dns(collector):
    c = collector.conn
    models.add_destination(c, "8.8.8.8", False)
    models.set_domain(c, "8.8.8.8", "guess.example", "rdns")
    models.set_domain(c, "8.8.8.8", "www.example.com", "dns")
    models.set_domain(c, "8.8.8.8", "guess.example", "rdns")
    assert c.execute("SELECT domain FROM destinations").fetchone()[0] == "www.example.com"


def test_windows_dns_cache_can_be_read():
    """Uses the real Windows API, with a name that is always in the hosts cache."""
    names = resolver.cached_names()
    assert isinstance(names, set)
    for name, record_type in list(names)[:20]:
        for ip in resolver.cached_addresses(name, record_type):
            ipaddress.ip_address(ip)


def test_windows_services_get_their_own_name():
    """The DNS Client service runs on every PC, in a svchost.exe of its own."""
    import psutil
    from netwatch.collector.process_info import ProcessTable
    pid = psutil.win_service_get("Dnscache").pid()
    name = ProcessTable._service_name(psutil.Process(pid))
    assert name == psutil.win_service_get("Dnscache").display_name()
