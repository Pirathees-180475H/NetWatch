"""Screen 4: totals and charts for any period, exports and scheduled reports."""
import os
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QTime
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QLineEdit, QSizePolicy, QTimeEdit, QVBoxLayout, QWidget)

from netwatch.db import reports
from netwatch.reports import builder, exporters, scheduler
from netwatch.reports.builder import Options, Report
from netwatch.ui import formatting, theme
from netwatch.ui.data import DataSource, Snapshot
from netwatch.ui.widgets.bar_chart import ReportBars
from netwatch.ui.widgets.common import ElidedLabel, button, card, label
from netwatch.ui.widgets.controls import (DateRangeDialog, Page, TwoColumns, dialog_buttons)

REFRESH_SECONDS = 10
HOUR_COLOR, PEAK_COLOR = "#3A6FB5", "#7DB8FF"
FILE_TYPES = {"csv": "CSV file (*.csv)", "xlsx": "Excel workbook (*.xlsx)",
              "pdf": "PDF document (*.pdf)"}


def choice(options: dict, width: int, name: str) -> QComboBox:
    """A drop-down whose items carry a key next to their text."""
    box = QComboBox()
    for key, text in options.items():
        box.addItem(text, key)
    box.setMinimumWidth(min(width, 95))
    box.setMaximumWidth(width)
    box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    box.setAccessibleName(name)
    return box


def legend(text: str, color: str) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(6)
    square = QFrame()
    square.setFixedSize(10, 10)
    square.setStyleSheet(f"background: {color}; border-radius: 2px")
    row.addWidget(square)
    row.addWidget(label(text, "small"))
    return row


class Total(QFrame):
    """One of the four cards at the top."""

    def __init__(self, caption: str):
        super().__init__()
        self.setProperty("kind", "card")
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 14, 16, 14)
        box.setSpacing(4)
        self.number, self.note = label("–"), label("", "small")
        self.number.setFont(theme.mono(22))
        for part in (label(caption, "small"), self.number, self.note):
            box.addWidget(part)
        box.addStretch()

    def show_value(self, number: str, note="", color=theme.TEXT) -> None:
        self.number.setText(number)
        self.number.setStyleSheet(f"color: {color}")
        self.note.setText(note)
        self.note.setVisible(bool(note))


