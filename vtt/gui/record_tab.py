"""Record tab: press Start, talk, press Stop. The take is saved automatically (24-bit WAV at the
sound card's own rate, with the Voice-tab settings applied, plus an untouched original) and shows
up in the list below, where it can be played, deleted (to the Trash) or browsed."""
import time
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from vtt import audio, trash
from vtt.gui import MONITOR_HINT, make_monitor_button

METER_FLOOR = -60.0
STALE = 0.25


def describe(rec: dict) -> str:
    s = int(rec["seconds"])
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(rec["mtime"]))
    mb = rec["bytes"] / 1e6
    return (f"{rec['path'].name}    {s // 60}:{s % 60:02d}    {when}    "
            f"{rec['bits']}-bit {rec['rate'] / 1000:g} kHz    {mb:.1f} MB")


class RecordTab(QWidget):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self._rec = None
        self._started = 0.0
        self.last_path = None
        self._playing = False
        self.trasher = trash.move_to_trash  # replaced in tests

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
        self.toggle.setMinimumHeight(36)
        self.monitor = make_monitor_button(controller)
        self.monitor_hint = QLabel(MONITOR_HINT)
        self.monitor_hint.setStyleSheet("color: #6b7280; font-size: 11px;")
        self.monitor_hint.setWordWrap(True)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(self.info.textInteractionFlags()
                                          | self.info.textInteractionFlags().TextSelectableByMouse)
        self.folder = QLabel("")
        self.folder.setStyleSheet("color: #6b7280;")
        self.change_folder = QPushButton("Change folder…")
        self.open = QPushButton("Open folder")

        self.list = QListWidget()
        self.list.setMaximumHeight(170)
        self.play = QPushButton("Play")
        self.play_original = QPushButton("Play original")
        self.delete = QPushButton("Delete")
        for b in (self.play, self.play_original, self.delete):
            b.setEnabled(False)

        top = QHBoxLayout()
        top.addWidget(self.toggle, 1)
        top.addWidget(self.monitor)
        top.addWidget(self.elapsed)
        frow = QHBoxLayout()
        frow.addWidget(self.folder, 1)
        frow.addWidget(self.change_folder)
        frow.addWidget(self.open)
        brow = QHBoxLayout()
        for b in (self.play, self.play_original, self.delete):
            brow.addWidget(b)
        brow.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addWidget(self.problem)
        lay.addWidget(self.input)
        lay.addWidget(self.meter)
        lay.addLayout(top)
        lay.addWidget(self.monitor_hint)
        lay.addWidget(self.info)
        lay.addLayout(frow)
        lay.addStretch(1)
        lay.addWidget(QLabel("Recordings"))
        lay.addWidget(self.list)
        lay.addLayout(brow)

        self.toggle.clicked.connect(self.toggle_recording)
        self.play.clicked.connect(self.play_selected)
        self.play_original.clicked.connect(lambda: self.play_selected(original=True))
        self.delete.clicked.connect(self.delete_selected)
        self.open.clicked.connect(self.open_folder)
        self.change_folder.clicked.connect(self.choose_folder)
        self.list.itemSelectionChanged.connect(self._selection_changed)
        self.list.itemDoubleClicked.connect(lambda _i: self.play_selected())
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self._pa_problem = self.c.portaudio_problem()
        if self._pa_problem:
            self.problem.setText(self._pa_problem)
            self.toggle.setEnabled(False)
        self._show_input()
        self.reload_list()

    # ---- display ---------------------------------------------------------------------------
    def _show_input(self) -> None:
        dev = self.c.cfg.input_device
        label = next((lab for val, lab in self.c.input_devices() if val == dev), dev or "System default")
        self.input.setText(f"Input: {label} (change it on the Mic tab; shape the sound on the Voice tab)")
        folder = self.c.recordings_dir
        note = "" if paths_ok(folder) else "  (not available right now: takes go to the fallback folder)"
        self.folder.setText(f"Saving to: {folder}{note}")

    def showEvent(self, event):
        super().showEvent(event)
        if self._rec is None:
            self._show_input()
            self.reload_list()

    @property
    def recording(self) -> bool:
        return self._rec is not None

    def reload_list(self) -> None:
        keep = self._selected_path()
        self.list.clear()
        folders = [Path(self.c.recordings_dir)]
        from vtt import paths
        fb = paths.fallback_recordings_dir()
        if fb not in folders and fb.exists():
            folders.append(fb)
        rows = []
        for f in folders:
            rows += audio.list_recordings(f)
        rows.sort(key=lambda r: r["mtime"], reverse=True)
        for rec in rows:
            item = QListWidgetItem(describe(rec))
            item.setData(256, rec)
            self.list.addItem(item)
            if keep and rec["path"] == keep:
                self.list.setCurrentItem(item)
        if not rows:
            self.list.addItem("No recordings yet. Press Start recording.")
            self.list.item(0).setFlags(self.list.item(0).flags() & ~self.list.item(0).flags().ItemIsSelectable)
        self._selection_changed()

    def _selected(self):
        item = self.list.currentItem()
        return item.data(256) if item is not None else None

    def _selected_path(self):
        rec = self._selected()
        return rec["path"] if rec else None

    def _selection_changed(self) -> None:
        rec = self._selected()
        self.play.setEnabled(rec is not None)
        self.play_original.setEnabled(rec is not None and rec["original"] is not None)
        self.delete.setEnabled(rec is not None)

    # ---- recording -------------------------------------------------------------------------
    def toggle_recording(self) -> None:
        if self._rec is None:
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        if self._rec is not None:
            return
        folder, note = self.c.usable_recordings_dir()
        path = audio.new_recording_path(folder)
        try:
            rec = self.c.file_recorder_factory(self.c.cfg.input_device, path, self.c.on_level)
            self.c.attach_voice(rec, "record")
            if rec.processor_factory is not None and self.c.cfg.voice_keep_original:
                rec.raw_path = audio.original_path(path)
            self.c.about_to_record.emit()
            rec.start()
        except Exception as e:
            self.info.setText(f"Microphone unavailable: {e}")
            return
        self._rec = rec
        self._started = time.monotonic()
        self.toggle.setText("Stop recording")
        self._show_input()
        self.info.setText(f"Recording to {path}" + (f"\n{note}" if note else ""))
        if note:
            self.c.notify(note)

    def stop(self) -> None:
        rec, self._rec = self._rec, None
        self.toggle.setText("Start recording")
        if rec is None:
            return
        try:
            path, secs = rec.stop()
        except Exception as e:
            self.info.setText(f"Recording stopped with an error ({e}). What was captured so far is in "
                              f"{rec.path}")
            self.reload_list()
            return
        self.last_path = Path(path)
        note = " with the Voice settings applied" if rec.processor_factory is not None else ""
        if getattr(rec, "raw_path", None):
            note += f"; untouched copy kept as {Path(rec.raw_path).name}"
        self.info.setText(f"Saved {secs:.1f} s, 24-bit {rec.samplerate / 1000:g} kHz{note}: {path}")
        self.reload_list()

    def refresh(self) -> None:
        if self._rec is None:
            self.meter.setValue(0)
            return
        secs = int(time.monotonic() - self._started)
        self.elapsed.setText(f"{secs // 60}:{secs % 60:02d}")
        rms, _peak, at = self.c.last_level
        if time.monotonic() - at >= STALE:
            rms = -100.0
        self.meter.setValue(int((max(rms, METER_FLOOR) - METER_FLOOR) / -METER_FLOOR * 1000))

    # ---- the list --------------------------------------------------------------------------
    def play_selected(self, original: bool = False) -> None:
        rec = self._selected()
        if rec is None:
            return
        if self._playing:
            try:
                audio.stop_playback()
            except Exception:
                pass
            self._playing = False
            self.play.setText("Play")
            return
        path = rec["original"] if original and rec["original"] else rec["path"]
        try:
            samples, rate = audio.read_wav(path)
            audio.play(samples, rate)
        except Exception as e:
            self.info.setText(f"Playback failed: {e}")
            return
        self._playing = True
        self.play.setText("Stop")
        QTimer.singleShot(int(len(samples) / rate * 1000) + 200, self._playback_done)

    def _playback_done(self) -> None:
        self._playing = False
        self.play.setText("Play")

    def delete_selected(self) -> None:
        rec = self._selected()
        if rec is None:
            return
        files = [rec["path"]] + ([rec["original"]] if rec["original"] else [])
        failed = [f for f in files if not self.trasher(f)]
        if failed:
            ask = QMessageBox.question(
                self, "Delete permanently?",
                "The Trash is not available for this folder, so this would delete "
                f"{', '.join(f.name for f in failed)} permanently. Delete anyway?")
            if ask != QMessageBox.Yes:
                self.reload_list()
                return
            for f in failed:
                try:
                    f.unlink()
                except OSError as e:
                    self.info.setText(f"Could not delete {f.name}: {e}")
                    break
            self.info.setText(f"Deleted {rec['path'].name} permanently.")
        else:
            self.info.setText(f"Moved {rec['path'].name} to the Trash.")
        self.reload_list()

    def open_folder(self) -> None:
        d = Path(self.c.usable_recordings_dir()[0])
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def choose_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Folder for recordings", str(self.c.recordings_dir))
        if d:
            import dataclasses
            self.c.apply_config(dataclasses.replace(self.c.cfg, recordings_dir=d))
            self._show_input()
            self.reload_list()

    def shutdown(self) -> None:
        self.timer.stop()
        self.stop()


def paths_ok(folder) -> bool:
    from vtt import paths
    return paths.writable_dir(folder)
