"""Checks that a build is complete: "NetWatch.exe --self-test result.txt".

Packaging can silently leave out a file or library. This uses every part once,
with a temporary data folder, and never shows a window or changes Windows.
"""
import os
import tempfile
import time
import traceback
from pathlib import Path


def run(result: Path) -> int:
    lines, failed = [], 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        os.environ["NETWATCH_DATA_DIR"] = folder
        shared = {"folder": Path(folder)}
        for check in (database, collector, names, history, notifications, windows_rules, screens,
                      exports):
            try:
                lines.append(f"ok    {check.__name__}: {check(shared)}")
            except Exception:
                failed += 1
                lines.append(f"FAIL  {check.__name__}\n{traceback.format_exc()}")
        if "conn" in shared:
            shared["conn"].close()
    result.write_text("\n".join(lines) + f"\n{failed} failed\n", encoding="utf-8")
    return 1 if failed else 0


def database(shared):
    from netwatch.db import models
    shared["conn"] = models.connect()
    return "created"


def collector(shared):
    from netwatch.collector.aggregator import Collector
    from netwatch.collector.etw_capture import EtwCapture
    from netwatch.collector.fallback_capture import FallbackCapture
    from netwatch.db import models
    from netwatch.db.models import TrafficRow
    EtwCapture()        # loads its library; starting it needs Administrator rights
    capture = FallbackCapture()
    capture.start()
    c = Collector(shared["conn"], capture)
    c.start()
    for _ in range(3):
        time.sleep(1)
        c.tick()
    c.stop()
    conn, now = shared["conn"], int(time.time())
    with conn:
        app = models.upsert_app(conn, "demo", "demo.exe", r"C:\demo.exe", "Demo", now)
        network = models.upsert_network(conn, "Demo", "wifi")
        models.add_destination(conn, "8.8.8.8", False)
        models.write_traffic(conn, [TrafficRow(now, 1, app, "8.8.8.8", network, "TCP", 443,
                                               5_000_000, 400_000)])
    return f"network found: {c._network is not None}"


def names(_):
    from netwatch.collector import resolver
    import geoip2.database      # noqa: F401
    resolver.cached_names()
    return f"{len(resolver.cache_from_wmi())} names readable without Administrator rights"


def history(_):
    from dissect.esedb.tools import sru     # noqa: F401
    from netwatch import srum
    return f"drives {', '.join(srum.drive_letters().values())}"


def notifications(_):
    import win11toast
    return win11toast.notify.__name__


def windows_rules(_):
    from netwatch import autostart, firewall
    autostart.is_installed()
    return f"{len(firewall.blocked_paths())} blocked apps"


def screens(shared):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from netwatch import autostart
    from netwatch.tray import Tray
    from netwatch.ui import theme
    from netwatch.ui.data import DataSource
    from netwatch.ui.main_window import MainWindow
    shared["app"] = app = QApplication.instance() or QApplication([])
    theme.apply(app)
    shared["data"] = data = DataSource()
    window = MainWindow(data)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.show_data(data.snapshot())
    for page in ("dashboard", "apps", "destinations", "reports", "settings"):
        window.open_page(page)
        app.processEvents()
    Tray().show_data(data.snapshot())
    for image in (autostart.ICON, *(theme.HERE / "assets" / n for n in ("check.svg", "chevron.svg"))):
        if not image.exists():
            raise FileNotFoundError(image)
    if window.grab().toImage().pixelColor(5, 5).name().upper() != "#14171C":
        raise RuntimeError("The dark theme was not applied")
    window.hide()
    return "5 screens"


def exports(shared):
    from netwatch.reports import builder, exporters
    data = shared["data"]
    report = data.ask(builder.build, builder.Options(), time.time())
    sizes = []
    for kind in ("csv", "xlsx", "pdf"):
        path = shared["folder"] / f"r.{kind}"
        exporters.export(data, report, path)
        sizes.append(f"{kind} {path.stat().st_size}")
    data.close()
    return ", ".join(sizes)
