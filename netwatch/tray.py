"""The icon next to the clock, with live download and upload speed."""
from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from netwatch.autostart import ICON
from netwatch.ui import formatting, theme
from netwatch.ui.data import Snapshot

SIZE = 64       # drawn large; Windows scales it to the size it needs


def speed_icon(down: str, up: str) -> QIcon:
    """Two numbers on a dark tile: blue download above orange upload."""
    image = QPixmap(SIZE, SIZE)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    # The tile keeps the numbers readable on a light taskbar too.
    p.setBrush(QColor(theme.BACKGROUND))
    p.drawRoundedRect(0, 0, SIZE, SIZE, 10, 10)
    font = QFont("Segoe UI")
    font.setPixelSize(33)
    font.setWeight(QFont.Weight.Bold)
    for text, color, top in ((down, theme.DOWN, 0), (up, theme.UP, SIZE // 2)):
        font.setStretch(100)
        p.setFont(font)
        width = p.fontMetrics().horizontalAdvance(text)
        if width > SIZE - 4:        # squeeze "85K" into the tile
            font.setStretch(int(100 * (SIZE - 4) / width))
            p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(QRect(0, top, SIZE, SIZE // 2), Qt.AlignmentFlag.AlignCenter, text)
    p.end()
    return QIcon(image)


class Tray(QSystemTrayIcon):
    open_clicked = Signal()
    pause_clicked = Signal()
    collector_clicked = Signal()
    quit_clicked = Signal()

    def __init__(self):
        super().__init__()
        self._drawn = ()
        self._told_about_hiding = False
        self._menu = QMenu()
        self._speed = self._menu.addAction("")
        self._speed.setEnabled(False)
        self._menu.addSeparator()
        open_action = self._menu.addAction("Open", self.open_clicked.emit)
        self._menu.setDefaultAction(open_action)
        self._pause = self._menu.addAction("Pause capture", self.pause_clicked.emit)
        self._collector = self._menu.addAction("", self.collector_clicked.emit)
        self._menu.addSeparator()
        self._menu.addAction("Quit", self.quit_clicked.emit)
        self.setContextMenu(self._menu)
        self.activated.connect(self._on_click)
        self.show_data(Snapshot())

    def _on_click(self, reason) -> None:
        if reason in (self.ActivationReason.Trigger, self.ActivationReason.DoubleClick):
            self.open_clicked.emit()

    def show_data(self, s: Snapshot) -> None:
        down, up = s.speed
        if not s.collector_alive:
            numbers, text = ("–", "–"), "Collector stopped"
        elif s.paused:
            numbers, text = ("–", "–"), "Capture paused"
        else:
            numbers = formatting.tray_speed(down, s.units), formatting.tray_speed(up, s.units)
            text = f"↓ {formatting.speed(down, s.units)}   ↑ {formatting.speed(up, s.units)}"
        if s.settings["tray_speed"] != "1" and s.collector_alive and not s.paused:
            numbers = None      # you chose the plain icon
        if numbers != self._drawn:      # redraw only when the numbers change
            self._drawn = numbers
            self.setIcon(speed_icon(*numbers) if numbers else QIcon(str(ICON)))
        self.setToolTip("NetWatch\n" + text)
        self._speed.setText(text)
        self._pause.setText("Resume capture" if s.paused else "Pause capture")
        self._pause.setEnabled(s.has_database)
        self._collector.setText("Stop collector" if s.collector_alive else "Start collector")

    def explain_hiding(self) -> None:
        if not self._told_about_hiding:
            self._told_about_hiding = True
            self.showMessage("NetWatch is still here",
                             "Your usage is still being recorded. Click this icon to open "
                             "NetWatch again.",
                             self.icon(), 5000)
