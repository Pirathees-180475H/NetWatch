"""Colours, fonts and icons shared by every screen."""
import logging
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

log = logging.getLogger(__name__)
HERE = Path(__file__).parent

BACKGROUND = "#0F1115"
CARD = "#171B21"
TEXT = "#E6E8EB"
MUTED = "#9AA3AF"
DOWN = "#4C9EFF"        # download is always blue
UP = "#F59E42"          # upload is always orange
GREEN = "#34C77B"
GREY = "#5B6472"
ROW_LINE = "#1F242C"
GRID_LINE = "#232831"

# The shapes inside each icon, copied from the design (24 x 24 drawing area).
_ICONS = {
    "dashboard": '<rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" rx="1"/>'
                 '<rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" height="5" rx="1"/>',
    "apps": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/>'
            '<rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    "destinations": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
    "reports": '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1'
                'M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1"/>',
    "warning": '<path d="M12 3 2 20h20L12 3zM12 10v4M12 17v.5"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16v.5"/>',
    "logo": f'<path d="M7 4v13m0 0-3-3m3 3 3-3" stroke="{DOWN}" stroke-linecap="round"/>'
            f'<path d="M17 20V7m0 0-3 3m3-3 3 3" stroke="{UP}" stroke-linecap="round"/>',
}


def pixmap(name: str, size: int, color: str = MUTED) -> QPixmap:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" stroke-width="2">{_ICONS[name]}</svg>')
    ratio = QApplication.instance().devicePixelRatio()
    result = QPixmap(round(size * ratio), round(size * ratio))
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(result.rect()))
    painter.end()
    result.setDevicePixelRatio(ratio)
    return result


def nav_icon(name: str) -> QIcon:
    """Grey normally, white for the page you are on."""
    icon = QIcon()
    icon.addPixmap(pixmap(name, 18, MUTED), QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(pixmap(name, 18, "#FFFFFF"), QIcon.Mode.Normal, QIcon.State.On)
    return icon


def mono(pixels: int, weight=QFont.Weight.Medium) -> QFont:
    font = QFont()
    font.setFamilies(["JetBrains Mono", "Consolas"])
    font.setPixelSize(pixels)
    font.setWeight(weight)
    return font


def apply(app: QApplication) -> None:
    for file in sorted((HERE / "fonts").glob("*.ttf")):
        if QFontDatabase.addApplicationFont(str(file)) < 0:
            log.warning("Could not load font %s", file)
    font = QFont()
    # Segoe UI and Consolas step in if the design's fonts are not installed.
    font.setFamilies(["Inter", "Segoe UI"])
    font.setPixelSize(13)
    app.setStyle("Fusion")
    app.setFont(font)
    style = (HERE / "theme.qss").read_text(encoding="utf-8")
    app.setStyleSheet(style.replace("{assets}", (HERE / "assets").as_posix()))
