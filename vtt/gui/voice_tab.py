"""Voice tab: one set of simple controls that shapes the microphone everywhere VTT uses it.

The controls change the saved settings immediately. To judge them, record 5 seconds once and then
move the sliders: "Play with settings" always re-processes that same take, so every change can be
compared against the original sound, with numbers for background noise and voice level.
"""
import dataclasses
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
                               QLabel, QProgressBar, QPushButton, QScrollArea, QSlider, QVBoxLayout,
                               QWidget)

from vtt import audio, rnnoise, voice
from vtt.gui import MONITOR_HINT, make_monitor_button

TEST_SECONDS = 5
METER_FLOOR = -60.0
STALE = 0.25
HELP_STYLE = "color: #6b7280; font-size: 11px;"


class _Row:
    """name | slider | value, with one plain-language line underneath."""

    def __init__(self, grid: QGridLayout, row: int, name: str, lo: int, hi: int, fmt, help_text: str):
        self.fmt = fmt
        self.name = QLabel(name)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(lo, hi)
        self.slider.setTickPosition(QSlider.NoTicks)
        self.value = QLabel("")
        self.value.setMinimumWidth(64)
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.help = QLabel(help_text)
        self.help.setStyleSheet(HELP_STYLE)
        self.help.setWordWrap(True)
        grid.addWidget(self.name, row * 2, 0)
        grid.addWidget(self.slider, row * 2, 1)
        grid.addWidget(self.value, row * 2, 2)
        grid.addWidget(self.help, row * 2 + 1, 1, 1, 2)
        self.slider.valueChanged.connect(self._show)

    def _show(self, v: int) -> None:
        self.value.setText(self.fmt(v))

    def set(self, v: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(v))
        self.slider.blockSignals(False)
        self._show(int(v))

    def setEnabled(self, on: bool) -> None:
        for w in (self.name, self.slider, self.value):
            w.setEnabled(on)


def _amount(v: int) -> str:
    return "Off" if v == 0 else f"{v}%"


