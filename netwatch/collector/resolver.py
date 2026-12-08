"""Finds the domain name behind an IP address, on background threads.

1. The Windows DNS cache: the name an app really asked for ("www.youtube.com").
   Recent Windows 11 versions only show the cache to Administrators.
2. Reverse DNS as a fallback: the name the server owner registered, which is
   often less helpful ("lhr25s34-in-f14.1e100.net").

Browsers that use their own "secure DNS" skip the Windows cache, so for those
only step 2 works.
"""
import ctypes
import ipaddress
import logging
import queue
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes as wt

log = logging.getLogger(__name__)

TYPE_A, TYPE_AAAA = 1, 28
CACHE_ONLY = 0x10           # DnsQuery option: never send anything to the network
POLL_SECONDS = 2            # short-lived entries disappear quickly
WMI_SECONDS = 10
REQUERY_SECONDS = 120       # look at the same name again after this long
RDNS_WAIT = 4               # give the DNS cache this long before step 2
MAX_REMEMBERED = 20_000


class _CacheEntry(ctypes.Structure):
    pass


_CacheEntry._fields_ = [
    ("next", ctypes.POINTER(_CacheEntry)), ("name", ctypes.c_void_p),
    ("type", wt.WORD), ("data_length", wt.WORD), ("flags", wt.DWORD),
]


class _DnsRecord(ctypes.Structure):
    pass


_DnsRecord._fields_ = [
    ("next", ctypes.POINTER(_DnsRecord)), ("name", ctypes.c_void_p),
    ("type", wt.WORD), ("data_length", wt.WORD), ("flags", wt.DWORD),
    ("ttl", wt.DWORD), ("reserved", wt.DWORD), ("data", ctypes.c_ubyte * 16),
]

_dns = ctypes.WinDLL("dnsapi")
_dns.DnsGetCacheDataTable.argtypes = [ctypes.POINTER(ctypes.POINTER(_CacheEntry))]
_dns.DnsGetCacheDataTable.restype = wt.BOOL
_dns.DnsQuery_W.argtypes = [wt.LPCWSTR, wt.WORD, wt.DWORD, ctypes.c_void_p,
                            ctypes.POINTER(ctypes.POINTER(_DnsRecord)), ctypes.c_void_p]
_dns.DnsQuery_W.restype = wt.LONG
_dns.DnsFree.argtypes = [ctypes.c_void_p, ctypes.c_int]
_dns.DnsFree.restype = None


def cached_names() -> set[tuple[str, int]]:
    """(name, record type) of every address entry in the Windows DNS cache."""
    head = ctypes.POINTER(_CacheEntry)()
    names = set()
    if not _dns.DnsGetCacheDataTable(ctypes.byref(head)):
        return names
    node = head
    while node:
        entry = node.contents
        if entry.name:
            if entry.type in (TYPE_A, TYPE_AAAA):
                names.add((ctypes.wstring_at(entry.name), entry.type))
            _dns.DnsFree(entry.name, 0)
        following = entry.next
        _dns.DnsFree(node, 0)
        node = following
    return names


def cached_addresses(name: str, record_type: int) -> list[str]:
    """IP addresses the DNS cache holds for a name. Never uses the network."""
    head = ctypes.POINTER(_DnsRecord)()
    if _dns.DnsQuery_W(name, record_type, CACHE_ONLY, None, ctypes.byref(head), None):
        return []
    result, node = [], head
    while node:
        record = node.contents
        if record.type == record_type:
            size = 4 if record_type == TYPE_A else 16
            result.append(str(ipaddress.ip_address(bytes(record.data[:size]))))
        node = record.next
    _dns.DnsFree(head, 1)       # 1 = free the whole record list
    return result


def cache_from_wmi() -> dict[str, str]:
    """The same DNS cache, read the way PowerShell's Get-DnsClientCache does:
    {ip: name}. Needs Administrator rights on recent Windows 11 versions."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    wmi = win32com.client.GetObject(r"winmgmts:root\StandardCimv2")
    names = {}
    for entry in wmi.ExecQuery("SELECT Entry, Data, Type FROM MSFT_DNSClientCache"):
        if entry.Type in (TYPE_A, TYPE_AAAA) and entry.Data and entry.Entry:
            names[str(ipaddress.ip_address(entry.Data))] = entry.Entry.rstrip(".").lower()
    return names


class Resolver:
    def __init__(self):
        self.enabled = True
        self._requests: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._results: queue.SimpleQueue[tuple[str, str, str]] = queue.SimpleQueue()
        self._stop = threading.Event()
        self._names: dict[str, str] = {}                # ip -> name, from the DNS cache
        self._checked: dict[tuple[str, int], float] = {}
        self._waiting: dict[str, float] = {}            # ip -> when to try reverse DNS
        self._unnamed: set[str] = set()                 # would still like a real DNS name
        self._next_wmi = 0.0
        self._source = None                             # how we read the DNS cache
        self._pool = ThreadPoolExecutor(2, thread_name_prefix="rdns")
        self._thread = threading.Thread(target=self._run, name="resolver", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._thread.join(timeout=3)

    def request(self, ip: str) -> None:
        """Ask for a name. The answer appears in results() later."""
        self._requests.put(ip)

    def results(self) -> list[tuple[str, str, str]]:
        """Finished answers: (ip, domain, 'dns' or 'rdns')."""
        found = []
        while not self._results.empty():
            found.append(self._results.get())
        return found

    def known_names(self) -> int:
        """How many addresses the Windows DNS cache has given us a name for."""
        return len(self._names)

    def _run(self) -> None:
        while not self._stop.wait(POLL_SECONDS):
            try:
                if self.enabled:
                    self._step()
            except Exception:
                log.exception("Domain lookup failed; trying again")

    def _step(self) -> None:
        now = time.monotonic()
        self._read_dns_cache(now)

        while not self._requests.empty():
            ip = self._requests.get()
            self._unnamed.add(ip)
            self._waiting[ip] = now + RDNS_WAIT

        for ip in [ip for ip in self._unnamed if ip in self._names]:
            self._unnamed.discard(ip)
            self._waiting.pop(ip, None)
            self._results.put((ip, self._names[ip], "dns"))

        for ip in [ip for ip, due in self._waiting.items() if due <= now]:
            del self._waiting[ip]
            self._pool.submit(self._reverse_lookup, ip)

        for memory in (self._names, self._checked, self._unnamed):
            if len(memory) > MAX_REMEMBERED:
                memory.clear()

    def _read_dns_cache(self, now: float) -> None:
        table = cached_names()
        if not table and now >= self._next_wmi:
            # The fast way gave nothing. The slower way costs more CPU, so it
            # is used less often.
            self._next_wmi = now + WMI_SECONDS
            found = cache_from_wmi()
            self._names.update(found)
            table_size = len(found)
            source = "WMI"
        else:
            table_size, source = len(table), "DNS API"
        if table_size and source != self._source:
            self._source = source
            log.info("Reading site names through %s (%d entries)", source, table_size)

        for key in table:
            if now < self._checked.get(key, 0):
                continue
            self._checked[key] = now + REQUERY_SECONDS
            name, record_type = key
            for ip in cached_addresses(name, record_type):
                self._names[ip] = name.rstrip(".").lower()

    def _reverse_lookup(self, ip: str) -> None:
        try:
            name = socket.gethostbyaddr(ip)[0]
        except OSError:
            return
        if name and name != ip:
            self._results.put((ip, name.lower(), "rdns"))
