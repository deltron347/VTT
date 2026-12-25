"""Record tab: keep a take as a WAV file (full quality, not the 16 kHz copy used for dictation)."""
import time
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from vtt import audio

METER_FLOOR = -60.0
STALE = 0.25


class RecordTab(QWidget):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self._rec = None
        self._started = 0.0
        self.last_path = None

        self.problem = QLabel("")
        self.problem.setStyleSheet("color: #d93025;")
        self.problem.setWordWrap(True)
        self.input = QLabel("")
        self.meter = QProgressBar()
        self.meter.setRange(0, 1000)
        self.meter.setTextVisible(False)
        self.elapsed = QLabel("0:00")
        self.elapsed.setStyleSheet("font-size: 28px; font-weight: bold;")
        self.toggle = QPushButton("Start recording")
        self.play = QPushButton("Play last")
        self.play.setEnabled(False)
        self.open = QPushButton("Open folder")
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(self.info.textInteractionFlags()
                                          | self.info.textInteractionFlags().TextSelectableByMouse)

        buttons = QHBoxLayout()
        buttons.addWidget(self.toggle)
        buttons.addWidget(self.play)
        buttons.addWidget(self.open)
        buttons.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addWidget(self.problem)
        lay.addWidget(self.input)
        lay.addWidget(self.meter)
        lay.addWidget(self.elapsed)
        lay.addLayout(buttons)
        lay.addWidget(self.info)
        lay.addStretch(1)

        self.toggle.clicked.connect(self.toggle_recording)
        self.play.clicked.connect(self.play_last)
        self.open.clicked.connect(self.open_folder)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self._pa_problem = self.c.portaudio_problem()
        if self._pa_problem:
            self.problem.setText(self._pa_problem)
            self.toggle.setEnabled(False)
        self._show_input()
        self.info.setText(f"Saved as WAV in {self.c.recordings_dir}")

    def _show_input(self) -> None:
        dev = self.c.cfg.input_device
        label = next((lab for val, lab in self.c.input_devices() if val == dev), dev or "System default")
        self.input.setText(f"Input: {label} (change it on the Mic tab)")

    def showEvent(self, event):
        super().showEvent(event)
        if self._rec is None:
            self._show_input()

    @property
    def recording(self) -> bool:
        return self._rec is not None

    def toggle_recording(self) -> None:
        if self._rec is None:
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        if self._rec is not None:
            return
        path = audio.new_recording_path(self.c.recordings_dir)
        try:
            rec = self.c.file_recorder_factory(self.c.cfg.input_device, path, self.c.on_level)
            self.c.attach_voice(rec, "record")
            if rec.processor_factory is not None and self.c.cfg.voice_keep_original:
                rec.raw_path = audio.original_path(path)
            rec.start()
        except Exception as e:
            self.info.setText(f"Microphone unavailable: {e}")
            return
        self._rec = rec
        self._started = time.monotonic()
        self.toggle.setText("Stop recording")
        self.play.setEnabled(False)
        self._show_input()
        self.info.setText(f"Recording to {path}")

    def stop(self) -> None:
        rec, self._rec = self._rec, None
        self.toggle.setText("Start recording")
        if rec is None:
            return
        try:
            path, secs = rec.stop()
        except Exception as e:
            self.info.setText(f"Recording failed: {e}")
            return
        self.last_path = Path(path)
        self.play.setEnabled(secs > 0)
        note = " (voice cleanup applied)" if rec.processor_factory is not None else ""
        if getattr(rec, "raw_path", None):
            note += f"; untouched copy: {Path(rec.raw_path).name}"
        self.info.setText(f"Saved {secs:.1f} s at {rec.samplerate} Hz{note}: {path}")

    def play_last(self) -> None:
        if self.last_path is None:
            return
        try:
            samples, rate = audio.read_wav(self.last_path)
            audio.play(samples, rate)
        except Exception as e:
            self.info.setText(f"Playback failed: {e}")

    def open_folder(self) -> None:
        d = Path(self.c.recordings_dir)
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def refresh(self) -> None:
        if self._rec is None:
            self.meter.setValue(0)
            return
        secs = int(time.monotonic() - self._started)
        self.elapsed.setText(f"{secs // 60}:{secs % 60:02d}")
        rms, peak, at = self.c.last_level
        if time.monotonic() - at >= STALE:
            rms = -100.0
        self.meter.setValue(int((max(rms, METER_FLOOR) - METER_FLOOR) / -METER_FLOOR * 1000))

    def shutdown(self) -> None:
        self.timer.stop()
        self.stop()
