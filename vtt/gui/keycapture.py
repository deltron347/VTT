"""Capture-next-key button for the PTT key."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from vtt import hotkey


class KeyCapture(QWidget):
    key_changed = Signal(str)

    def __init__(self, controller, key: str, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.key = key
        self.label = QLabel(key)
        self.button = QPushButton("Press a key…")
        self.note = QLabel("")
        self.note.setWordWrap(True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.label)
        lay.addWidget(self.button)
        lay.addWidget(self.note, 1)
        self.button.clicked.connect(self.start_capture)
        controller.key_captured.connect(self._captured)
        self._waiting = False

    def set_key(self, key: str) -> None:
        self.key = key
        self.label.setText(key)

    def start_capture(self) -> None:
        problem = hotkey.permission_problem()
        if problem:
            self.note.setText(problem)
            return
        if not self.controller.capture_key():
            self.note.setText("The hotkey listener is not running.")
            return
        self._waiting = True
        self.button.setText("Waiting for a key…")
        self.note.setText("Press the key you want to hold for dictation.")

    def _captured(self, name: str) -> None:
        if not self._waiting:
            return
        self._waiting = False
        self.button.setText("Press a key…")
        self.set_key(name)
        self.note.setText(f"Captured {name}. Press Save to use it.")
        self.key_changed.emit(name)
