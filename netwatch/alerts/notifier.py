"""Shows alerts as Windows notifications. Runs in the dashboard's tray process."""
import logging
import winreg
from pathlib import Path

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)

APP_ID = "NetWatch.Dashboard"
MAX_AT_ONCE = 3


def unseen(conn):
    return conn.execute("SELECT id, message FROM alerts_log WHERE seen = 0 ORDER BY id").fetchall()


def mark_seen(conn, last_id: int) -> None:
    conn.execute("UPDATE alerts_log SET seen = 1 WHERE seen = 0 AND id <= ?", (last_id,))


def register(icon: Path) -> None:
    """Tell Windows the name and icon to show above our notifications."""
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                              rf"Software\Classes\AppUserModelId\{APP_ID}") as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "NetWatch")
            winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(icon))
    except OSError as exc:
        log.warning("Could not register for notifications: %s", exc)


class Notifier(QObject):
    clicked = Signal()      # may be sent from another thread, which Qt handles

    def __init__(self, data, tray):
        super().__init__()
        self._data = data
        self._tray = tray
        self._toasts = []   # Windows forgets the click handler if these are gone
        tray.messageClicked.connect(self.clicked)

    def check(self, settings) -> None:
        """Show alerts that were not shown yet."""
        alerts = self._data.ask(unseen, default=[])
        if not alerts or not self._data.change(mark_seen, alerts[-1]["id"]):
            return
        if settings["alert_toast"] != "1":
            return
        for a in alerts[-MAX_AT_ONCE:]:
            title, _, detail = a["message"].partition("\n")
            self.show(title, detail)

    def show(self, title: str, detail: str) -> None:
        try:
            from win11toast import notify
            toast = notify(title, detail or None, app_id=APP_ID)
            toast.add_activated(lambda *_: self.clicked.emit())
            self._toasts = self._toasts[-9:] + [toast]
        except Exception as exc:        # notifications switched off, old Windows...
            log.warning("Using a simple notification instead: %s", exc)
            self._tray.showMessage(title, detail, self._tray.icon(), 8000)
