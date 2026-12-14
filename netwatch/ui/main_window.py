"""The main window: sidebar on the left, the chosen screen on the right."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QStackedWidget, QWidget

from netwatch.ui.data import DataSource, Snapshot
from netwatch.ui.pages.apps import AppsPage
from netwatch.ui.pages.dashboard import DashboardPage
from netwatch.ui.pages.destinations import DestinationsPage
from netwatch.ui.pages.reports import ReportsPage
from netwatch.ui.pages.settings import SettingsPage
from netwatch.ui.sidebar import PAGES, Sidebar


class MainWindow(QMainWindow):
    closed_to_tray = Signal()

    def __init__(self, data: DataSource):
        super().__init__()
        self._last = Snapshot()
        self.setWindowTitle("NetWatch")
        self.setMinimumSize(980, 600)
        self.resize(1280, 860)
        root = QWidget()
        self.setCentralWidget(root)
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        self.sidebar = Sidebar()
        self.sidebar.page_chosen.connect(self.open_page)
        self._stack = QStackedWidget()
        row.addWidget(self.sidebar)
        row.addWidget(self._stack, 1)

        self.dashboard = DashboardPage()
        self.dashboard.page_requested.connect(self.open_page)
        self._pages: dict[str, QWidget] = {
            "dashboard": self.dashboard, "apps": AppsPage(data),
            "destinations": DestinationsPage(data), "reports": ReportsPage(data),
            "settings": SettingsPage(data)}
        for key, _ in PAGES:
            self._stack.addWidget(self._pages[key])
        self.open_page("dashboard")

    def open_page(self, key: str) -> None:
        self._stack.setCurrentWidget(self._pages[key])
        self.sidebar.select(key)
        self._show_on_page()        # do not wait for the next second

    def show_data(self, s: Snapshot) -> None:
        self._last = s
        self.sidebar.update_status(s)
        self._show_on_page()

    def _show_on_page(self) -> None:
        """Only the visible screen is updated."""
        page = self._stack.currentWidget()
        if hasattr(page, "show_data"):
            page.show_data(self._last)

    def bring_to_front(self) -> None:
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        """The X button only hides the window; Quit is in the tray menu."""
        event.ignore()
        self.hide()
        self.closed_to_tray.emit()
