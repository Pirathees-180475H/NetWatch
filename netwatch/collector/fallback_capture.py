"""Backup capture for when ETW is unavailable (for example, not Administrator).

The TOTAL is exact: it comes from the network adapters' own counters. Windows
does not say which app used it, so the split between apps is an ESTIMATE: each
app with an open internet connection gets a share based on how many bytes of
I/O it did in the same second.
"""
import ipaddress

import psutil

from netwatch.collector.etw_capture import ip_text, local_addresses
from netwatch.collector.network import default_adapter
from netwatch.db.models import Flow

UNKNOWN_IP = "0.0.0.0"      # used when no app can be matched to the traffic


class FallbackCapture:
    mode = "estimated"

    def start(self) -> None:
        self._nics = self._read_nics()
        self._io: dict[tuple, int] = {}

    def stop(self) -> None:
        pass

    def healthy(self) -> bool:
        return True

    def events_lost(self) -> int:
        return 0

    @staticmethod
    def _read_nics() -> dict[str, tuple[int, int]]:
        return {name: (c.bytes_recv, c.bytes_sent)
                for name, c in psutil.net_io_counters(pernic=True).items()
                if "loopback" not in name.lower()}

    def drain(self) -> list[Flow]:
        now = self._read_nics()
        # Only the adapter that carries internet traffic: with a VPN or virtual
        # switch the same bytes show up on several adapters.
        name = default_adapter()
        recv, sent = now.get(name, (0, 0))
        # A new or reset adapter starts at its current value, not at zero.
        old_recv, old_sent = self._nics.get(name, (recv, sent))
        down, up = max(0, recv - old_recv), max(0, sent - old_sent)
        self._nics = now
        peers = self._peers_by_pid()
        weights = self._activity(peers)
        if not down and not up:
            return []
        return split_traffic(down, up, peers, weights)

    @staticmethod
    def _peers_by_pid() -> dict[int, list[tuple[str, int]]]:
        local = local_addresses()
        peers: dict[int, set] = {}
        for c in psutil.net_connections(kind="tcp"):
            if c.status != psutil.CONN_ESTABLISHED or not c.raddr or not c.pid:
                continue
            ip = ip_text(ipaddress.ip_address(c.raddr.ip.split("%")[0]).packed)
            if ip not in local and not ipaddress.ip_address(ip).is_loopback:
                peers.setdefault(c.pid, set()).add((ip, c.raddr.port))
        return {pid: sorted(p) for pid, p in peers.items()}

    def _activity(self, pids) -> dict[int, int]:
        """Bytes of I/O each process did since the previous call."""
        current, weights = {}, {}
        for pid in pids:
            try:
                proc = psutil.Process(pid)
                io = proc.io_counters()
                key = pid, proc.create_time()
            except psutil.Error:
                continue
            # Network data is reported as "other" I/O on Windows.
            current[key] = io.other_bytes
            if key in self._io:
                weights[pid] = max(0, io.other_bytes - self._io[key])
        self._io = current
        return weights


def split_traffic(down, up, peers, weights) -> list[Flow]:
    """Divide the totals over apps by weight without losing a single byte."""
    active = {pid: w for pid, w in weights.items() if w > 0 and peers.get(pid)}
    if not active:
        return [Flow(0, "TCP", UNKNOWN_IP, 0, down, up)]

    # One share per connection; an app's share is split over its connections.
    shares = [(pid, ip, port, w / len(peers[pid]))
              for pid, w in active.items() for ip, port in peers[pid]]
    left_weight = sum(s[3] for s in shares)
    flows = []
    for i, (pid, ip, port, weight) in enumerate(shares):
        last = i == len(shares) - 1
        d = down if last else min(down, int(down * weight / left_weight))
        u = up if last else min(up, int(up * weight / left_weight))
        down, up, left_weight = down - d, up - u, left_weight - weight
        if d or u:
            flows.append(Flow(pid, "TCP", ip, port, d, u))
    return flows
