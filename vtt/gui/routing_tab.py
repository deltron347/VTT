"""Routing tab: output mode, a test box to dictate into, and system readiness checks."""
import dataclasses

from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QGridLayout, QGroupBox, QHBoxLayout,
                               QLabel, QPlainTextEdit, QPushButton, QRadioButton, QVBoxLayout,
                               QWidget)

from vtt import hotkey, status

OK_STYLE = "color: #1e8e3e;"
BAD_STYLE = "color: #d93025;"


class RoutingTab(QWidget):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.c = controller

        mode_box = QGroupBox("Output")
        self.auto = QRadioButton("Type into the focused field (auto-type)")
        self.clip = QRadioButton("Clipboard only")
        self.modes = QButtonGroup(self)
        self.modes.addButton(self.auto)
        self.modes.addButton(self.clip)
        ml = QVBoxLayout(mode_box)
        ml.addWidget(self.auto)
        ml.addWidget(self.clip)

        test_box = QGroupBox("Test")
        self.dictate_here = QCheckBox("Dictate into this box")
        self.box = QPlainTextEdit()
        self.box.setPlaceholderText("Check the box above, hold the push-to-talk key and speak.")
        self.result = QLabel("No dictation yet.")
        self.result.setWordWrap(True)
        tl = QVBoxLayout(test_box)
        tl.addWidget(self.dictate_here)
        tl.addWidget(self.box)
        tl.addWidget(self.result)

        checks_box = QGroupBox("System")
        self.grid = QGridLayout(checks_box)
        self.refresh_btn = QPushButton("Check again")
        top = QHBoxLayout()
        top.addStretch(1)
        top.addWidget(self.refresh_btn)

        lay = QVBoxLayout(self)
        lay.addWidget(mode_box)
        lay.addWidget(test_box, 1)
        lay.addWidget(checks_box)
        lay.addLayout(top)

        self.sync_from_config()
        self.auto.toggled.connect(self._mode_changed)
        self.dictate_here.toggled.connect(self._dictate_toggled)
        self.box.textChanged.connect(self._box_changed)
        self.refresh_btn.clicked.connect(self.refresh_checks)
        controller.delivered.connect(self.show_delivery)
        controller.config_changed.connect(self.sync_from_config)
        self.refresh_checks()

    def sync_from_config(self) -> None:
        auto = self.c.cfg.output_mode == "auto-type"
        self.auto.blockSignals(True)
        self.auto.setChecked(auto)
        self.clip.setChecked(not auto)
        self.auto.blockSignals(False)

    def _mode_changed(self, _checked: bool) -> None:
        mode = "auto-type" if self.auto.isChecked() else "clipboard"
        if mode != self.c.cfg.output_mode:
            self.c.apply_config(dataclasses.replace(self.c.cfg, output_mode=mode))

    def _dictate_toggled(self, on: bool) -> None:
        if on:
            self.box.setFocus()
            self.result.setText("Box focused: hold the push-to-talk key and speak.")

    def _box_changed(self) -> None:
        if self.dictate_here.isChecked() and self.box.toPlainText():
            self.result.setText(f"The box got text ({len(self.box.toPlainText())} characters).")

    def show_delivery(self, outcome: str) -> None:
        text = f"Last delivery: {outcome}"
        if self.c.last_delivery_error:
            text += f" ({self.c.last_delivery_error})"
        self.result.setText(text)
        if self.dictate_here.isChecked():
            self.box.setFocus()

    def refresh_checks(self) -> None:
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        rows = [(ch.name, ch.ok, ch.detail, ch.fix) for ch in status.check()]
        problem = hotkey.permission_problem()
        rows.append(("Keyboard readable (hotkey)", problem is None,
                     "yes" if problem is None else "no readable input device",
                     problem or ""))
        for r, (name, ok, detail, fix) in enumerate(rows):
            mark = QLabel("OK" if ok else "Problem")
            mark.setStyleSheet(OK_STYLE if ok else BAD_STYLE)
            self.grid.addWidget(QLabel(name), r, 0)
            self.grid.addWidget(mark, r, 1)
            self.grid.addWidget(QLabel(detail), r, 2)
            hint = QLabel("" if ok else fix)
            hint.setWordWrap(True)
            self.grid.addWidget(hint, r, 3)
