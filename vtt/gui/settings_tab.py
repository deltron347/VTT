"""Settings tab: PTT key, model (+ download), language, autostart, sounds, max length."""
import dataclasses

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QProgressBar, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from vtt import config

from .keycapture import KeyCapture


class SettingsTab(QWidget):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.c = controller
        cfg = controller.cfg
        self.key = KeyCapture(controller, cfg.ptt_key)
        self.model = QComboBox()
        self.download_btn = QPushButton("Download")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFormat("%p%")
        self.progress.hide()
        self.language = QLineEdit()
        self.autostart = QCheckBox("Start VTT in the tray at login")
        self.sounds = QCheckBox("Short beeps when recording starts and stops")
        self.max_seconds = QSpinBox()
        self.max_seconds.setRange(5, 1800)
        self.max_seconds.setSuffix(" s")
        self.save_btn = QPushButton("Save")
        self.info = QLabel("")
        self.info.setWordWrap(True)

        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.download_btn)
        model_row.addWidget(self.progress)
        form = QFormLayout()
        form.addRow("Push-to-talk key", self.key)
        form.addRow("Model", model_row)
        form.addRow("Language", self.language)
        form.addRow("Autostart", self.autostart)
        form.addRow("Sounds", self.sounds)
        form.addRow("Max length", self.max_seconds)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.save_btn)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addLayout(buttons)
        lay.addWidget(self.info)
        lay.addStretch(1)

        self._downloading = None
        self.load_from_config()
        self.model.currentIndexChanged.connect(self._update_download_btn)
        self.download_btn.clicked.connect(self.download)
        self.save_btn.clicked.connect(self.save)
        controller.download_progress.connect(self._progress)
        controller.download_finished.connect(self._download_finished)
        controller.config_changed.connect(self.load_from_config)

    def _fill_models(self, current: str) -> None:
        self.model.blockSignals(True)
        self.model.clear()
        for name in config.MODELS:
            label = name + ("" if self.c.is_downloaded(name) else " (not downloaded)")
            self.model.addItem(label, name)
        self.model.setCurrentIndex(max(self.model.findData(current), 0))
        self.model.blockSignals(False)
        self._update_download_btn()

    def load_from_config(self) -> None:
        cfg = self.c.cfg
        self.key.set_key(cfg.ptt_key)
        self._fill_models(cfg.model)
        self.language.setText(cfg.language)
        self.autostart.setChecked(cfg.autostart)
        self.sounds.setChecked(cfg.sounds)
        self.max_seconds.setValue(cfg.max_seconds)

    def _update_download_btn(self, *_):
        name = self.model.currentData()
        self.download_btn.setEnabled(self._downloading is None and bool(name)
                                     and not self.c.is_downloaded(name))

    def download(self) -> None:
        name = self.model.currentData()
        if not name or self._downloading:
            return
        self._downloading = name
        self.download_btn.setEnabled(False)
        self.progress.setValue(0)
        self.progress.show()
        self.info.setText(f"Downloading {name}…")
        self.c.download(name)

    def _progress(self, done: int, total: int) -> None:
        if total > 0:
            self.progress.setValue(min(100, int(done * 100 / total)))

    def _download_finished(self, name: str, ok: bool, err: str) -> None:
        self._downloading = None
        self.progress.hide()
        self.info.setText(f"{name} downloaded." if ok else f"Download of {name} failed: {err}")
        self._fill_models(self.model.currentData() or self.c.cfg.model)

    def save(self) -> None:
        cfg = dataclasses.replace(
            self.c.cfg,
            ptt_key=self.key.key,
            model=self.model.currentData() or self.c.cfg.model,
            language=self.language.text().strip() or "en",
            autostart=self.autostart.isChecked(),
            sounds=self.sounds.isChecked(),
            max_seconds=self.max_seconds.value())
        self.c.apply_config(cfg)
        self.info.setText("Saved.")
