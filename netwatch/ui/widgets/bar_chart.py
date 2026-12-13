"""Bar charts: days of one app, and the two charts on the Reports screen."""
import pyqtgraph as pg
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QToolTip

from netwatch.ui import formatting, theme

TODAY = "#7DB8FF"       # today is lighter, because the day is not over yet


class DayBars(pg.PlotWidget):
    def __init__(self, name: str, height=90):
        super().__init__(background=theme.CARD)
        self.setFixedHeight(height)
        self.setAccessibleName(name)
        self.setMouseTracking(True)
        self._days = []
        plot = self.getPlotItem()
        plot.hideAxis("left")
        plot.hideAxis("bottom")
        plot.hideButtons()
        plot.setMenuEnabled(False)
        plot.setMouseEnabled(False, False)
        plot.setContentsMargins(0, 0, 0, 0)
        plot.getViewBox().setDefaultPadding(0)
        self._bars = pg.BarGraphItem(x=[], height=[], width=0.8)
        plot.addItem(self._bars)

    def set_days(self, days: list) -> None:
        """days: [(date, bytes), ...], the last one being today."""
        self._days = days
        n = len(days)
        colors = [theme.DOWN] * (n - 1) + [TODAY]
        self._bars.setOpts(x=list(range(n)), height=[total for _, total in days], width=0.8,
                           brushes=[pg.mkBrush(c) for c in colors], pen=pg.mkPen(None))
        plot = self.getPlotItem()
        plot.setXRange(-0.4, n - 0.6, padding=0)
        plot.setYRange(0, max(1, max(total for _, total in days)), padding=0)

    def mouseMoveEvent(self, event):
        if not self._days:
            return
        n = len(self._days)
        i = min(n - 1, max(0, int(event.position().x() / max(1, self.width()) * n)))
        day, total = self._days[i]
        QToolTip.showText(event.globalPosition().toPoint(),
                          f"{day:%a} {day.day} {day:%b}\n{formatting.size(total)}", self)

    def wheelEvent(self, event):
        event.ignore()

    def contextMenuEvent(self, event):
        event.accept()


class ReportBars(pg.PlotWidget):
    """Bars with a few labels below, and the exact numbers when you point at one.

    Each bar is a list of parts, stacked from the bottom up.
    """

    def __init__(self, name: str, height: int):
        super().__init__(background=theme.CARD)
        self.setFixedHeight(height)
        self.setAccessibleName(name)
        self.setMouseTracking(True)
        self._tips: list[str] = []
        plot = self.getPlotItem()
        plot.hideAxis("left")
        plot.hideButtons()
        plot.setMenuEnabled(False)
        plot.setMouseEnabled(False, False)
        plot.setContentsMargins(0, 0, 0, 0)
        plot.getViewBox().setDefaultPadding(0)
        axis = plot.getAxis("bottom")
        axis.setPen(pg.mkPen("#262B34"))
        axis.setTextPen(pg.mkPen(theme.MUTED))
        axis.setStyle(tickLength=0, tickTextOffset=6)
        font = QFont()
        font.setFamilies(["Inter", "Segoe UI"])
        font.setPixelSize(11)
        axis.setTickFont(font)
        axis.setHeight(24)

    def set_bars(self, parts: list[tuple[list, list]], labels: list[tuple[int, str]],
                 tips: list[str]) -> None:
        """parts: [(values, colours)], labels: [(bar number, text)]."""
        self._tips = tips
        n = len(tips)
        plot = self.getPlotItem()
        for item in list(plot.items):
            plot.removeItem(item)
        bottom = [0] * n
        width = 0.72 if n <= 31 else 0.86
        for values, colors in parts:
            plot.addItem(pg.BarGraphItem(x=list(range(n)), y0=list(bottom), height=values,
                                         width=width, pen=pg.mkPen(None),
                                         brushes=[pg.mkBrush(c) for c in colors]))
            bottom = [a + b for a, b in zip(bottom, values)]
        plot.setXRange(-0.5, max(0.5, n - 0.5), padding=0)
        plot.setYRange(0, max(1, max(bottom, default=1)) * 1.02, padding=0)
        plot.getAxis("bottom").setTicks([labels])

    def mouseMoveEvent(self, event):
        n = len(self._tips)
        if n:
            x = self.getPlotItem().getViewBox().mapSceneToView(
                self.mapToScene(event.position().toPoint())).x()
            QToolTip.showText(event.globalPosition().toPoint(),
                              self._tips[min(n - 1, max(0, round(x)))], self)

    def wheelEvent(self, event):
        event.ignore()

    def contextMenuEvent(self, event):
        event.accept()
