"""Main window: six tabs; closing hides to the tray."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMainWindow, QTabWidget

from . import ICONS
from .accuracy_tab import AccuracyTab
from .mic_tab import MicTab
from .record_tab import RecordTab
from .voice_tab import VoiceTab
from .routing_tab import RoutingTab
from .settings_tab import SettingsTab


class MainWindow(QMainWindow):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.allow_close = False
        self.setWindowTitle("VTT")
        self.setWindowIcon(QIcon.fromTheme("vtt", QIcon(str(ICONS / "vtt.svg"))))
        self.resize(760, 560)
        self.tabs = QTabWidget()
        self.mic = MicTab(controller)
        self.record = RecordTab(controller)
        self.voice = VoiceTab(controller)
        self.routing = RoutingTab(controller)
        self.accuracy = AccuracyTab(controller)
        self.settings = SettingsTab(controller)
        self.tabs.addTab(self.mic, "Mic")
        self.tabs.addTab(self.voice, "Voice")
        self.tabs.addTab(self.record, "Record")
        self.tabs.addTab(self.routing, "Routing")
        self.tabs.addTab(self.accuracy, "Accuracy")
        self.tabs.addTab(self.settings, "Settings")
        self.setCentralWidget(self.tabs)
        controller.message.connect(lambda m: self.statusBar().showMessage(m, 15000))
        controller.state_changed.connect(self._state)
        controller.accuracy_route = self.accuracy_is_target

    def accuracy_is_target(self) -> bool:
        return self.isVisible() and self.isActiveWindow() and self.tabs.currentWidget() is self.accuracy

    def _state(self, state: str) -> None:
        self.setWindowTitle("VTT" if state == "idle" else f"VTT ({state})")

    def shutdown(self) -> None:
        self.mic.shutdown()
        self.record.shutdown()
        self.voice.shutdown()

    def show_raise(self) -> None:
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if self.allow_close:
            event.accept()
            return
        event.ignore()
        self.hide()
