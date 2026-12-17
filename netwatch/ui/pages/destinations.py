"""Screen 3: where your data goes, by domain, IP address, country or provider."""
import time
from collections import Counter
from datetime import datetime, timedelta

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from netwatch import domains
from netwatch.db import usage
from netwatch.db.usage import Destination
from netwatch.ui import formatting, theme
from netwatch.ui.data import DataSource, Snapshot
from netwatch.ui.pages.apps import font
from netwatch.ui.widgets.common import ElidedLabel, ProgressBar, card, label
from netwatch.ui.widgets.controls import Page, Segmented, TwoColumns
from netwatch.ui.widgets.data_table import Column, DataTable

REFRESH_SECONDS = 15
MAX_ROWS = 100
GROUPS = [("domain", "Domain"), ("ip", "IP address"), ("country", "Country"),
          ("provider", "Provider")]
SOFT = "#B8C0CC"


class CountryBar(QWidget):
    """Country name, amount, and a bar for its share of all traffic."""

    def __init__(self):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        row = QHBoxLayout()
        self.name, self.amount = ElidedLabel(), label()
        self.amount.setFont(theme.mono(13))
        row.addWidget(self.name, 1)
        row.addWidget(self.amount)
        self.bar = ProgressBar(warn=False)
        box.addLayout(row)
        box.addWidget(self.bar)


