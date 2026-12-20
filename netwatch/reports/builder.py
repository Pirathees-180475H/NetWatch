"""Works out everything a report shows. The screen and all exports use this,
so they always show the same numbers."""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from netwatch.db import models, queries, reports, usage
from netwatch.db.reports import Bucket, Filters
from netwatch.ui import formatting
from netwatch.ui.data import cycle_day, plan_cap_bytes

PERIODS = {"cycle": "This billing cycle", "today": "Today", "week": "Last 7 days",
           "month": "Last month", "custom": "Custom range"}
GROUPS = {"day": "Day", "hour": "Hour", "week": "Week", "month": "Month"}
GROUP_TITLES = {"day": "Daily", "hour": "Hourly", "week": "Weekly", "month": "Monthly"}
DIRECTIONS = {"both": "Both", "down": "Download", "up": "Upload"}


@dataclass
class Options:
    """What you choose at the top of the Reports screen."""
    period: str = "cycle"
    custom: tuple[date, date] | None = None
    group: str = "day"
    app: str | None = None
    network_id: int | None = None
    network: str | None = None      # its name, for display only
    direction: str = "both"


@dataclass
class Report:
    options: Options
    filters: Filters
    first_day: date
    last_day: date
    made: datetime
    buckets: list[Bucket] = field(default_factory=list)
    hours: list[int] = field(default_factory=lambda: [0] * 24)
    apps: list = field(default_factory=list)        # (name, down, up)
    down: int = 0
    up: int = 0
    daily_average: float = 0
    busiest: tuple[date, int] | None = None
    projected: float | None = None
    projected_note: str = ""
    over_cap: bool = False
    hours_note: str = ""

    @property
    def total(self) -> int:
        return self.down + self.up

    @property
    def dates(self) -> str:
        """"1 Dec – 18 Dec 2026\""""
        a, b = self.first_day, self.last_day
        if a == b:
            return f"{formatting.day(b)} {b.year}"
        year = f" {a.year}" if a.year != b.year else ""
        return f"{formatting.day(a)}{year} – {formatting.day(b)} {b.year}"

    @property
    def title(self) -> str:
        return f"{GROUP_TITLES[self.options.group]} usage · {self.dates}"

    @property
    def filter_text(self) -> str:
        o = self.options
        direction = "download and upload" if o.direction == "both" \
            else DIRECTIONS[o.direction].lower() + " only"
        return f"{o.app or 'All apps'} · {o.network or 'All networks'} · {direction}"


def period_bounds(options: Options, settings: dict, now: float) -> tuple[int, int]:
    if options.period == "month":
        today = datetime.fromtimestamp(now).date()
        first = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        return usage.midnight(first), usage.midnight(today.replace(day=1))
    cycle = queries.cycle_bounds(now, cycle_day(settings))[:2]
    return usage.period(options.period, now, cycle, options.custom)


def build(conn, options: Options, now: float) -> Report:
    settings = models.get_settings(conn)
    start, end = period_bounds(options, settings, now)
    end = max(start + 1, min(end, models.day_start(now) + reports.DAY))     # not the future
    if options.group == "hour":
        end = max(start + 1, min(end, models.hour_start(now) + reports.HOUR))
    f = Filters(start, end, options.app, options.network_id, options.direction)
    rows = reports.hourly(conn, f)
    first = reports.first_hour(conn)
    r = Report(options, f, datetime.fromtimestamp(start).date(),
               datetime.fromtimestamp(end - 1).date(), datetime.fromtimestamp(now))
    r.buckets = reports.buckets(rows, options.group, start, end)
    r.hours = reports.by_hour_of_day(rows)
    r.apps = reports.app_totals(conn, f)
    r.down, r.up = sum(x[1] for x in rows), sum(x[2] for x in rows)
    r.daily_average = r.total / reports.days_with_data(start, end, first, now)
    days = reports.buckets(rows, "day", start, end)
    if r.total:
        busiest = max(days, key=lambda b: b.total)
        r.busiest = busiest.start.date(), busiest.total
    r.hours_note = hours_note(r.hours, settings)
    _project(conn, r, settings, now, first)
    return r


def _project(conn, r: Report, settings, now, first) -> None:
    """The current billing cycle of the whole plan, whatever the filters are."""
    start, end, _ = queries.cycle_bounds(now, cycle_day(settings))
    cap = plan_cap_bytes(settings)
    r.projected = reports.projection(queries.plan_usage(conn, start, end), now, start, end, first)
    if r.projected is None:
        r.projected_note = "Needs a full day of data"
    elif not cap:
        r.projected_note = "No data cap set"
    else:
        r.over_cap = r.projected > cap
        r.projected_note = f"{'Over' if r.over_cap else 'Within'} your {cap / 1e9:g} GB cap"


def busiest_hours(hours: list[int]) -> int | None:
    """First hour of the busiest two hours in a row."""
    if not any(hours):
        return None
    return max(range(24), key=lambda h: (hours[h] + hours[(h + 1) % 24], hours[h]))


def hours_note(hours: list[int], settings) -> str:
    peak = busiest_hours(hours)
    if peak is None:
        return "No usage in this period."
    chosen = reports.parse_hours(settings["offpeak_hours"]) \
        if settings["plan_offpeak"] == "1" else None
    first, last = chosen or (0, 8)
    share = sum(hours[h] for h in range(24) if reports.is_off_peak(h, (first, last))) / sum(hours)
    return (f"Peak hours {formatting.two_hours(peak)}. {share:.0%} of usage happens between "
            f"{_clock(first)} and {_clock(last)}{' (off-peak)' if chosen else ''}.")


def _clock(hour: int) -> str:
    if hour in (0, 12):
        return "midnight" if hour == 0 else "noon"
    return f"{hour % 12} {'AM' if hour < 12 else 'PM'}"


def bucket_label(start: datetime, group: str, long=False) -> str:
    """The text under a bar, or a fuller one for tables."""
    if group == "hour":
        return f"{formatting.day(start)} {start:%H:%M}" if long else f"{start:%H:%M}"
    if group == "month":
        return f"{start:%b} {start.year}" if long else f"{start:%b}"
    if group == "week":
        end = start + timedelta(days=6)
        return f"{formatting.day(start)} – {formatting.day(end)}" if long else formatting.day(start)
    return f"{start:%a} {formatting.day(start)}" if long else str(start.day)


def file_name(r: Report, extension: str) -> str:
    return f"NetWatch {r.first_day.isoformat()} to {r.last_day.isoformat()}.{extension}"
