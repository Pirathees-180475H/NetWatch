"""Saves a report as CSV: one line per hour, app and network."""
import csv
from datetime import datetime
from pathlib import Path

from netwatch.db import reports
from netwatch.reports.builder import Report


def safe_text(text: str) -> str:
    """Excel runs cells starting with these characters as formulas."""
    return "'" + text if text[:1] in "=+-@\t\r" else text


def export(conn, report: Report, path: Path) -> None:
    # utf-8-sig: without this mark Excel misreads letters such as "é".
    with open(path, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["Hour", "App", "Network", "Download (bytes)", "Upload (bytes)",
                         "Total (bytes)"])
        for ts, app, network, down, up in reports.details(conn, report.filters):
            if down or up:
                writer.writerow([f"{datetime.fromtimestamp(ts):%Y-%m-%d %H:%M}", safe_text(app),
                                 safe_text(network), down, up, down + up])