class DestinationsPage(Page):
    def __init__(self, data: DataSource):
        super().__init__("Destinations")
        self._data = data
        self._settings: dict = {}
        self._by = "domain"
        self._raw: list = []
        self._groups: list[Destination] = []
        self._selected = None           # (key, named)
        self._range = (0, 0)
        self._next_refresh = 0.0

        tabs = Segmented(GROUPS, "Group by", "domain")
        tabs.chosen.connect(self._choose_group)
        self.header.addWidget(tabs)
        side = QWidget()
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        column.addWidget(self._build_countries())
        column.addWidget(self._build_details())
        self.box.addWidget(TwoColumns(self._build_table(), side))
        self.box.addStretch()

    # --- building the screen ------------------------------------------------

    def _build_table(self):
        frame, box = card((6, 14, 6, 6), 8)
        top = QHBoxLayout()
        top.setContentsMargins(12, 0, 12, 0)
        top.setSpacing(8)
        top.addWidget(label("Search", "small"))
        self._search = QLineEdit()
        self._search.setPlaceholderText("Domain, IP or provider")
        self._search.setAccessibleName("Search by domain, IP or provider")
        self._search.setClearButtonEnabled(True)
        self._search.setMaximumWidth(240)
        self._search.textChanged.connect(self._show_rows)
        top.addWidget(self._search, 1)
        top.addStretch()
        box.addLayout(top)
        self._table = DataTable([
            Column("Domain", 28, self._title, paint=self._paint_title),
            Column("Provider", 20, self._second, color=SOFT),
            Column("Used by", 22, lambda g: g.used_by, color=SOFT),
            Column("Down", 15, lambda g: formatting.size(g.down), right=True, color=theme.DOWN),
            Column("Up", 15, lambda g: formatting.size(g.up), right=True, color=theme.UP),
        ], "Destinations", key=lambda g: (g.key, g.named))
        self._table.row_chosen.connect(self._choose_row)
        box.addWidget(self._table)
        self._note = label("", "small")
        self._note.setContentsMargins(12, 10, 12, 10)
        self._note.setWordWrap(True)
        box.addWidget(self._note)
        return frame

    def _title(self, g: Destination) -> str:
        if self._by == "country" and g.named:
            return formatting.country(g.key)
        return g.key

    def _second(self, g: Destination) -> str:
        """Provider, except when grouping by provider: then the main country."""
        return formatting.country(g.country) if self._by == "provider" else g.provider or "–"

    def _paint_title(self, p: QPainter, box, g: Destination) -> None:
        side = Qt.AlignmentFlag.AlignVCenter
        p.setFont(font(13, QFont.Weight.Medium))
        p.setPen(QColor(theme.TEXT if g.named else theme.MUTED))
        extra = " (no name)" if self._by == "domain" and not g.named else ""
        text = p.fontMetrics().elidedText(self._title(g), Qt.TextElideMode.ElideRight, box.width())
        p.drawText(box, side, text)
        if extra:
            used = p.fontMetrics().horizontalAdvance(text)
            p.setFont(font(13))
            p.drawText(box.adjusted(used, 0, 0, 0), side, extra)

    def _build_countries(self):
        frame, box = card((18, 16, 18, 16), 12)
        box.addWidget(label("By country", "heading"))
        self._countries = [CountryBar() for _ in range(5)]
        for bar in self._countries:
            box.addWidget(bar)
        self._country_note = label("", "small")
        self._country_note.setWordWrap(True)
        box.addWidget(self._country_note)
        return frame

    def _build_details(self):
        frame, box = card((18, 16, 18, 16), 10)
        self._heading = ElidedLabel("heading")
        self._about = label(color=SOFT)
        self._about.setWordWrap(True)
        box.addWidget(self._heading)
        box.addWidget(self._about)
        chips = QHBoxLayout()
        chips.setSpacing(8)
        self._chips = [label("", "chip") for _ in range(3)]
        for chip in self._chips:
            chips.addWidget(chip)
        chips.addStretch()
        box.addLayout(chips)
        return frame

    # --- showing data -------------------------------------------------------

    def show_data(self, s: Snapshot) -> None:
        self._settings = s.settings
        started = time.monotonic()
        if started >= self._next_refresh:
            self.refresh()
            # With very much data, refresh less often so the window stays smooth.
            now = time.monotonic()
            self._next_refresh = max(self._next_refresh, now + 20 * (now - started))

    def refresh(self) -> None:
        if not self._settings:
            return
        self._next_refresh = time.monotonic() + REFRESH_SECONDS
        self._range = self._data.period("cycle", self._settings)
        first = datetime.fromtimestamp(self._range[0])
        last = datetime.fromtimestamp(self._range[1]) - timedelta(days=1)
        self.subtitle.set_full_text("Where your data goes · billing cycle "
                                    f"{formatting.day(first)} – {formatting.day(last)}")
        self._raw = self._data.ask(usage.destination_rows, *self._range, default=[])
        self._show_countries()
        self._regroup()

    def _show_countries(self) -> None:
        totals = Counter()
        for r in self._raw:
            totals[r["country"]] += r["down"] + r["up"]
        everything = sum(totals.values())
        unknown = totals.pop(None, 0)
        ranked = totals.most_common()
        shown = [(formatting.country(code), total) for code, total in ranked[:4]]
        rest = unknown + sum(total for _, total in ranked[4:])
        if ranked and rest:
            shown.append(("Other", rest))
        for i, bar in enumerate(self._countries):
            bar.setVisible(i < len(shown))
            if i < len(shown):
                name, total = shown[i]
                bar.name.set_full_text(name)
                bar.amount.setText(formatting.size(total))
                bar.bar.set_value(total / everything)
        note = ""
        if not ranked:
            note = "No traffic recorded in this billing cycle."
            if everything:
                note = ("Countries are unknown. "
                        + (self._settings.get("status.geo_error")
                           or "They appear once the GeoLite2 files are in place."))
        self._country_note.setText(note)
        self._country_note.setVisible(bool(note))

    def _regroup(self) -> None:
        self._groups = usage.group_destinations(self._raw, self._by)
        self._show_rows()

    def _matches(self, g: Destination, wanted: str) -> bool:
        texts = [self._title(g), *g.names, *g.providers, *g.ips]
        return any(wanted in t.lower() for t in texts)

    def _show_rows(self) -> None:
        wanted = self._search.text().strip().lower()
        rows = [g for g in self._groups if self._matches(g, wanted)] if wanted else self._groups
        if self._selected not in [(g.key, g.named) for g in self._groups]:
            self._selected = (rows[0].key, rows[0].named) if rows else None
        self._table.select(self._selected)
        self._table.set_rows(rows[:MAX_ROWS])
        note = ""
        if not self._groups:
            note = "No internet use recorded in this billing cycle."
        elif not rows:
            note = f"Nothing matches “{self._search.text().strip()}”."
        elif len(rows) > MAX_ROWS:
            note = f"Showing the {MAX_ROWS} biggest of {len(rows):,}. Use Search to find others."
        self._note.setText(note)
        self._note.setVisible(bool(note))
        self._show_details()

    def _show_details(self) -> None:
        g = next((g for g in self._groups if (g.key, g.named) == self._selected), None)
        chips = []
        if g is None:
            self._heading.set_full_text("Selected")
            self._about.setText("Select a destination to see its details.")
        else:
            self._heading.set_full_text(f"Selected: {self._title(g)}")
            self._about.setText(self._describe(g))
            for name, share in self._data.ask(usage.protocol_shares, g.ips, *self._range,
                                              default=[])[:2]:
                percent = round(share * 100)
                chips.append(f"{name} {percent}%" if percent else f"{name} <1%")
            peak = self._data.ask(usage.peak_hour, g.ips, *self._range)
            if peak is not None:
                chips.append("Peak " + formatting.two_hours(peak))
        for i, chip in enumerate(self._chips):
            chip.setVisible(i < len(chips))
            chip.setText(chips[i] if i < len(chips) else "")

    def _describe(self, g: Destination) -> str:
        """For example: Google LLC. 23 IP addresses seen, mostly 142.250.4.0/24."""
        parts = []
        if self._by == "ip":
            if g.names:
                parts.append(f"{', '.join(sorted(g.names))}.")
            where = [w for w in (g.provider, formatting.country(g.country) if g.country else None)
                     if w]
            parts.append(f"{', '.join(where)}." if where else "Owner and country unknown.")
            return " ".join(parts)
        if self._by != "provider" and g.provider:
            parts.append(f"Mainly {g.provider}." if len(g.providers) > 1 else f"{g.provider}.")
        blocks = Counter()
        for ip, total in g.ips.items():
            blocks[domains.subnet(ip)] += total
        block = blocks.most_common(1)[0][0]
        n = len(g.ips)
        where = f" ({formatting.country(g.country)})" if g.country and self._by != "country" else ""
        if n == 1:
            parts.append(f"1 IP address seen: {next(iter(g.ips))}{where}.")
        else:
            joiner = "all in" if len(blocks) == 1 else "mostly"
            parts.append(f"{n:,} IP addresses seen, {joiner} {block}{where}.")
        return " ".join(parts)

    # --- your choices -------------------------------------------------------

    def _choose_row(self, g: Destination) -> None:
        self._selected = (g.key, g.named)
        self._show_details()

    def _choose_group(self, by: str) -> None:
        self._by = by
        self._selected = None
        self._table.set_title(0, dict(GROUPS)[by])
        self._table.set_title(1, "Country" if by == "provider" else "Provider")
        self._regroup()
