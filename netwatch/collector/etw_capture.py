"""Captures network traffic with Event Tracing for Windows (ETW).

Windows raises an event for every chunk of data a process sends or receives.
This can be thousands of events per second, so the callback does the least
possible work: it adds the byte count to a dictionary keyed by the event's raw
address bytes. Decoding happens once per second in drain().

Starting a trace needs Administrator rights.
"""
import ctypes
import ipaddress
import logging
import struct
import threading

import psutil
from etw import ETW, GUID, ProviderInfo
from etw.etw import RETURN_RAW_UNFORMATTED_DATA, TraceProperties

from netwatch.db.models import Flow

log = logging.getLogger(__name__)

SESSION_NAME = "NetWatchCapture"
PROVIDER_NAME = "Microsoft-Windows-Kernel-Network"
PROVIDER_GUID = "{7DD42A49-5329-4832-8DFD-43D979153A88}"
KEYWORDS = 0x10 | 0x20      # IPv4 | IPv6

# Event id -> (protocol, is_download, is_ipv6). Connect/disconnect events carry
# no data. "TCPCOPY" (18, 34) repeats bytes already counted as received.
EVENTS = {
    10: ("TCP", False, False), 11: ("TCP", True, False),
    26: ("TCP", False, True),  27: ("TCP", True, True),
    42: ("UDP", False, False), 43: ("UDP", True, False),
    58: ("UDP", False, True),  59: ("UDP", True, True),
}

# Every event starts with: PID u32, size u32, daddr, saddr, dport, sport.
# Addresses are 4 or 16 bytes; ports are in network (big-endian) order.
V4_LENGTH = 4 + 4 + 4 + 4 + 2 + 2
V6_LENGTH = 4 + 4 + 16 + 16 + 2 + 2


class CaptureError(RuntimeError):
    """Capture could not start; the text is meant for the user."""


def ip_text(raw: bytes) -> str:
    ip = ipaddress.ip_address(raw)
    # "::ffff:1.2.3.4" is an IPv4 address in IPv6 clothing.
    mapped = getattr(ip, "ipv4_mapped", None)
    return str(mapped or ip)


def local_addresses() -> set[str]:
    """All IP addresses that belong to this PC."""
    result = {"127.0.0.1", "::1"}
    for addresses in psutil.net_if_addrs().values():
        for a in addresses:
            if a.family.name in ("AF_INET", "AF_INET6"):
                result.add(a.address.split("%")[0])
    return result


def decode(event_id: int, key: bytes, local: set[str]):
    """Turn raw key bytes into (pid, protocol, remote_ip, remote_port, is_download).

    Returns None for traffic that never leaves this PC.
    """
    protocol, is_download, is_v6 = EVENTS[event_id]
    n = 16 if is_v6 else 4
    pid = struct.unpack_from("<I", key)[0]
    daddr, saddr = ip_text(key[4:4 + n]), ip_text(key[4 + n:4 + 2 * n])
    dport, sport = struct.unpack_from(">HH", key, 4 + 2 * n)

    # Whether "source" means this PC differs between TCP and UDP receive
    # events, so find our side by looking for one of our own addresses.
    s_local, d_local = saddr in local, daddr in local
    if s_local and d_local:
        return None
    if s_local:
        remote = daddr, dport
    elif d_local:
        remote = saddr, sport
    elif is_download and ipaddress.ip_address(daddr).is_multicast:
        remote = saddr, sport       # a group message sent by another device
    else:
        remote = daddr, dport       # our address changed a moment ago
    if ipaddress.ip_address(remote[0]).is_loopback:
        return None
    return pid, protocol, remote[0], remote[1], is_download


class EtwCapture:
    mode = "etw"

    def __init__(self):
        self._lock = threading.Lock()
        self._counts: dict[tuple[int, bytes], int] = {}
        self._trace: ETW | None = None

    def start(self) -> None:
        # 64 KB buffers: small and quick to flush, with room for bursts.
        props = TraceProperties(ring_buf_size=64, min_buffers=16, max_buffers=128)
        props.get().contents.FlushTimer = 1     # deliver at least every second
        self._trace = ETW(
            session_name=SESSION_NAME,
            properties=props,
            providers=[ProviderInfo(PROVIDER_NAME, GUID(PROVIDER_GUID),
                                    any_keywords=KEYWORDS, all_keywords=0)],
            event_callback=self._on_event,
            ignore_exists_error=False,
            callback_data_flag=RETURN_RAW_UNFORMATTED_DATA,
        )
        # A trace outlives a crashed process; remove our own leftover, if any.
        self._trace.control_stop(TraceProperties())
        try:
            self._trace.start()
        except OSError as exc:
            self._trace = None
            # 5 = access denied. 183 = a leftover session that only an
            # Administrator may remove, so the cause is the same.
            if exc.winerror in (5, 183):
                raise CaptureError(
                    "Exact per-app capture needs Administrator rights. "
                    "Start the collector from an Administrator terminal.") from exc
            raise CaptureError(f"Windows event tracing could not start: {exc}") from exc

    def stop(self) -> None:
        if self._trace:
            trace, self._trace = self._trace, None
            try:
                trace.stop()
            except OSError as exc:
                log.warning("Problem while stopping the trace: %s", exc)
                # Still end the reader thread, or the program could not exit.
                trace.consumer.stop()

    def healthy(self) -> bool:
        """False if Windows ended our trace (some tools stop all sessions)."""
        return bool(self._trace and self._trace.consumer.process_thread.is_alive())

    def events_lost(self) -> int:
        """Events Windows had to drop because we were too slow (should be 0)."""
        return self._trace.query().EventsLost if self._trace else 0

    def _on_event(self, event) -> None:
        # Runs on the trace thread for EVERY event: keep it tiny.
        record = event[1].contents
        event_id = record.EventHeader.EventDescriptor.Id
        info = EVENTS.get(event_id)
        if info is None:
            return
        length = V6_LENGTH if info[2] else V4_LENGTH
        if record.UserDataLength < length:
            return
        data = ctypes.string_at(record.UserData, length)
        size = int.from_bytes(data[4:8], "little")
        key = (event_id, data[:4] + data[8:])       # everything except the size
        with self._lock:
            self._counts[key] = self._counts.get(key, 0) + size

    def drain(self) -> list[Flow]:
        """Return everything captured since the previous call."""
        with self._lock:
            counts, self._counts = self._counts, {}
        if not counts:
            return []
        local = local_addresses()
        flows: dict[tuple, Flow] = {}
        for (event_id, key), size in counts.items():
            decoded = decode(event_id, key, local)
            if decoded is None or size == 0:
                continue
            *endpoint, is_download = decoded
            flow = flows.get(tuple(endpoint))
            if flow is None:
                flow = flows[tuple(endpoint)] = Flow(*endpoint, 0, 0)
            if is_download:
                flow.down += size
            else:
                flow.up += size
        return list(flows.values())