class ReportsPage(Page):
    def __init__(self, data: DataSource):
        super().__init__("Reports")
        self._data = data
        self._settings: dict = {}
        self._report: Report | None = None
        self._custom = None
        self._next_refresh = 0.0
        self._exports = []
        for text, kind, extension in (("Export CSV", "secondary", "csv"),
                                      ("Export Excel", "secondary", "xlsx"),
                                      ("Export PDF", "primary", "pdf")):
            b = button(text, kind, lambda e=extension: self._export(e))
            b.setEnabled(False)
            self._exports.append(b)
            self.header.addWidget(b)
        self.box.addWidget(self._build_saved())
        self.box.addWidget(self._build_filters())
        self.box.addLayout(self._build_totals())
        self.box.addWidget(TwoColumns(self._build_usage(), self._build_hours(), (598, 400)))
        self.box.addWidget(self._build_schedule())
        self.box.addStretch(1)

    # --- building the screen ------------------------------------------------

    def _build_saved(self):
        """Appears after an export, with a button to find the file."""
        self._saved = QFrame()
        self._saved.setProperty("kind", "alert-info")
        row = QHBoxLayout(self._saved)
        row.setContentsMargins(14, 8, 8, 8)
        self._saved_text = ElidedLabel()
        row.addWidget(self._saved_text, 1)
        self._saved_path: Path | None = None
        self._show_file = button("Show in folder", on_click=self._open_folder)
        row.addWidget(self._show_file)
        row.addWidget(button("Close", on_click=self._saved.hide))
        self._saved.hide()
        return self._saved

    def _build_filters(self):
        frame = QFrame()
        frame.setProperty("kind", "card")
        row = QHBoxLayout(frame)
        row.setContentsMargins(16, 14, 16, 14)
        row.setSpacing(14)
        self._period = choice(builder.PERIODS, 160, "Period")
        self._group = choice(builder.GROUPS, 120, "Group by")
        self._app = choice({None: "All apps"}, 150, "App")
        self._network = choice({None: "All networks"}, 150, "Network")
        self._direction = choice(builder.DIRECTIONS, 120, "Direction")
        for caption, box in (("Period", self._period), ("Group by", self._group),
                             ("App", self._app), ("Network", self._network),
                             ("Direction", self._direction)):
            column = QVBoxLayout()
            column.setSpacing(6)
            column.addWidget(label(caption, "small"))
            column.addWidget(box)
            row.addLayout(column, box.maximumWidth())
            # "activated" means chosen by you, not filled in by the program.
            box.activated.connect(self._choose_period if box is self._period else self.refresh)
        # Long app names must not widen the window.
        for box in (self._app, self._network):
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(6)
            box.view().setMinimumWidth(260)
        row.addStretch()
        return frame

    def _build_totals(self):
        row = QHBoxLayout()
        row.setSpacing(14)
        self._total, self._average = Total("Total used"), Total("Daily average")
        self._busiest, self._projected = Total("Busiest day"), Total("Projected for cycle")
        for part in (self._total, self._average, self._busiest, self._projected):
            row.addWidget(part, 1)
        return row

    def _build_usage(self):
        frame, box = card((18, 16, 18, 16), 10)
        top = QHBoxLayout()
        top.setSpacing(16)
        self._usage_title = label("Usage per day", "heading")
        top.addWidget(self._usage_title)
        top.addStretch()
        top.addLayout(legend("Download", theme.DOWN))
        top.addLayout(legend("Upload", theme.UP))
        box.addLayout(top)
        self._bars = ReportBars("Download and upload per period, stacked", 226)
        box.addWidget(self._bars)
        return frame

    def _build_hours(self):
        frame, box = card((18, 16, 18, 16), 10)
        box.addWidget(label("By hour of day", "heading"))
        self._hours = ReportBars("Usage by hour of the day", 166)
        box.addWidget(self._hours)
        self._hours_note = label("", color="#B8C0CC")
        self._hours_note.setWordWrap(True)
        box.addWidget(self._hours_note)
        return frame

    def _build_schedule(self):
        frame = QFrame()
        frame.setProperty("kind", "card")
        row = QHBoxLayout(frame)
        row.setContentsMargins(18, 16, 18, 16)
        row.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(4)
        texts.addWidget(label("Scheduled reports", "heading"))
        self._schedule = ElidedLabel("muted")
        texts.addWidget(self._schedule)
        row.addLayout(texts, 1)
        row.addWidget(button("Edit schedule", on_click=self._edit_schedule))
        return frame

    # --- showing data -------------------------------------------------------

    def show_data(self, s: Snapshot) -> None:
        self._settings = s.settings
        self._schedule.set_full_text(scheduler.describe(s.settings))
        if time.monotonic() >= self._next_refresh:
            self.refresh()

    def options(self) -> Options:
        network = self._network.currentData()
        return Options(self._period.currentData(), self._custom, self._group.currentData(),
                       self._app.currentData(), network,
                       self._network.currentText() if network else None,
                       self._direction.currentData())

    def refresh(self) -> None:
        if not self._settings:
            return
        started = time.monotonic()
        self._fill(self._app, [(n, n) for n in self._data.ask(reports.app_names, default=[])])
        self._fill(self._network, [(n["id"], n["name"])
                                   for n in self._data.ask(reports.networks, default=[])])
        self._report = r = self._data.ask(builder.build, self.options(), time.time())
        if r:
            self._show_report(r)
        for b in self._exports:
            b.setEnabled(bool(r and r.total))
            b.setToolTip("" if r and r.total else "There is no usage in this period to export")
        took = time.monotonic() - started
        self._next_refresh = time.monotonic() + max(REFRESH_SECONDS, 20 * took)

    @staticmethod
    def _fill(box: QComboBox, items: list) -> None:
        """Update a list without losing what you selected."""
        if [box.itemData(i) for i in range(1, box.count())] == [key for key, _ in items]:
            return
        chosen = box.currentData()
        while box.count() > 1:
            box.removeItem(1)
        for key, text in items:
            box.addItem(text, key)
        box.setCurrentIndex(max(0, box.findData(chosen)))

    def _show_report(self, r: Report) -> None:
        self.subtitle.set_full_text(r.title)
        self._total.show_value(formatting.size(r.total))
        self._average.show_value(formatting.size(r.daily_average))
        if r.busiest:
            self._busiest.show_value(formatting.day(r.busiest[0]), formatting.size(r.busiest[1]))
        else:
            self._busiest.show_value("–")
        self._projected.show_value(
            "–" if r.projected is None else formatting.size(r.projected), r.projected_note,
            theme.UP if r.over_cap else theme.TEXT)

        group = r.options.group
        self._usage_title.setText(f"Usage per {group}")
        n = len(r.buckets)
        step = max(1, -(-n // (10 if group in ("hour", "week") else 11)))
        if group == "day" and n <= 33:
            step = 3 if n > 11 else 1
        labels = [(i, self._bar_label(b.start, group, n)) for i, b in enumerate(r.buckets)
                  if i % step == 0]
        self._bars.set_bars(
            [([b.down for b in r.buckets], [theme.DOWN] * n),
             ([b.up for b in r.buckets], [theme.UP] * n)], labels,
            [f"{builder.bucket_label(b.start, group, long=True)}\n"
             f"↓ {formatting.size(b.down)}\n↑ {formatting.size(b.up)}" for b in r.buckets])
        peak = builder.busiest_hours(r.hours)
        light = () if peak is None else (peak, (peak + 1) % 24)
        self._hours.set_bars(
            [(r.hours, [PEAK_COLOR if h in light else HOUR_COLOR for h in range(24)])],
            [(h, f"{h:02}") for h in range(0, 24, 3)],
            [f"{h:02}:00 – {(h + 1) % 24:02}:00\n{formatting.size(n)}" for h, n in enumerate(r.hours)])
        self._hours_note.setText(r.hours_note)

    @staticmethod
    def _bar_label(start: datetime, group: str, n: int) -> str:
        if group == "hour" and n > 24:
            return formatting.day(start)        # several days: the date says more
        if group == "day" and (n > 33 or start.day == 1 and n > 11):
            return formatting.day(start)
        return builder.bucket_label(start, group)

    # --- your choices -------------------------------------------------------

    def _choose_period(self) -> None:
        if self._period.currentData() == "custom":
            today = datetime.now().date()
            first, last = self._custom or (today - timedelta(days=29), today)
            dialog = DateRangeDialog(self, first, last)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._custom = dialog.dates()
            elif self._custom is None:
                self._period.setCurrentIndex(0)
        self.refresh()

    def _export(self, extension: str) -> None:
        self.refresh()      # the newest numbers
        if not self._report:
            return
        folder = scheduler.folder({"schedule_folder": ""})
        start = folder if folder.exists() else folder.parent
        name, _ = QFileDialog.getSaveFileName(
            self, "Export report", str(start / builder.file_name(self._report, extension)),
            FILE_TYPES[extension])
        if name:
            path = Path(name)
            if path.suffix.lower() != "." + extension:
                path = path.with_name(path.name + "." + extension)
            self.save_report(path)

    def save_report(self, path: Path) -> None:
        try:
            exporters.export(self._data, self._report, path)
        except PermissionError:
            self._show_saved(None, f"Could not save {path.name}. If it is open in another "
                                   "program, close it there and try again.")
        except Exception as exc:
            self._show_saved(None, f"Could not save {path.name}: {exc}")
        else:
            self._show_saved(path, f"Saved to {path}")

    def _show_saved(self, path: Path | None, text: str) -> None:
        self._saved.setProperty("kind", "alert-info" if path else "banner")
        self._saved.style().polish(self._saved)
        self._saved_path = path
        self._show_file.setVisible(path is not None)
        self._saved_text.set_full_text(text)
        self._saved.show()

    def _open_folder(self) -> None:
        if self._saved_path:
            # Explorer needs the path in quotes directly after "/select,".
            subprocess.Popen(f'explorer /select,"{os.path.normpath(self._saved_path)}"')

    def _edit_schedule(self) -> None:
        dialog = ScheduleDialog(self, self._settings)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            # Counting from now: a changed schedule must not fire for the past.
            values = dialog.values() | {"schedule_last": int(time.time())}
            if self._data.save_settings(values):
                self._settings = {**self._settings, **values}
                self._schedule.set_full_text(scheduler.describe(self._settings))
            else:
                self._show_saved(None, "Could not save the schedule. Please try again.")


class ScheduleDialog(QDialog):
    def __init__(self, parent: QWidget, settings: dict):
        super().__init__(parent)
        self.setWindowTitle("Scheduled reports")
        form = QFormLayout(self)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(12)
        self._every = choice(scheduler.EVERY, 200, "How often")
        self._weekday = choice(dict(enumerate(scheduler.WEEKDAYS)), 200, "Day of the week")
        self._format = choice(scheduler.FORMATS, 200, "File type")
        self._time = QTimeEdit(QTime(scheduler.clock(settings).hour,
                                     scheduler.clock(settings).minute))
        self._time.setDisplayFormat("HH:mm")
        self._folder = QLineEdit(str(scheduler.folder(settings)))
        self._folder.setMinimumWidth(300)
        self._default = str(scheduler.folder({"schedule_folder": ""}))
        self._every.setCurrentIndex(max(0, self._every.findData(settings["schedule_every"])))
        self._weekday.setCurrentIndex(scheduler.weekday(settings))
        self._format.setCurrentIndex(max(0, self._format.findData(settings["schedule_format"])))
        place = QHBoxLayout()
        place.addWidget(self._folder, 1)
        place.addWidget(button("Browse…", on_click=self._browse))
        for caption, field in (("Make a report", self._every), ("On", self._weekday),
                               ("At", self._time), ("As", self._format), ("Save to", place)):
            form.addRow(caption, field)
        note = label("Each report covers the day, week or month before it. If the PC is off at "
                     "that time, the report is made when NetWatch next starts.", "small")
        note.setWordWrap(True)
        form.addRow(note)
        form.addRow(dialog_buttons(self, "Save"))
        self._every.currentIndexChanged.connect(self._enable)
        self._form = form
        self._enable()

    def _enable(self) -> None:
        on = self._every.currentData() != "off"
        self._weekday.setEnabled(self._every.currentData() == "week")
        for field in (self._time, self._format, self._folder):
            field.setEnabled(on)

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Folder for reports", self._folder.text())
        if chosen:
            self._folder.setText(os.path.normpath(chosen))

    def values(self) -> dict:
        folder = self._folder.text().strip()
        return {"schedule_every": self._every.currentData(),
                "schedule_weekday": self._weekday.currentData(),
                "schedule_time": self._time.time().toString("HH:mm"),
                "schedule_format": self._format.currentData(),
                "schedule_folder": "" if folder == self._default else folder}