class VoiceTab(QWidget):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.raw = None            # last test take, 48 kHz mono float32 (never changed)
        self._cache = {}           # settings -> processed take
        self._rec = None
        self._loading = False

        body = QWidget()
        outer = QVBoxLayout(body)

        self.intro = QLabel(
            "These controls shape your voice for recordings, dictation and (optionally) other apps. "
            "VTT never changes your sound card's own level: that stays where it is, so it cannot "
            "distort. Everything here is applied in software on top of it.")
        self.intro.setWordWrap(True)
        outer.addWidget(self.intro)

        top = QHBoxLayout()
        top.addWidget(QLabel("Preset"))
        self.preset = QComboBox()
        for key, (label, _s) in voice.PRESETS.items():
            self.preset.addItem(label, key)
        self.preset.addItem("Custom (your own settings)", "custom")
        top.addWidget(self.preset, 1)
        self.monitor = make_monitor_button(controller)
        top.addWidget(self.monitor)
        outer.addLayout(top)
        mh = QLabel(MONITOR_HINT)
        mh.setStyleSheet(HELP_STYLE)
        mh.setWordWrap(True)
        outer.addWidget(mh)

        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self.gain = _Row(grid, 0, "Mic level", voice.GAIN_RANGE[0], voice.GAIN_RANGE[1],
                         lambda v: f"{v:+d} dB",
                         "Makes your voice louder or quieter in software. Use \"Set level for me\" "
                         "below to pick a good value from a test take.")
        self.noise = _Row(grid, 1, "Noise suppression", 0, 100, _amount,
                          "Removes steady background noise such as fans and room hiss, using a small "
                          "neural network (RNNoise). Off at 0; higher is cleaner but can sound slightly "
                          "processed.")
        self.gate = _Row(grid, 2, "Noise gate", 0, 100, _amount,
                         "Turns the sound down between words. Raise it until the room goes quiet "
                         "when you stop talking; too high and word endings get cut off.")
        db = lambda v: f"{v:+d} dB"  # noqa: E731
        self.eq_low = _Row(grid, 3, "EQ low", -12, 12, db,
                           "Body and warmth (below about 120 Hz). Lower it if the voice sounds boomy "
                           "or close to the mic.")
        self.eq_mid = _Row(grid, 4, "EQ mid", -12, 12, db,
                           "Presence around 1 kHz. Cut a little if the voice sounds boxy or nasal.")
        self.eq_high = _Row(grid, 5, "EQ high", -12, 12, db,
                            "Air and consonants (above about 6 kHz). Raise for crispness, lower if "
                            "S sounds are harsh.")
        self.compress = _Row(grid, 6, "Compression", 0, 100, _amount,
                             "Evens out loud and soft words so you do not have to keep adjusting. "
                             "A safety limiter always stops peaks from clipping.")
        self.saturation = _Row(grid, 7, "Saturation", 0, 100, _amount,
                               "Optional subtle tape-style warmth. Keep it low; it rounds the loudest "
                               "peaks and adds a little richness.")
        self.rumble = QCheckBox("Cut low rumble (below 75 Hz): desk thumps, fan hum, breath pops")
        outer.addLayout(grid)
        outer.addWidget(self.rumble)
        self.noise_note = QLabel("")
        self.noise_note.setStyleSheet("color: #d93025;")
        self.noise_note.setWordWrap(True)
        outer.addWidget(self.noise_note)

        # ---- where it is used
        use = QGroupBox("Use this voice for")
        ul = QVBoxLayout(use)
        self.for_record = QCheckBox("Recordings (Record tab)")
        self.keep_original = QCheckBox("Also keep the untouched take next to it (…-original.wav)")
        self.for_dictation = QCheckBox("Dictation (speech to text)")
        self.dictation_denoise = QCheckBox("Dictation uses noise suppression too (can lower accuracy; "
                                           "off is usually best)")
        self.share = QCheckBox("Other apps: offer it as a microphone called \"VTT Microphone\"")
        self.share_status = QLabel("")
        self.share_status.setStyleSheet(HELP_STYLE)
        self.share_status.setWordWrap(True)
        for w in (self.for_record, self.keep_original, self.for_dictation, self.dictation_denoise,
                  self.share, self.share_status):
            ul.addWidget(w)
        self.keep_original.setContentsMargins(24, 0, 0, 0)
        self.dictation_denoise.setContentsMargins(24, 0, 0, 0)
        outer.addWidget(use)

        # ---- test take
        test = QGroupBox("Try it")
        tl = QVBoxLayout(test)
        self.problem = QLabel("")
        self.problem.setStyleSheet("color: #d93025;")
        self.problem.setWordWrap(True)
        self.meter = QProgressBar()
        self.meter.setRange(0, 1000)
        self.meter.setTextVisible(False)
        row = QHBoxLayout()
        self.record = QPushButton(f"Record {TEST_SECONDS} s")
        self.play_original = QPushButton("Play original")
        self.play_processed = QPushButton("Play with settings")
        self.auto = QPushButton("Set level for me")
        self.save = QPushButton("Save both as WAV")
        for b in (self.play_original, self.play_processed, self.auto, self.save):
            b.setEnabled(False)
        for b in (self.record, self.play_original, self.play_processed, self.auto, self.save):
            row.addWidget(b)
        row.addStretch(1)
        self.info = QLabel(f"Record a few seconds of normal speech, then change the sliders and "
                           f"press \"Play with settings\" to hear the difference. Headphones "
                           f"recommended, so the speakers do not feed back into the mic.")
        self.info.setWordWrap(True)
        self.stats = QLabel("")
        self.stats.setWordWrap(True)
        self.stats.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for w in (self.problem, self.meter):
            tl.addWidget(w)
        tl.addLayout(row)
        tl.addWidget(self.info)
        tl.addWidget(self.stats)
        outer.addWidget(test)
        outer.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(scroll)

        self._load_from_config()
        for r in (self.gain, self.noise, self.gate, self.eq_low, self.eq_mid, self.eq_high,
                  self.compress, self.saturation):
            r.slider.valueChanged.connect(self._sliders_changed)
        self.rumble.toggled.connect(self._sliders_changed)
        self.preset.activated.connect(self._preset_chosen)
        for cb in (self.for_record, self.keep_original, self.for_dictation, self.dictation_denoise,
                   self.share):
            cb.toggled.connect(self._uses_changed)
        self.record.clicked.connect(self.start_test)
        self.play_original.clicked.connect(lambda: self._play(False))
        self.play_processed.clicked.connect(lambda: self._play(True))
        self.auto.clicked.connect(self.auto_level)
        self.save.clicked.connect(self.save_clip)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(50)
        self.refresh_timer.timeout.connect(self._tick)
        self.refresh_timer.start()
        self._stats_timer = QTimer(self)
        self._stats_timer.setSingleShot(True)
        self._stats_timer.setInterval(250)
        self._stats_timer.timeout.connect(self._update_stats)
        self._pa_problem = self.c.portaudio_problem()
        if self._pa_problem:
            self.problem.setText(self._pa_problem)
            self.record.setEnabled(False)
        controller.config_changed.connect(self._config_changed)

    # ---- config <-> widgets ---------------------------------------------------------------
    def _load_from_config(self) -> None:
        cfg = self.c.cfg
        self._loading = True
        try:
            s = voice.settings_from_config(cfg)
            self.gain.set(s.gain_db)
            self.noise.set(s.noise)
            self.gate.set(s.gate)
            self.eq_low.set(s.eq_low)
            self.eq_mid.set(s.eq_mid)
            self.eq_high.set(s.eq_high)
            self.compress.set(s.compress)
            self.saturation.set(s.saturation)
            self.rumble.setChecked(s.rumble)
            i = self.preset.findData(cfg.voice_preset)
            self.preset.setCurrentIndex(max(i, 0))
            self.for_record.setChecked(cfg.voice_for_record)
            self.keep_original.setChecked(cfg.voice_keep_original)
            self.for_dictation.setChecked(cfg.voice_for_dictation)
            self.dictation_denoise.setChecked(cfg.voice_dictation_denoise)
            self.share.setChecked(cfg.voice_share)
        finally:
            self._loading = False
        self._enable_states()

    def _enable_states(self) -> None:
        off = self.c.cfg.voice_preset == "off"
        have_nr = rnnoise.available()
        for r in (self.gain, self.gate, self.eq_low, self.eq_mid, self.eq_high,
                  self.compress, self.saturation):
            r.setEnabled(not off)
        self.noise.setEnabled(not off and have_nr)
        self.rumble.setEnabled(not off)
        self.dictation_denoise.setEnabled(have_nr and self.for_dictation.isChecked())
        self.keep_original.setEnabled(self.for_record.isChecked())
        self.noise_note.setText(
            "" if have_nr else "Noise suppression is not installed: run scripts/install.sh again "
                               "(it adds the small RNNoise library).")
        self.share_status.setText(self.c.share_status())

    def _config_changed(self) -> None:
        if not self._loading:
            self._load_from_config()

    def _settings_from_widgets(self) -> voice.VoiceSettings:
        return voice.VoiceSettings(self.gain.slider.value(), self.noise.slider.value(),
                                   self.rumble.isChecked(), self.gate.slider.value(),
                                   self.eq_low.slider.value(), self.eq_mid.slider.value(),
                                   self.eq_high.slider.value(), self.compress.slider.value(),
                                   self.saturation.slider.value())

    def _sliders_changed(self, *_a) -> None:
        if self._loading:
            return
        s = self._settings_from_widgets()
        preset = voice.matching_preset(s)
        cfg = dataclasses.replace(self.c.cfg, voice_preset=preset, **voice.config_fields(s))
        self.c.apply_config(cfg)
        self._changed_settings()

    def _preset_chosen(self, _i: int) -> None:
        key = self.preset.currentData()
        cfg = self.c.cfg
        if key == "custom":
            cfg = dataclasses.replace(cfg, voice_preset="custom")
        elif key == "off":
            cfg = dataclasses.replace(cfg, voice_preset="off")
        else:
            cfg = dataclasses.replace(cfg, voice_preset=key,
                                      **voice.config_fields(voice.preset_settings(key)))
        self.c.apply_config(cfg)
        self._changed_settings()

    def _uses_changed(self, *_a) -> None:
        if self._loading:
            return
        cfg = dataclasses.replace(
            self.c.cfg, voice_for_record=self.for_record.isChecked(),
            voice_keep_original=self.keep_original.isChecked(),
            voice_for_dictation=self.for_dictation.isChecked(),
            voice_dictation_denoise=self.dictation_denoise.isChecked(),
            voice_share=self.share.isChecked())
        self.c.apply_config(cfg)

    def _changed_settings(self) -> None:
        self._enable_states()
        self.play_processed.setEnabled(self.raw is not None)
        self._stats_timer.start()

    # ---- test take ------------------------------------------------------------------------
    def _processed(self):
        """The test take run through the current settings (cached); the original when "Off"."""
        s = voice.settings_for(self.c.cfg, "share")
        if self.raw is None:
            return None
        if s is None:
            return self.raw
        key = s if self.c.cfg.voice_preset != "off" else None
        if key not in self._cache:
            if len(self._cache) > 8:
                self._cache.clear()
            self._cache[key] = voice.VoiceChain(s, audio.VOICE_RATE).process_clip(self.raw)
        return self._cache[key]

    def start_test(self) -> None:
        if self._rec is not None or self.c.state == "recording":
            return
        try:
            rec = self.c.voice_test_recorder_factory(self.c.cfg.input_device, self.c.on_level)
            rec.max_seconds = TEST_SECONDS
            self.c.about_to_record.emit()
            rec.start()
        except Exception as e:
            self.info.setText(f"Microphone unavailable: {e}")
            return
        self._rec = rec
        self.record.setEnabled(False)
        self.info.setText(f"Recording {TEST_SECONDS} s: say something in your normal voice, "
                          f"then pause for a second (the pause lets VTT measure the room).")
        QTimer.singleShot(TEST_SECONDS * 1000, self.stop_test)

    def stop_test(self) -> None:
        rec, self._rec = self._rec, None
        self.record.setEnabled(not self._pa_problem)
        if rec is None:
            return
        try:
            self.raw = rec.stop()
        except Exception as e:
            self.info.setText(f"Recording failed: {e}")
            return
        self._cache.clear()
        have = len(self.raw) > 0
        for b in (self.play_original, self.play_processed, self.auto, self.save):
            b.setEnabled(have)
        self.info.setText("Done. Press \"Play original\" and \"Play with settings\" to compare. "
                          "Change a slider and play again: it uses this same take.")
        self._update_stats()

    def _play(self, processed: bool) -> None:
        if self.raw is None:
            return
        try:
            audio.play(self._processed() if processed else self.raw, audio.VOICE_RATE)
        except Exception as e:
            self.info.setText(f"Playback failed: {e}")

    def _update_stats(self) -> None:
        if self.raw is None:
            return
        before = voice.analyze(self.raw)
        if before is None:
            self.stats.setText("That take is too short to measure.")
            return
        after = voice.analyze(self._processed())
        lines = []

        def fmt(a):
            voice_db = "no speech heard" if a["voice_db"] is None else f"{a['voice_db']:.0f} dBFS"
            return f"background {a['noise_db']:.0f} dBFS, voice {voice_db}, loudest peak {a['peak_db']:.1f} dBFS"
        lines.append(f"Original:  {fmt(before)}")
        lines.append(f"With settings:  {fmt(after)}")
        if before["voice_db"] is not None and after["voice_db"] is not None:
            snr0 = before["voice_db"] - before["noise_db"]
            snr1 = after["voice_db"] - after["noise_db"]
            lines.append(f"Voice stands out from the background by {snr0:.0f} dB originally and "
                         f"{snr1:.0f} dB with these settings (more is better).")
        if before["peak_db"] >= audio.CLIP_DB:
            lines.append("The original touches the maximum: the sound card is clipping. Lower the "
                         "microphone level in your system sound settings, not here.")
        elif before["voice_db"] is not None and before["voice_db"] < -35:
            lines.append("The original voice is very quiet. Move closer to the microphone, or use "
                         "\"Set level for me\".")
        self.stats.setText("\n".join(lines))

    def auto_level(self) -> None:
        stats = voice.analyze(self.raw) if self.raw is not None else None
        g = voice.suggest_gain(stats)
        if g is None:
            self.info.setText("No speech was heard in the test take. Record again while talking.")
            return
        self.gain.slider.setValue(g)  # goes through _sliders_changed -> saved
        self.info.setText(f"Mic level set to {g:+d} dB (aims at a healthy voice level without clipping).")

    def save_clip(self) -> None:
        if self.raw is None:
            return
        try:
            stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
            d = self.c.recordings_dir
            a = audio.write_wav(d / f"voice-test-{stamp}-original.wav", self.raw, audio.VOICE_RATE)
            b = audio.write_wav(d / f"voice-test-{stamp}-processed.wav", self._processed(),
                                audio.VOICE_RATE)
        except Exception as e:
            self.info.setText(f"Could not save: {e}")
            return
        self.info.setText(f"Saved {a.name} and {b.name} in {d}")

    # ---- live level ------------------------------------------------------------------------
    def _tick(self) -> None:
        if self._rec is None:
            self.meter.setValue(0)
            return
        rms, _peak, at = self.c.last_level
        if time.monotonic() - at >= STALE:
            rms = -100.0
        self.meter.setValue(int((max(rms, METER_FLOOR) - METER_FLOOR) / -METER_FLOOR * 1000))

    def shutdown(self) -> None:
        self.refresh_timer.stop()
        self._stats_timer.stop()
        rec, self._rec = self._rec, None
        if rec is not None:
            try:
                rec.stop()
            except Exception:
                pass
