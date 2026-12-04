"""Runs a job from netwatch.admin after Windows asks for permission."""
import pywintypes
import win32con
import win32event
import win32process
from PySide6.QtCore import QObject, QTimer, Signal
from win32com.shell import shell, shellcon

from netwatch import programs


class AdminJob(QObject):
    """finished(True, message), or finished(False, reason)."""
    finished = Signal(bool, str)

    def __init__(self, parent, data, *arguments: str):
        super().__init__(parent)
        self._data = data
        self._arguments = arguments
        self._process = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._look)

    def start(self) -> None:
        program, arguments, folder = programs.command("admin", *self._arguments)
        try:
            info = shell.ShellExecuteEx(
                fMask=shellcon.SEE_MASK_NOCLOSEPROCESS, lpVerb="runas", lpFile=program,
                lpParameters=arguments, lpDirectory=folder, nShow=win32con.SW_HIDE)
        except pywintypes.error:        # you chose No
            self.finished.emit(False, "Nothing was changed, because Windows did not get "
                                      "permission.")
            return
        self._process = info["hProcess"]
        self._timer.start(200)

    def _look(self) -> None:
        if win32event.WaitForSingleObject(self._process, 0) != win32event.WAIT_OBJECT_0:
            return
        self._timer.stop()
        worked = win32process.GetExitCodeProcess(self._process) == 0
        message = self._data.ask(
            lambda conn: conn.execute("SELECT value FROM settings WHERE key = "
                                      "'status.admin_result'").fetchone())
        self.finished.emit(worked, message[0] if message else "")
        self.deleteLater()
