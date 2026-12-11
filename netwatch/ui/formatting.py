"""Turns raw numbers into the text shown on screen."""
from datetime import datetime, timedelta

from PySide6.QtCore import QLocale


def split_size(n: float) -> tuple[str, str]:
    """1_420_000_000 -> ("1.42", "GB"). Uses 1 GB = 1000 MB, like data plans do."""
    if n < 1000:
        return f"{n:.0f}", "B"
    if n < 999_500:
        return f"{n / 1e3:.0f}", "KB"
    if n < 999_500_000:
        return f"{n / 1e6:.{1 if n < 9.95e6 else 0}f}", "MB"
    return f"{n / 1e9:.{2 if n < 9.995e9 else 1}f}", "GB"


def size(n: float) -> str:
    return " ".join(split_size(n))


def split_speed(bytes_per_s: float, units: str) -> tuple[str, str]:
    """("4.2", "MB/s"), or ("33.6", "Mbps") if you chose bits in the settings."""
    if units == "Mbps":
        bits = bytes_per_s * 8
        if bits < 99_500:
            return f"{bits / 1e3:.0f}", "Kbps"
        return f"{bits / 1e6:.1f}", "Mbps"
    if bytes_per_s < 99_500:
        return f"{bytes_per_s / 1e3:.0f}", "KB/s"
    return f"{bytes_per_s / 1e6:.1f}", "MB/s"


def speed(bytes_per_s: float, units: str) -> str:
    return " ".join(split_speed(bytes_per_s, units))


def tray_speed(bytes_per_s: float, units: str) -> str:
    """At most three characters, because the tray icon is tiny."""
    n = bytes_per_s * (8 if units == "Mbps" else 1)
    if n < 99_500:
        return f"{n / 1e3:.0f}K"
    if n < 9.95e6:
        return f"{n / 1e6:.1f}"
    return f"{n / 1e6:.0f}"


def country(code: str | None) -> str:
    """"SG" -> "Singapore"."""
    if not code:
        return "–"
    territory = QLocale.codeToTerritory(code)
    if territory == QLocale.Country.AnyTerritory:
        return code
    return QLocale.territoryToString(territory)


def protocol(name: str, port: int) -> str:
    """UDP on port 443 is QUIC, which browsers use for modern websites."""
    return "QUIC" if name == "UDP" and port == 443 else name


def day(d) -> str:
    """"5 Dec". Windows has no strftime code for a day without a leading zero."""
    return f"{d.day} {d:%b}"


def last_active(ts: int, now: float) -> str:
    """"Now", "12 min ago", "2 h ago", "Today 13:40", "Yesterday" or "5 Dec"."""
    seconds = now - ts
    if seconds < 120:       # ts is the start of a minute, so allow one extra
        return "Now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    then, today = datetime.fromtimestamp(ts), datetime.fromtimestamp(now).date()
    if then.date() == today:
        return f"{int(seconds // 3600)} h ago" if seconds < 4 * 3600 else f"Today {then:%H:%M}"
    if then.date() == today - timedelta(days=1):
        return "Yesterday"
    return day(then)


def two_hours(start: int) -> str:
    """21 -> "9–11 PM", 23 -> "11 PM – 1 AM"."""
    end = (start + 2) % 24

    def clock(h):
        return str(h % 12 or 12), "AM" if h < 12 else "PM"
    (a, a_half), (b, b_half) = clock(start), clock(end)
    return f"{a}–{b} {b_half}" if a_half == b_half else f"{a} {a_half} – {b} {b_half}"
