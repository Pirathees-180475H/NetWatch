"""The live line chart of the last 60 seconds."""
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QToolTip

from netwatch.ui import formatting, theme

SMALLEST_SCALE = 50_000     # bytes/s; keeps background noise from filling the chart


class SpeedChart(pg.PlotWidget):
    def __init__(self):
        super().__init__(background=theme.CARD)
        self.setFixedHeight(150)
        self.setAccessibleName("Download and upload speed over the last 60 seconds")
        self.setMouseTracking(True)
        self._down, self._up, self._units = [], [], "MB/s"

        plot = self.getPlotItem()
        plot.hideAxis("left")
        plot.hideAxis("bottom")
        plot.hideButtons()
        plot.setMenuEnabled(False)
        plot.setMouseEnabled(False, False)
        plot.setContentsMargins(0, 0, 0, 0)
        plot.getViewBox().setDefaultPadding(0)
        plot.setXRange(0, 59, padding=0)

        # The three grid lines sit at 1/4, 1/2 and 3/4 of the height.
        self._grid = [pg.InfiniteLine(angle=0, pen=pg.mkPen(theme.GRID_LINE, width=1))
                      for _ in range(3)]
        for line in self._grid:
            plot.addItem(line)
        self._up_line = plot.plot(pen=pg.mkPen(theme.UP, width=2), antialias=True)
        self._down_line = plot.plot(pen=pg.mkPen(theme.DOWN, width=2), antialias=True)

    def set_data(self, down: list, up: list, units: str) -> None:
        self._down, self._up, self._units = down, up, units
        self._down_line.setData(down)
        self._up_line.setData(up)
        top = max(SMALLEST_SCALE, max(down), max(up)) * 1.15
        self.getPlotItem().setYRange(-top * 0.015, top, padding=0)
        for i, line in enumerate(self._grid, start=1):
            line.setValue(top * i / 4)

    def mouseMoveEvent(self, event):
        """Show the exact speeds under the mouse."""
        if self._down:
            x = event.position().x() / max(1, self.width()) * (len(self._down) - 1)
            i = min(len(self._down) - 1, max(0, round(x)))
            ago = len(self._down) - 1 - i
            QToolTip.showText(event.globalPosition().toPoint(),
                              f"{f'{ago} s ago' if ago else 'Now'}\n"
                              f"↓ {formatting.speed(self._down[i], self._units)}\n"
                              f"↑ {formatting.speed(self._up[i], self._units)}", self)

    def wheelEvent(self, event):
        event.ignore()      # let the page scroll

    def contextMenuEvent(self, event):
        event.accept()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
