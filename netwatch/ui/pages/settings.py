"""Screen 5: data plan, alerts, general settings, networks and data."""
import os
import time
from datetime import datetime

from PySide6.QtCore import QEvent, QLocale, QObject, Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLineEdit,
                               QMessageBox, QSpinBox, QVBoxLayout, QWidget)

from netwatch import autostart, firewall
from netwatch.db import models, reports
from netwatch.ui import formatting
from netwatch.ui.data import DataSource, Snapshot
from netwatch.ui.elevate import AdminJob
from netwatch.ui.widgets.common import ElidedLabel, button, card, label
from netwatch.ui.widgets.controls import Page, TwoColumns

LIST_SECONDS = 5
UNITS = {"MB/s": "MB/s, GB", "Mbps": "Mbps, GB"}
RETENTION = {"30": "30 days", "90": "90 days", "365": "1 year"}


class NoWheel(QObject):
    """Scrolling the page must not change the number under the mouse."""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Wheel:
            event.ignore()
            return True
        return False


def confirm(parent, title: str, question: str, detail: str, yes: str) -> bool:
    """Ask before something serious. Cancel is the default."""
    box = QMessageBox(QMessageBox.Icon.Warning, title, question, parent=parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setInformativeText(detail)
    go = box.addButton(yes, QMessageBox.ButtonRole.DestructiveRole)
    cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
    go.setProperty("kind", "danger")
    cancel.setProperty("kind", "secondary")
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is go


class SettingsPage(Page):
    def __init__(self, data: DataSource):
        super().__init__("Limits & settings")
        self.subtitle.set_full_text("Data plan, alerts and how NetWatch runs")
        self._data = data
        self._alive = False
        self._loading = False
        self._dirty = False
        self._loaded: dict | None = None        # the settings now in the form
        self._autostart = False
        self._next_lists = 0.0
        self._network_boxes: dict[int, QCheckBox] = {}
        self._shown_lists = None
        self._no_wheel = NoWheel(self)

        self._save = button("Save changes", "primary", self.save)
        self.header.addWidget(self._save)
        self._message = QFrame()
        row = QHBoxLayout(self._message)
        row.setContentsMargins(14, 10, 14, 10)
        self._message_text = label()
        self._message_text.setWordWrap(True)
        row.addWidget(self._message_text)
        self._message.hide()
        self.box.addWidget(self._message)

        left, right = QWidget(), QWidget()
        for column, parts in ((left, (self._build_plan(), self._build_alerts())),
                              (right, (self._build_general(), self._build_networks(),
                                       self._build_blocked(), self._build_data()))):
            box = QVBoxLayout(column)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(16)
            for part in parts:
                box.addWidget(part)
        self.box.addWidget(TwoColumns(left, right, (518, 480)))
        self.box.addStretch(1)
        self._set_dirty(False)

    # --- building blocks ----------------------------------------------------

    def _check(self, text: str) -> QCheckBox:
        box = QCheckBox(text)
        box.toggled.connect(self._edited)
        return box

    def _number(self, name: str, empty: str) -> QLineEdit:
        """A number that may stay empty."""
        field = QLineEdit()
        field.setPlaceholderText(empty)
        field.setAccessibleName(name)
        check = QDoubleValidator(0, 1_000_000, 2)
        check.setNotation(QDoubleValidator.Notation.StandardNotation)
        check.setLocale(QLocale.c())        # always "1.5", never "1,5"
        check.setParent(field)
        field.setValidator(check)
        field.textEdited.connect(self._edited)
        return field

    def _choice(self, options: dict, name: str) -> QComboBox:
        box = QComboBox()
        for key, text in options.items():
            box.addItem(text, key)
        box.setAccessibleName(name)
        box.installEventFilter(self._no_wheel)
        box.currentIndexChanged.connect(self._edited)
        return box

    @staticmethod
    def _pair(*fields) -> QHBoxLayout:
        """Fields next to each other, each with its name above."""
        row = QHBoxLayout()
        row.setSpacing(12)
        for caption, field in fields:
            column = QVBoxLayout()
            column.setSpacing(6)
            name = label(caption, "small")
            name.setBuddy(field)
            if not field.layout():
                field.setFixedHeight(32)        # text and number fields differ a little
            column.addWidget(name)
            column.addWidget(field)
            row.addLayout(column, 1)
        return row

    # --- cards --------------------------------------------------------------

    def _build_plan(self):
        frame, box = card((18, 18, 18, 18), 14)
        box.addWidget(label("Data plan", "heading"))
        self._cap = self._number("Monthly cap in GB", "No cap")
        self._day = QSpinBox()
        self._day.setRange(1, 31)
        self._day.installEventFilter(self._no_wheel)
        self._day.valueChanged.connect(self._edited)
        box.addLayout(self._pair(("Monthly cap (GB)", self._cap), ("Cycle starts on day", self._day)))
        self._off_peak = self._check("My package has separate peak and off-peak data")
        box.addWidget(self._off_peak)
        self._peak_gb = self._number("Peak data in GB", "No cap")
        self._hours = QLineEdit()
        self._hours.textEdited.connect(self._edited)
        self._peak_fields = QWidget()
        pair = self._pair(("Peak data (GB)", self._peak_gb), ("Off-peak hours", self._hours))
        pair.setContentsMargins(0, 0, 0, 0)
        self._peak_fields.setLayout(pair)
        self._off_peak.toggled.connect(self._peak_fields.setEnabled)
        box.addWidget(self._peak_fields)
        return frame

    def _build_alerts(self):
        frame, box = card((18, 18, 18, 18), 12)
        box.addWidget(label("Alerts", "heading"))
        self._alert_plan = self._check("Warn when the cycle reaches 75%, 90% and 100%")
        box.addWidget(self._alert_plan)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._alert_upload = self._check("Any app uploads more than")
        self._upload_mb = self._number("Upload alert size in MB", "250")
        self._upload_mb.setFixedWidth(70)
        row.addWidget(self._alert_upload)
        row.addWidget(self._upload_mb)
        row.addWidget(label("MB in a day"))
        row.addStretch()
        box.addLayout(row)
        self._alert_new = self._check("A new app connects for the first time")
        self._alert_idle = self._check("Heavy traffic while the PC is idle")
        self._alert_idle.setToolTip("More than 100 MB in 10 minutes while nobody uses the PC")
        self._alert_toast = self._check("Show alerts as Windows notifications")
        for part in (self._alert_new, self._alert_idle, self._alert_toast):
            box.addWidget(part)
        return frame

    def _build_general(self):
        frame, box = card((18, 18, 18, 18), 12)
        box.addWidget(label("General", "heading"))
        self._start = self._check("Start with Windows")
        self._tray = self._check("Show live speed in the system tray")
        self._lookup = self._check("Look up domain names and countries")
        for part in (self._start, self._tray, self._lookup):
            box.addWidget(part)
        self._units = self._choice(UNITS, "Units")
        self._keep = self._choice(RETENTION, "Keep detailed data")
        box.addLayout(self._pair(("Units", self._units), ("Keep detailed data", self._keep)))
        return frame

    def _build_networks(self):
        frame, box = card((18, 18, 18, 18), 12)
        box.addWidget(label("Networks", "heading"))
        self._networks = QVBoxLayout()
        self._networks.setSpacing(12)
        box.addLayout(self._networks)
        return frame

    def _build_blocked(self):
        self._blocked_card, box = card((18, 18, 18, 18), 12)
        box.addWidget(label("Blocked apps", "heading"))
        self._blocked = QVBoxLayout()
        self._blocked.setSpacing(8)
        box.addLayout(self._blocked)
        self._blocked_card.hide()
        return self._blocked_card

    def _build_data(self):
        frame, box = card((18, 18, 18, 18), 10)
        box.addWidget(label("Data", "heading"))
        about = label("Import per-app history that Windows has already recorded (last ~30 days).",
                      color="#B8C0CC")
        about.setWordWrap(True)
        box.addWidget(about)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._import = button("Import Windows history", on_click=self._import_history)
        self._clear = button("Clear all data", "danger", self._clear_data)
        row.addWidget(self._import)
        row.addWidget(self._clear)
        row.addStretch()
        box.addLayout(row)
        box.addSpacing(6)
        about = label("Countries and providers come from two free GeoLite2 files by MaxMind.",
                      color="#B8C0CC")
        about.setWordWrap(True)
        box.addWidget(about)
        self._geo = {}
        for key, caption in (("geoip_country_path", "Country file"),
                             ("geoip_asn_path", "Provider (ASN) file")):
            field = QLineEdit()
            field.setPlaceholderText(r"In C:\ProgramData\NetWatch\geoip")
            field.setAccessibleName(caption)
            field.textEdited.connect(self._edited)
            self._geo[key] = field
            line = self._pair((caption, field))
            line.addWidget(button("Browse…", on_click=lambda f=field: self._browse(f)), 0,
                           Qt.AlignmentFlag.AlignBottom)
            box.addLayout(line)
        self._geo_state = label("", "small")
        self._geo_state.setWordWrap(True)
        box.addWidget(self._geo_state)
        return frame

    # --- showing the settings -----------------------------------------------

    def showEvent(self, event):
        super().showEvent(event)
        self._autostart = autostart.is_installed()
        if not self._dirty and self._loaded is not None:
            self._load(self._loaded)

    def show_data(self, s: Snapshot) -> None:
        self._alive = s.collector_alive
        self._save.setEnabled(s.has_database and self._dirty)
        self._clear.setEnabled(s.has_database)
        self._import.setEnabled(s.has_database and not self._import.property("busy"))
        # What you are typing is never overwritten.
        chosen = {k: v for k, v in s.settings.items() if not k.startswith("status.")}
        if not self._dirty and chosen != self._loaded:
            self._load(chosen)
        missing = s.settings.get("status.geo_error")
        state = ""
        if s.collector_alive:
            state = "Not in use yet: " + missing.replace("; ", "\n") if missing \
                else "Both files are in use."
        self._geo_state.setText(state)
        self._geo_state.setVisible(bool(state))
        if time.monotonic() >= self._next_lists:
            self._next_lists = time.monotonic() + LIST_SECONDS
            self._show_lists(s)

    def _load(self, s: dict) -> None:
        self._loading = True
        self._loaded = s
        self._cap.setText(s["plan_cap_gb"])
        self._day.setValue(int(s["cycle_start_day"]) if s["cycle_start_day"].isdigit() else 1)
        self._off_peak.setChecked(s["plan_offpeak"] == "1")
        self._peak_fields.setEnabled(s["plan_offpeak"] == "1")
        self._peak_gb.setText(s["plan_peak_gb"])
        self._hours.setText(s["offpeak_hours"])
        self._upload_mb.setText(s["alert_upload_mb"])
        for key, box in self._switches().items():
            box.setChecked(s[key] == "1")
        self._start.setChecked(self._autostart)
        self._units.setCurrentIndex(max(0, self._units.findData(s["units"])))
        self._keep.setCurrentIndex(max(0, self._keep.findData(s["retention_days"])))
        for key, field in self._geo.items():
            field.setText(s[key])
        self._loading = False

    def _switches(self) -> dict[str, QCheckBox]:
        return {"alert_plan": self._alert_plan, "alert_upload": self._alert_upload,
                "alert_new_app": self._alert_new, "alert_idle": self._alert_idle,
                "alert_toast": self._alert_toast, "tray_speed": self._tray,
                "lookup_domains": self._lookup}

    def _edited(self, *_) -> None:
        if not self._loading:
            self._set_dirty(True)

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        self._save.setEnabled(dirty)
        self._save.setToolTip("" if dirty else "There is nothing to save")

    def _say(self, text: str, problem=False) -> None:
        self._message.setProperty("kind", "banner" if problem else "alert-info")
        self._message.style().polish(self._message)
        self._message_text.setText(text)
        self._message.show()

    @staticmethod
    def _empty(layout) -> None:
        while layout.count():
            old = layout.takeAt(0).widget()
            old.hide()
            old.deleteLater()

    def _show_lists(self, s: Snapshot) -> None:
        """Networks and blocked apps."""
        networks = self._data.ask(reports.networks, default=[])
        blocked = firewall.blocked_paths()
        active = s.settings.get("status.network") if s.collector_alive else None
        state = ([(n["id"], n["counts"], (n["last_used"] or 0) // 86400) for n in networks],
                 blocked, active)
        if self._dirty or state == self._shown_lists:
            return
        self._shown_lists = state
        self._empty(self._networks)
        self._network_boxes = {}
        for n in networks:
            self._networks.addWidget(self._network_row(n, active))
        if not networks:
            self._networks.addWidget(label("No networks seen yet.", "small"))
        self._empty(self._blocked)
        for path in blocked:
            self._blocked.addWidget(self._blocked_row(path))
        self._blocked_card.setVisible(bool(blocked))

    def _network_row(self, n, active) -> QWidget:
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        name = ElidedLabel()
        name.set_full_text(n["name"])
        texts.addWidget(name)
        counts = QCheckBox("Counts toward data plan")
        counts.setAccessibleName(f"{n['name']} counts toward data plan")
        counts.setProperty("kind", "small")
        counts.setChecked(bool(n["counts"]))
        counts.toggled.connect(self._edited)
        self._network_boxes[n["id"]] = counts
        texts.addWidget(counts)
        row.addLayout(texts, 1)
        if n["name"] == active:
            mark = label("Active")
            mark.setStyleSheet("background: #17301F; color: #8FE0B0; font-size: 12px; "
                               "border-radius: 5px; padding: 3px 8px")
        elif n["last_used"]:
            mark = label(f"Last used {formatting.day(datetime.fromtimestamp(n['last_used']))}",
                         "small")
        else:
            mark = label("Not used yet", "small")
        row.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
        return line

    def _blocked_row(self, path: str) -> QWidget:
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        name = ElidedLabel()
        name.set_full_text(os.path.basename(path))
        name.setToolTip(path)
        row.addWidget(name, 1)
        row.addWidget(button("Unblock", on_click=lambda: self._admin("unblock", path)))
        return line

    # --- saving -------------------------------------------------------------

    def values(self) -> dict:
        """The form as settings. Raises ValueError with a message for you."""
        hours = reports.parse_hours(self._hours.text())
        if self._off_peak.isChecked() and hours is None:
            raise ValueError("Off-peak hours need two whole hours, for example 00:00 – 08:00.")
        cap, peak = (float(f.text() or 0) for f in (self._cap, self._peak_gb))
        if self._off_peak.isChecked() and cap and peak > cap:
            raise ValueError("Peak data is part of the monthly cap, so it cannot be larger.")
        if self._alert_upload.isChecked() and not float(self._upload_mb.text() or 0):
            raise ValueError("Enter how many MB an app may upload in a day before you get an alert.")
        geo = {key: f.text().strip().strip('"') for key, f in self._geo.items()}
        for path in geo.values():
            if path and not os.path.isfile(path):
                raise ValueError(f"This file does not exist: {path}")
        switches = {key: int(box.isChecked()) for key, box in self._switches().items()}
        return switches | geo | {
            "lookup_geo": switches["lookup_domains"],
            "plan_cap_gb": self._cap.text() if cap else "",
            "cycle_start_day": self._day.value(),
            "plan_offpeak": int(self._off_peak.isChecked()),
            "plan_peak_gb": self._peak_gb.text() if peak else "",
            "offpeak_hours": f"{hours[0]:02}:00 – {hours[1]:02}:00" if hours
            else models.DEFAULT_SETTINGS["offpeak_hours"],
            "alert_upload_mb": self._upload_mb.text() or "250",
            "units": self._units.currentData(), "retention_days": self._keep.currentData()}

    def save(self) -> None:
        try:
            values = self.values()
        except ValueError as exc:
            self._say(str(exc), problem=True)
            return
        networks = {i: box.isChecked() for i, box in self._network_boxes.items()}
        if not self._data.save_settings(values, networks):
            self._say("Could not save. Please try again in a moment.", problem=True)
            return
        self._loaded = None         # read it back with the next refresh
        self._shown_lists = None
        self._set_dirty(False)
        self._say("Changes saved.")
        if self._start.isChecked() != self._autostart:
            self._admin("autostart-on" if self._start.isChecked() else "autostart-off")

    def _admin(self, *arguments: str) -> None:
        job = AdminJob(self, self._data, *arguments)
        job.finished.connect(self._admin_done)
        job.start()

    def _admin_done(self, worked: bool, message: str) -> None:
        self._say(message, problem=not worked)
        self._import.setProperty("busy", False)
        self._import.setText("Import Windows history")
        self._autostart = autostart.is_installed()
        self._next_lists = 0.0
        if not self._dirty and self._loaded:
            self._load(self._loaded)

    # --- data ---------------------------------------------------------------

    def _browse(self, field: QLineEdit) -> None:
        name, _ = QFileDialog.getOpenFileName(self, "Choose the GeoLite2 file", field.text(),
                                              "MaxMind database (*.mmdb)")
        if name:
            field.setText(os.path.normpath(name))
            self._edited()

    def _import_history(self) -> None:
        self._import.setProperty("busy", True)
        self._import.setEnabled(False)
        self._import.setText("Importing…")
        self._say("Windows asks for permission first. The import can take a minute.")
        self._admin("import-history")

    def _clear_data(self) -> None:
        if not confirm(self, "Clear all data", "Delete everything NetWatch has recorded?",
                       "All usage history, destinations, alerts and app limits are deleted for "
                       "good. This cannot be undone. Your settings, saved reports and blocked "
                       "apps stay.", "Delete everything"):
            return
        # The collector does it if it runs, because it also remembers things.
        worked = self._data.save_setting("clear_data", "1") if self._alive \
            else self._data.change(models.clear_all_data)
        if not worked:
            self._say("Could not clear the data. Please try again in a moment.", problem=True)
        elif self._alive:
            self._say("All data is being cleared. This takes a few seconds.")
        else:
            self._say("All data was cleared.")
