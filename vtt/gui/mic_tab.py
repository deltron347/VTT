"""Mic tab: device picker, live meter, 5 s test recording with playback."""
import dataclasses
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLabel, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)

from vtt import audio
from vtt.controller import portaudio_problem

METER_FLOOR = -60.0
STALE = 0.25
TEST_MS = 5000


class MicTab(QWidget):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.samples = None
        self._rec = None
        self.peak_hold = audio.PeakHold(1.5)
        self.quiet = audio.QuietDetector(2.0, -50.0)

        self.problem = QLabel("")
        self.problem.setStyleSheet("color: #d93025;")
        self.problem.setWordWrap(True)
        self.devices = QComboBox()
        self.meter = QProgressBar()
        self.meter.setRange(0, 1000)
        self.meter.setTextVisible(False)
        self.peak = QLabel("Peak: -inf dBFS")
        self.clip = QLabel("")
        self.clip.setStyleSheet("color: #d93025; font-weight: bold;")
        self.hint = QLabel("")
        self.record = QPushButton("Record 5 s")
        self.play = QPushButton("Play back")
        self.play.setEnabled(False)
        self.info = QLabel("")

        form = QFormLayout()
        form.addRow("Input device", self.devices)
        form.addRow("Level", self.meter)
        row = QHBoxLayout()
        row.addWidget(self.peak)
        row.addWidget(self.clip)
        row.addWidget(self.hint)
        row.addStretch(1)
        buttons = QHBoxLayout()
        buttons.addWidget(self.record)
        buttons.addWidget(self.play)
        buttons.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addWidget(self.problem)
        lay.addLayout(form)
        lay.addLayout(row)
        lay.addLayout(buttons)
        lay.addWidget(self.info)
        lay.addStretch(1)

        self._fill_devices()
        self.devices.currentIndexChanged.connect(self._device_changed)
        self.record.clicked.connect(self.start_test)
        self.play.clicked.connect(self.play_back)
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

        p = portaudio_problem()
        if p:
            self.problem.setText(p)
            self.record.setEnabled(False)

    def _fill_devices(self) -> None:
        self.devices.blockSignals(True)
        self.devices.clear()
        for value, label in self.c.input_devices():
            self.devices.addItem(label, value)
        i = self.devices.findData(self.c.cfg.input_device)
        self.devices.setCurrentIndex(max(i, 0))
        self.devices.blockSignals(False)

    def _device_changed(self, _i: int) -> None:
        value = self.devices.currentData() or ""
        if value != self.c.cfg.input_device:
            self.c.apply_config(dataclasses.replace(self.c.cfg, input_device=value))

    def refresh(self) -> None:
        rms, peak, at = self.c.last_level
        now = time.monotonic()
        active = now - at < STALE
        if not active:
            rms = peak = -100.0
        frac = (max(rms, METER_FLOOR) - METER_FLOOR) / -METER_FLOOR
        self.meter.setValue(int(frac * 1000))
        held = self.peak_hold.update(peak, now)
        self.peak.setText("Peak: -inf dBFS" if held <= -100 else f"Peak: {held:.1f} dBFS")
        self.clip.setText("Clipping" if held >= audio.CLIP_DB else "")
        quiet = self.quiet.update(rms, now) if active else False
        self.hint.setText("Too quiet" if quiet else "")

    def start_test(self) -> None:
        if self._rec is not None:
            return
        try:
            rec = self.c.recorder_factory(self.c.cfg.input_device, self.c.on_level)
            rec.max_seconds = TEST_MS / 1000
            rec.start()
        except Exception as e:
            self.info.setText(f"Microphone unavailable: {e}")
            return
        self._rec = rec
        self.record.setEnabled(False)
        self.info.setText("Recording 5 s…")
        QTimer.singleShot(TEST_MS, self.stop_test)

    def stop_test(self) -> None:
        rec, self._rec = self._rec, None
        self.record.setEnabled(True)
        if rec is None:
            return
        try:
            self.samples = rec.stop()
        except Exception as e:
            self.info.setText(f"Recording failed: {e}")
            return
        secs = len(self.samples) / 16000
        self.info.setText(f"Recorded {secs:.1f} s (kept in memory only).")
        self.play.setEnabled(len(self.samples) > 0)

    def play_back(self) -> None:
        if self.samples is None:
            return
        try:
            audio.play(self.samples, 16000)
        except Exception as e:
            self.info.setText(f"Playback failed: {e}")
