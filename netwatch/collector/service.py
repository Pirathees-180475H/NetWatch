"""Entry point of the collector.

    python -m netwatch.collector.service --console     live table in the terminal
    python -m netwatch.collector.service               silent background mode

Run it from an Administrator terminal for exact per-app numbers.
"""
import argparse
import faulthandler
import logging
import logging.handlers
import os
import signal
import sys
import threading
import time

import pywintypes
import win32api
import win32con
import win32event
import winerror

from netwatch import paths
from netwatch.collector.aggregator import Collector
from netwatch.db import models, queries

MUTEX_NAME = r"Global\NetWatchCollector"


def claim_single_instance():
    """Return a handle to keep, or None if a collector is already running.

    Two collectors would count all traffic twice.
    """
    try:
        handle = win32event.CreateMutex(None, False, MUTEX_NAME)
    except pywintypes.error as exc:
        if exc.winerror == winerror.ERROR_ACCESS_DENIED:
            return None     # exists, and belongs to an Administrator process
        raise
    return None if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS else handle


def size_text(n: float) -> str:
    for unit in ("B", "KB", "MB"):
        if abs(n) < 1000:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.2f} GB"


def clip(text: str, width: int) -> str:
    return text if len(text) <= width else text[:width - 1] + "…"


def render(conn, now: float) -> str:
    """The live console screen. Reads back from the database on purpose, so
    what you see here proves that saving works too."""
    s = models.get_settings(conn)
    totals, peaks = queries.today_totals(conn, now), queries.today_peaks(conn, now)
    mode = {"etw": "exact (ETW)", "estimated": "ESTIMATED per app"}.get(
        s.get("status.capture_mode"), "starting")
    lines = [f"NetWatch collector   capture: {mode}   network: {s.get('status.network', '?')}"
             f"   lost events: {s.get('status.events_lost', '0')}"
             f"   DNS names: {s.get('status.dns_names', '0')}"]
    if s["capture_paused"] == "1":
        lines.append("  ! Capture is paused")
    for key in ("status.capture_error", "status.geo_error"):
        if s.get(key):
            lines.append("  ! " + s[key])
    lines += [f"Internet today  ↓ {size_text(totals['down'])}  ↑ {size_text(totals['up'])}"
              f"   peak ↓ {size_text(peaks[0])}/s ↑ {size_text(peaks[1])}/s"
              f"   home network {size_text(totals['local'])}", "",
              f"{'APP':<30}{'↓/s':>11}{'↑/s':>11}{'DOWN TODAY':>13}{'UP TODAY':>13}"]
    for r in queries.app_usage(conn, now):
        lines.append(f"{clip(r['exe_name'], 29):<30}{size_text(r['down_s']):>11}"
                     f"{size_text(r['up_s']):>11}{size_text(r['down']):>13}"
                     f"{size_text(r['up']):>13}")
    lines += ["", f"{'ACTIVE CONNECTION':<22}{'REMOTE HOST':<42}{'PORT':>6} "
                  f"{'':<4}{'CC':<4}{'↓/s':>11}{'↑/s':>11}"]
    for r in queries.active_connections(conn, now):
        country = "LAN" if r["is_local"] else r["country"] or "-"
        lines.append(f"{clip(r['exe_name'], 21):<22}{clip(r['domain'] or r['dest_ip'], 41):<42}"
                     f"{r['remote_port']:>6} {r['protocol']:<4}{country:<4}"
                     f"{size_text(r['down_s']):>11}{size_text(r['up_s']):>11}")
    return "\n".join(lines + ["", "Press Ctrl+C to stop."])


def setup_logging(console: bool) -> None:
    handlers = [logging.handlers.RotatingFileHandler(
        paths.ensure_data_dir() / "collector.log", maxBytes=1_000_000, backupCount=2,
        encoding="utf-8")]
    # In console mode log lines would break the table; pythonw.exe has no stderr.
    if not console and sys.stderr:
        handlers.append(logging.StreamHandler())
    # force=True: the ETW library has already set up logging its own way.
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main() -> int:
    parser = argparse.ArgumentParser(description="NetWatch collector")
    parser.add_argument("--console", action="store_true", help="show live usage here")
    parser.add_argument("--seconds", type=float, help="stop by itself after this long")
    args = parser.parse_args()
    if args.console:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    instance = claim_single_instance()
    if instance is None:
        print("A NetWatch collector is already running. Stop that one first.")
        return 1

    setup_logging(args.console)
    # A crash inside Windows code skips Python's error handling; this still logs it.
    crash_log = open(paths.data_dir() / "crash.log", "a", encoding="utf-8")
    faulthandler.enable(crash_log)
    logging.info("Collector started (process %d)", os.getpid())

    stopping, finished = threading.Event(), threading.Event()

    def ask_to_stop(reason: str) -> None:
        logging.info("Stopping: %s", reason)
        stopping.set()

    def on_console_event(event) -> bool:
        # Windows ends the process as soon as this returns, so when the window
        # closes or the PC shuts down, wait until the last data is saved.
        if event in (win32con.CTRL_CLOSE_EVENT, win32con.CTRL_LOGOFF_EVENT,
                     win32con.CTRL_SHUTDOWN_EVENT):
            ask_to_stop("the window was closed or Windows is shutting down")
            finished.wait(4)
            return True
        return False

    win32api.SetConsoleCtrlHandler(on_console_event, True)
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGBREAK):
        signal.signal(sig, lambda *_: ask_to_stop("Ctrl+C"))
    deadline = time.monotonic() + args.seconds if args.seconds else None

    def should_stop() -> bool:
        if collector.stop_requested and not stopping.is_set():
            ask_to_stop("asked by the dashboard")
        return stopping.is_set() or (deadline is not None and time.monotonic() >= deadline)

    def show() -> None:
        # Move to the top and clear, which flickers less than "cls".
        prefix = "\x1b[H\x1b[J" if sys.stdout.isatty() else "\n"
        print(prefix + render(conn, time.time()), flush=True)

    conn = models.connect()
    collector = Collector(conn)
    if args.console:
        os.system("")       # switches on colour/cursor codes in old consoles
    try:
        collector.start()
        collector.run(should_stop, show if args.console else None)
    except Exception:
        logging.exception("The collector crashed")
        print(f"The collector crashed. Details: {paths.data_dir() / 'collector.log'}")
        return 1
    finally:
        collector.stop()
        conn.close()
        logging.info("Collector stopped")
        finished.set()
    print(f"\nStopped. Data is saved in {paths.db_path()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
