"""Scheduled reports, e.g. a PDF of last week every Monday at 09:00.

The dashboard calls run_if_due() now and then. If the PC was off at the planned
time, the report is made the next time NetWatch runs.
"""
import logging
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path

from netwatch.reports import builder, exporters
from netwatch.ui import formatting

log = logging.getLogger(__name__)

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
EVERY = {"off": "Off", "day": "Every day", "week": "Every week", "month": "Every month"}
NAMES = {"day": "daily", "week": "weekly", "month": "monthly"}
FORMATS = {"pdf": "PDF", "xlsx": "Excel", "csv": "CSV"}
RETRY_SECONDS = 1800


def folder(settings) -> Path:
    if settings["schedule_folder"]:
        return Path(settings["schedule_folder"])
    from PySide6.QtCore import QStandardPaths       # knows when OneDrive moved it
    return Path(QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DocumentsLocation)) / "NetWatch"


def clock(settings) -> time:
    try:
        return datetime.strptime(settings["schedule_time"], "%H:%M").time()
    except ValueError:
        return time(9)


def weekday(settings) -> int:
    return int(settings["schedule_weekday"]) if settings["schedule_weekday"] in "0123456" else 0


def describe(settings) -> str:
    """"Weekly PDF every Monday 09:00 · saved to Documents\\NetWatch\""""
    every = settings["schedule_every"]
    if every not in NAMES:
        return "Off · no reports are made automatically"
    when = {"day": "every day", "week": f"every {WEEKDAYS[weekday(settings)]}",
            "month": "on the 1st of the month"}[every]
    place = folder(settings) if settings["schedule_folder"] else r"Documents\NetWatch"
    return (f"{NAMES[every].capitalize()} {FORMATS.get(settings['schedule_format'], 'PDF')} {when} "
            f"{clock(settings):%H:%M} · saved to {place}")


def last_slot(settings, now: datetime) -> tuple[datetime, date, date] | None:
    """The latest planned moment before now, and the first and last day it covers."""
    every, at = settings["schedule_every"], clock(settings)
    if every not in NAMES:
        return None
    day = now.date() if now.time() >= at else now.date() - timedelta(days=1)
    if every == "week":
        day -= timedelta(days=(day.weekday() - weekday(settings)) % 7)
    elif every == "month":
        day = day.replace(day=1)
    last = day - timedelta(days=1)
    first = {"day": last, "week": day - timedelta(days=7), "month": last.replace(day=1)}[every]
    return datetime.combine(day, at), first, last


class Scheduler:
    def __init__(self, data):
        self._data = data           # a ui.data.DataSource
        self._not_before = 0.0      # wait a while after a failure

    def run_if_due(self, settings, now: float) -> tuple[bool, str] | None:
        """(worked, message) if a report was due, otherwise None."""
        if now < self._not_before:
            return None
        slot = last_slot(settings, datetime.fromtimestamp(now))
        if slot is None:
            return None
        planned, first, last = slot
        if not settings["schedule_last"]:       # first run: start from now on
            self._data.save_setting("schedule_last", int(now))
            return None
        if planned.timestamp() <= int(settings["schedule_last"]):
            return None
        kind = settings["schedule_format"] if settings["schedule_format"] in FORMATS else "pdf"
        options = builder.Options("custom", (first, last), "hour" if first == last else "day")
        report = self._data.ask(builder.build, options, now)
        if report is None:
            return None
        if not report.total:        # e.g. the PC was off all week
            self._data.save_setting("schedule_last", int(now))
            return None
        try:
            place = folder(settings)
            os.makedirs(place, exist_ok=True)
            path = place / builder.file_name(report, kind)
            exporters.export(self._data, report, path)
        except Exception as exc:
            log.exception("Scheduled report failed")
            self._not_before = now + RETRY_SECONDS
            return False, f"The scheduled report could not be saved. {exc}"
        self._data.save_setting("schedule_last", int(now))
        return True, (f"Your {NAMES[settings['schedule_every']]} report is ready: "
                      f"{formatting.size(report.total)} used.\n{path}")
