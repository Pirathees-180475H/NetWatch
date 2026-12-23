"""Starts the NetWatch dashboard (no Administrator rights needed).

    python -m netwatch.main              open the window
    python -m netwatch.main --hidden     start in the tray only
"""
import argparse
import ctypes
import logging
import sys
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from netwatch import autostart, programs
from netwatch.alerts.notifier import APP_ID, Notifier, register
from netwatch.reports.scheduler import Scheduler
from netwatch.tray import Tray
from netwatch.ui import theme
from netwatch.ui.data import DataSource, Snapshot
from netwatch.ui.main_window import MainWindow

INSTANCE_NAME = "NetWatchDashboard"
REFRESH_MS = 1000
BACKGROUND_MS = 5000        # new alerts and scheduled reports


def another_is_running() -> bool:
    """If the dashboard is already open, ask that one to show itself."""
    socket = QLocalSocket()
    socket.connectToServer(INSTANCE_NAME)
    if not socket.waitForConnected(300):
        return False
    socket.disconnectFromServer()
    return True


def start_collector() -> bool:
    """Start the collector as Administrator, in the background.

    The start-with-Windows task can do this without a question. If it is not
    installed, Windows asks for permission.
    """
    if autostart.run_collector_task():
        return True
    result = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", *programs.command("collector"), 0)
    return result > 32      # Windows' way of saying "it worked"


class Dashboard:
    """Connects the window, the tray icon and the data."""

    def __init__(self, app: QApplication):
        self.app = app
        self.data = DataSource()
        self.last = Snapshot()
        self.window = MainWindow(self.data)
        self.window.setWindowIcon(QIcon(str(autostart.ICON)))
        self.tray = Tray()

        self.window.closed_to_tray.connect(self.tray.explain_hiding)
        self.window.dashboard.pause_clicked.connect(self.toggle_pause)
        self.window.dashboard.start_collector_clicked.connect(self.start_collector)
        self.tray.open_clicked.connect(self.open)
        self.tray.pause_clicked.connect(self.toggle_pause)
        self.tray.collector_clicked.connect(self.switch_collector)
        self.tray.quit_clicked.connect(self.ask_to_quit)

        self.notifier = Notifier(self.data, self.tray)
        self.notifier.clicked.connect(self.open)
        self.scheduler = Scheduler(self.data)
        self.slow_timer = QTimer()
        self.slow_timer.timeout.connect(self.background_work)
        self.slow_timer.start(BACKGROUND_MS)

        self.timer = QTimer()
        self.timer.timeout.connect(self.refresh)
        self.timer.start(REFRESH_MS)
        self.refresh()

    def open(self) -> None:
        self.window.bring_to_front()
        self.refresh()

    def refresh(self) -> None:
        # While the window is hidden, read only the speed for the tray icon.
        visible = self.window.isVisible() and not self.window.isMinimized()
        self.last = self.data.snapshot(full=visible)
        self.tray.show_data(self.last)
        if visible:
            self.window.show_data(self.last)

    def background_work(self) -> None:
        """Runs whether or not the window is open."""
        if not self.last.has_database:
            return
        self.notifier.check(self.last.settings)
        result = self.scheduler.run_if_due(self.last.settings, time.time())
        if result:
            worked, message = result
            self.notifier.show("NetWatch report" if worked else "Report not saved", message)

    def toggle_pause(self) -> None:
        if not self.data.save_setting("capture_paused", "0" if self.last.paused else "1"):
            QMessageBox.warning(self.window, "NetWatch",
                                "Could not save the change. Please try again in a moment.")
        self.refresh()

    def switch_collector(self) -> None:
        """Tray menu: stop the collector if it runs, otherwise start it."""
        if not self.last.collector_alive:
            self.start_collector()
        elif not self.data.save_setting("collector_stop", "1"):
            QMessageBox.warning(self.window, "NetWatch",
                                "Could not stop the collector. Please try again in a moment.")

    def start_collector(self) -> None:
        if not start_collector():
            QMessageBox.information(
                self.window, "NetWatch",
                "The collector was not started, because Windows did not get Administrator "
                "permission. Nothing is recorded until it runs.")

    def ask_to_quit(self) -> None:
        """Quit in the tray menu. Never stops the recording without asking."""
        if self.last.collector_alive:
            box = QMessageBox(QMessageBox.Icon.Question, "Quit NetWatch",
                              "Keep recording your internet usage in the background?")
            box.setInformativeText("NetWatch starts again when you next sign in to Windows."
                                   if autostart.is_installed() else "")
            box.setWindowIcon(self.window.windowIcon())
            keep = box.addButton("Keep recording", QMessageBox.ButtonRole.AcceptRole)
            stop = box.addButton("Stop recording", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            for b in box.buttons():
                b.setProperty("kind", "primary" if b is keep else "secondary")
            box.setDefaultButton(keep)
            box.exec()
            if box.clickedButton() is stop:
                self.data.save_setting("collector_stop", "1")
            elif box.clickedButton() is not keep:
                return
        self.quit()

    def quit(self) -> None:
        self.timer.stop()
        self.slow_timer.stop()
        self.tray.hide()
        self.data.close()
        self.app.quit()


def main() -> int:
    parser = argparse.ArgumentParser(description="NetWatch dashboard")
    parser.add_argument("--hidden", action="store_true", help="start in the tray only")
    parser.add_argument("--self-test", type=Path, metavar="RESULT", help="check a new build")
    args = parser.parse_args()
    if args.self_test:
        from netwatch import selftest
        return selftest.run(args.self_test)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    # Gives NetWatch its own taskbar button instead of sharing Python's.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("NetWatch")
    app.setQuitOnLastWindowClosed(False)
    if another_is_running():
        return 0
    QLocalServer.removeServer(INSTANCE_NAME)
    server = QLocalServer()
    server.listen(INSTANCE_NAME)

    theme.apply(app)
    register(autostart.ICON)
    dashboard = Dashboard(app)
    server.newConnection.connect(dashboard.open)
    dashboard.tray.show()
    if not args.hidden:
        dashboard.open()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
