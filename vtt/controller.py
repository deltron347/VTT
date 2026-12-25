"""Glue between the pure modules and the Qt GUI. Owns config, engine, output, recorder and PTT.

Threading: the hotkey thread emits `ptt_requested`; worker and download threads hand their
results back through Qt signals, so every slot here and in the GUI runs on the GUI thread.
"""
import logging
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal, Slot

from . import autostart, config, history, models, monitor, paths, ptt, vmic, voice, wer
from .models import ModelMissing

log = logging.getLogger(__name__)

IDLE, RECORDING, TRANSCRIBING, ERROR = "idle", "recording", "transcribing", "error"
NOTIFY_TIMEOUT = 10
PORTAUDIO_MISSING = "PortAudio missing: run scripts/install.sh"
_DEFERRED = "deferred"  # internal delivery outcome: the PTT key was down, hold the text again


def portaudio_problem(importer=None) -> Optional[str]:
    """None if sounddevice (PortAudio) imports, else a short message for the GUI."""
    import importlib
    try:
        (importer or importlib.import_module)("sounddevice")
    except (OSError, ImportError):
        return PORTAUDIO_MISSING
    return None


def _file_recorder(device, path, on_level):
    from . import audio
    return audio.FileRecorder(device=device, path=path, on_level=on_level)


def _voice_test_recorder(device, on_level):
    from . import audio
    return audio.Recorder(device=device, samplerate=audio.VOICE_RATE, on_level=on_level)


def _shared_mic(device, chain_factory):
    return vmic.SharedMic(device, chain_factory)


def _monitor(device, chain_factory):
    return monitor.Monitor(device, chain_factory)


class Controller(QObject):
    monitor_changed = Signal(bool)
    state_changed = Signal(str)
    transcribed = Signal(str, float)
    message = Signal(str)
    download_progress = Signal(int, int)
    download_finished = Signal(str, bool, str)  # name, ok, error text
    ptt_requested = Signal(str)
    delivered = Signal(str)  # typed | clipboard | interrupted | failed | empty
    paused_changed = Signal(bool)
    config_changed = Signal()
    key_captured = Signal(str)
    about_to_record = Signal()  # emitted on the GUI thread just before a recorder opens
    _call = Signal(object, object)  # (callback, result): runs callback on the GUI thread

    def __init__(self, config_path: Path, state_dir: Path, engine, worker,
                 recorder_factory: Callable, output, sound_player: Callable[[str], None],
                 runner=subprocess.run, autostart_exec: str = "", autostart_dir: Optional[Path] = None,
                 is_downloaded=models.is_downloaded, downloader=models.download,
                 device_lister=None, output_worker=None, spawn=None, portaudio_check=None,
                 parent=None):
        super().__init__(parent)
        self.config_path = Path(config_path)
        self.state_dir = Path(state_dir)
        self.cfg = config.load(self.config_path)
        self.engine = engine
        self.worker = worker
        self.recorder_factory = recorder_factory
        self.voice_test_recorder_factory = _voice_test_recorder  # (device, on_level) -> 48 kHz Recorder
        self.shared_mic_factory = _shared_mic                    # (device, chain_factory) -> SharedMic
        self._shared = None
        self.monitor_factory = _monitor
        self._monitor = None  # never saved in the config: monitoring is off at every start
        self.file_recorder_factory = _file_recorder  # (device, path, on_level) -> FileRecorder
        self._recordings_dir_override = None  # tests
        self.output = output
        self.sound_player = sound_player
        self._run = runner
        self.autostart_exec = autostart_exec
        self.autostart_dir = autostart_dir
        self._is_downloaded = is_downloaded
        self._downloader = downloader
        self._device_lister = device_lister
        if output_worker is None:
            from .engine import EngineWorker  # a generic FIFO thread: keeps delivery order
            output_worker = EngineWorker()
            output_worker.name = "vtt-output"
            output_worker.start()
        self.output_worker = output_worker
        self._spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self._portaudio_check = portaudio_check or portaudio_problem
        self._held = []  # finished texts waiting for the PTT key to be released
        # Texts whose queued delivery found the key down; they were dictated before anything in
        # _held, so they are delivered first, in their own order.
        self._deferred = []
        # Set while the PTT key is physically down (START until STOP/CANCEL, or after a
        # length-capped STOP until RELEASE). Read by the output thread before it types.
        self._key_down = threading.Event()
        self._delivering = 0  # deliveries submitted to the output thread and not yet done
        self.history_path = self.state_dir / "accuracy_history.jsonl"
        self.ptt = ptt.PTT(max_seconds=float(self.cfg.max_seconds))
        self.ptt.paused = self.cfg.paused
        self.hotkey = None
        self.state = IDLE
        self.last_message = ""
        self.last_delivery_error = None
        self.accuracy_sink: Optional[Callable] = None
        # Set by the main window: PTT routes to the Accuracy tab while it is current and active.
        self.accuracy_route: Optional[Callable[[], bool]] = None
        self.accuracy_ptt_sink: Optional[Callable] = None
        self.last_level = (-100.0, -100.0, 0.0)  # rms_db, peak_db, monotonic time
        self._recorder = None
        self._pending = 0
        self.engine.set_language(self.cfg.language)
        self._call.connect(self._on_call)
        self.ptt_requested.connect(self.on_ptt)
        self.download_finished.connect(self._on_downloaded)

    # ---- plumbing -------------------------------------------------------
    @Slot(object, object)
    def _on_call(self, fn, result):
        try:
            fn(result)
        except Exception:
            log.exception("callback failed")

    def _post(self, fn):
        """Wrap fn so it runs on the GUI thread whatever thread calls the wrapper."""
        return lambda result: self._call.emit(fn, result)

    def _set_state(self, state: str) -> None:
        self.state = state
        self.state_changed.emit(state)

    def _say(self, text: str) -> None:
        self.last_message = text
        self.message.emit(text)

    def notify(self, text: str) -> None:
        """notify-send on the output thread (never blocks the GUI); errors are swallowed."""
        def job():
            try:
                self._run(["notify-send", "-a", "VTT", "-i", "vtt", "VTT", text],
                          timeout=NOTIFY_TIMEOUT, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)
            except Exception:
                pass
        self.output_worker.submit(job, lambda _r: None)

    def portaudio_problem(self):
        return self._portaudio_check()

    def _error(self, text: str, notify: bool = False) -> None:
        log.warning("%s", text)
        self._say(text)
        self._set_state(ERROR)
        if notify:
            self.notify(text)

    def on_level(self, rms_db: float, peak_db: float) -> None:
        """Called from the audio thread: store only, never touch widgets."""
        self.last_level = (rms_db, peak_db, time.monotonic())

    def _beep(self, kind: str) -> None:
        if self.cfg.sounds:
            try:
                self.sound_player(kind)
            except Exception:
                pass

    # ---- voice chain ------------------------------------------------------
    def voice_factory(self, purpose: str, cfg=None):
        """A function (samplerate) -> VoiceChain for "record", "dictation" or "share", or None when
        that use is switched off. A chain that cannot be built (a missing library) is reported once
        and the audio is then simply left as it is."""
        settings = voice.settings_for(cfg or self.cfg, purpose)
        if settings is None:
            return None

        def make(rate: int):
            try:
                chain = voice.VoiceChain(settings, rate)
            except Exception as e:
                log.warning("voice chain unavailable: %s", e)
                self._call.emit(lambda _r: self._say(f"Voice cleanup unavailable: {e}"), None)
                return None
            if settings.noise and not chain.noise_cleanup_active and purpose != "dictation":
                self._call.emit(lambda _r: self._say(
                    "Noise cleanup is not installed: run scripts/install.sh"), None)
            return chain
        return make

    @property
    def recordings_dir(self) -> Path:
        """The folder takes are saved in (from Settings, default /media/narration)."""
        if self._recordings_dir_override is not None:
            return self._recordings_dir_override
        return Path(self.cfg.recordings_dir or paths.DEFAULT_RECORDINGS)

    @recordings_dir.setter
    def recordings_dir(self, value) -> None:
        self._recordings_dir_override = Path(value)

    def usable_recordings_dir(self):
        """(folder, note). If the chosen folder cannot be written (drive not mounted, no
        permission) the take goes to ~/Music/Narration instead and `note` says why."""
        want = self.recordings_dir
        if paths.writable_dir(want):
            return want, ""
        fb = paths.fallback_recordings_dir()
        paths.writable_dir(fb)
        return fb, f"{want} is not available (not mounted, or no permission), so this take was saved in {fb}"

    @property
    def monitoring(self) -> bool:
        return self._monitor is not None

    def set_monitor(self, on: bool) -> None:
        """Hear your processed voice in the headphones (never recorded, off at every start)."""
        if on and self._monitor is None:
            mon = self.monitor_factory(self.cfg.input_device, self.voice_factory("share"))
            try:
                mon.start()
            except Exception as e:
                self._say(f"Monitor could not start: {e}")
                self.monitor_changed.emit(False)
                return
            self._monitor = mon
        elif not on and self._monitor is not None:
            self._monitor.stop()
            self._monitor = None
        self.monitor_changed.emit(self.monitoring)

    def share_status(self) -> str:
        if not self.cfg.voice_share:
            return ""
        if self._shared is not None and self._shared.running:
            return "On: other apps can pick \"VTT Microphone\" (only while VTT is running)."
        return "Could not start: " + (self._share_error or "unknown")

    _share_error = ""

    def sync_shared_mic(self, restart: bool = False) -> None:
        """Make the shared microphone match the settings (start, stop or rebuild it)."""
        want = self.cfg.voice_share and self.voice_factory("share") is not None
        if self._shared is not None and (not want or restart):
            self._shared.stop()
            self._shared = None
        if want and self._shared is None:
            mic = self.shared_mic_factory(self.cfg.input_device, self.voice_factory("share"))
            try:
                mic.start()
            except Exception as e:
                log.warning("shared microphone failed: %s", e)
                self._share_error = str(e)
                self._shared = None
                self._say(f"VTT Microphone could not start: {e}")
                return
            self._shared = mic
            self._share_error = ""

    def attach_voice(self, rec, purpose: str) -> None:
        rec.processor_factory = self.voice_factory(purpose)

    # ---- dictation ------------------------------------------------------
    @Slot(str)
    def on_ptt(self, action: str) -> None:
        if action == ptt.START:
            self._start()
        elif action == ptt.STOP:
            self._stop()
        elif action == ptt.CANCEL:
            self._cancel()
        elif action == ptt.RELEASE:
            self._release()

    def record_start(self) -> None:
        """Start a take from the Accuracy RECORD button: no PTT key is held."""
        self._start(hotkey=False)

    def record_stop(self) -> None:
        """Stop a take started by record_start."""
        self._stop(hotkey=False)

    def _key_released(self) -> None:
        self._key_down.clear()
        self._flush_held()

    def _start(self, hotkey: bool = True) -> None:
        if self.cfg.paused or self._recorder is not None:
            return
        if hotkey:
            self._key_down.set()
            if self._delivering:
                # Typing under the held PTT key would turn letters into Ctrl+letter shortcuts.
                try:
                    self.output.interrupt()
                except Exception:
                    log.exception("interrupt failed")
        try:
            rec = self.recorder_factory(self.cfg.input_device, self.on_level)
            rec.max_seconds = self.cfg.max_seconds
            self.attach_voice(rec, "dictation")
            self.about_to_record.emit()
            # The 80 ms beep starts first and may still be playing when the stream opens, so
            # it can be recorded; it is a tone, not speech, and the VAD filter
            # (vad_filter=True in the engine) drops it before transcription.
            self._beep("start")
            rec.start()
        except Exception as e:
            # A hotkey START that failed still has the key held: its release (STOP/CANCEL
            # with no recorder) clears the flag and flushes held results.
            if not hotkey:
                self._key_down.clear()
            self._error(f"Microphone unavailable: {e}")
            return
        self._recorder = rec
        log.info("recording started")
        self._set_state(RECORDING)

    def _take_audio(self):
        rec, self._recorder = self._recorder, None
        if rec is None:
            return None
        try:
            return rec.stop()
        except Exception as e:
            self._error(f"Microphone unavailable: {e}")
            return None

    def _release(self) -> None:
        """The key went up after a length-capped STOP: held results may now be typed."""
        self._key_released()

    def _cancel(self) -> None:
        if self._recorder is None:
            self._key_released()
            return
        self._take_audio()
        if self.state != ERROR:
            log.info("recording cancelled")
            self._set_state(IDLE if self._pending == 0 else TRANSCRIBING)
        self._key_released()

    def _stop(self, hotkey: bool = True) -> None:
        if hotkey:  # the Accuracy button leaves the key state to the hotkey
            if self.ptt.capped:
                # The length cap stopped the take but the key is still held: hold every
                # result until RELEASE.
                self._key_down.set()
            else:
                self._key_down.clear()
        if self._recorder is None:
            self._flush_held()
            return
        audio = self._take_audio()
        self._flush_held()
        if audio is None:
            return
        self._beep("stop")
        sink = self.accuracy_sink
        if sink is None and self.accuracy_route is not None and self.accuracy_ptt_sink is not None:
            try:
                if self.accuracy_route():
                    sink = self.accuracy_ptt_sink
            except Exception:
                log.exception("accuracy route check failed")
        log.info("recording stopped: %.1f s of audio", len(audio) / 16000)
        self._pending += 1
        self._set_state(TRANSCRIBING)
        model = self.cfg.model
        self.worker.submit(lambda: self.engine.transcribe(audio, model=model),
                           self._post(lambda r: self._transcribed(r, sink, audio)))

    def _transcribed(self, result, sink, audio) -> None:
        self._pending -= 1
        if isinstance(result, ModelMissing):
            self._error(f"Model {result.args[0] if result.args else self.cfg.model} "
                        "is not downloaded: open VTT > Settings", notify=True)
            return
        if isinstance(result, Exception):
            self._error(f"Transcription failed: {result}", notify=True)
            return
        text = result.text
        log.info("transcribed %d chars in %.2f s with %s", len(text), result.seconds, result.model)
        self.transcribed.emit(text, result.seconds)
        if sink is not None:
            try:
                sink(result, audio)
            except Exception:
                log.exception("accuracy sink failed")
        elif self._recorder is not None or self._key_down.is_set():
            # The PTT key is held: typing now would turn letters into Ctrl+letter shortcuts.
            self._held.append(text)
        else:
            self._deliver(text)
        if self._recorder is None and self._pending == 0:
            self._set_state(IDLE)

    def _flush_held(self) -> None:
        if self._key_down.is_set():
            return
        held = self._deferred + self._held
        self._deferred, self._held = [], []
        for text in held:
            self._deliver(text)

    def _deliver(self, text: str) -> None:
        mode = self.cfg.output_mode
        output = self.output
        key_down = self._key_down

        def job():
            if key_down.is_set():
                return _DEFERRED, None  # queued behind a delivery the key interrupted
            outcome = output.deliver(text, mode)
            return outcome, output.last_error
        self._delivering += 1
        self.output_worker.submit(job, self._post(lambda r: self._delivered_done(r, text)))

    def _delivered_done(self, r, text: str = "") -> None:
        self._delivering -= 1
        if isinstance(r, Exception):
            outcome, err = "failed", str(r)
        else:
            outcome, err = r
        if outcome == _DEFERRED:
            self._deferred.append(text)
            self._flush_held()  # no-op while the key is down
            return
        log.info("delivery: %s", outcome)
        self.last_delivery_error = err
        if outcome == "failed":
            self._say("Could not type or copy the text: " + (err or "unknown"))
        self.delivered.emit(outcome)

    # ---- settings -------------------------------------------------------
    def set_paused(self, paused: bool) -> None:
        paused = bool(paused)
        self.ptt.paused = paused
        if paused and self._recorder is not None:
            self._cancel()
        if self.cfg.paused != paused:
            self.cfg.paused = paused
            self._save()
        self.paused_changed.emit(paused)

    def _save(self) -> None:
        try:
            config.save(self.cfg, self.config_path)
        except OSError as e:
            self._say(f"Could not save settings: {e}")

    def apply_config(self, cfg: config.Config) -> None:
        old = self.cfg
        self.cfg = cfg
        self._save()
        self.engine.set_language(cfg.language)
        self.ptt.max_seconds = float(cfg.max_seconds)
        self.ptt.paused = cfg.paused
        if cfg.paused and self._recorder is not None:
            self._cancel()
        if self.hotkey is not None and cfg.ptt_key != old.ptt_key:
            try:
                self.hotkey.set_key(cfg.ptt_key)
            except ValueError as e:
                self._say(str(e))
        if cfg.model != old.model:
            self.load_model()
        if self.autostart_dir is not None:
            try:
                autostart.set_enabled(cfg.autostart, self.autostart_exec, self.autostart_dir)
            except OSError as e:
                self._say(f"Could not change autostart: {e}")
        if cfg.paused != old.paused:
            self.paused_changed.emit(cfg.paused)
        if (cfg.voice_share != old.voice_share or cfg.input_device != old.input_device
                or (cfg.voice_share and voice.settings_from_config(cfg) != voice.settings_from_config(old))
                or cfg.voice_preset != old.voice_preset):
            self.sync_shared_mic(restart=cfg.voice_share and old.voice_share)
        if self._monitor is not None and (
                cfg.input_device != old.input_device
                or voice.settings_for(cfg, "share") != voice.settings_for(old, "share")):
            self.set_monitor(False)
            self.set_monitor(True)
        self.config_changed.emit()

    def load_model(self, name: Optional[str] = None) -> None:
        name = name or self.cfg.model

        def done(r):
            if isinstance(r, ModelMissing):
                self._say(f"Model {name} is not downloaded: open VTT > Settings")
            elif isinstance(r, Exception):
                self._error(f"Could not load model {name}: {r}")
            else:
                log.info("model %s loaded", name)
                self._say(f"Model {name} ready")
        self.worker.submit(lambda: self.engine.load(name), self._post(done))

    def load_configured_if_downloaded(self) -> bool:
        try:
            ok = self._is_downloaded(self.cfg.model)
        except Exception:
            ok = False
        if ok:
            self.load_model()
        return ok

    def is_downloaded(self, name: str) -> bool:
        try:
            return bool(self._is_downloaded(name))
        except Exception:
            return False

    def downloaded_models(self) -> list:
        return [n for n in config.MODELS if self.is_downloaded(n)]

    def input_devices(self) -> list:
        if self._device_lister is None:
            from . import audio
            return audio.input_devices(saved=self.cfg.input_device)
        return self._device_lister()

    def attach_hotkey(self, listener) -> None:
        self.hotkey = listener

    def capture_key(self) -> bool:
        if self.hotkey is None:
            return False
        self.hotkey.capture_next(self.key_captured.emit)
        return True

    def cancel_capture(self) -> None:
        if self.hotkey is not None:
            self.hotkey.capture_next(None)

    def download(self, name: str) -> None:
        def progress(done, total):
            self.download_progress.emit(int(done), int(total))

        def run():
            try:
                self._downloader(name, progress)
            except Exception as e:
                log.warning("download of %s failed: %s", name, e)
                self.download_finished.emit(name, False, str(e))
                return
            self.download_finished.emit(name, True, "")
        self._spawn(run)

    def _on_downloaded(self, name: str, ok: bool, _err: str) -> None:
        if ok and name == self.cfg.model:
            self.load_model(name)

    # ---- accuracy -------------------------------------------------------
    def compare(self, audio, names, on_row: Callable, on_done: Callable[[], None]) -> None:
        if not names:
            on_done()
            return
        self._pending += 1
        self._set_state(TRANSCRIBING)
        for n in names:
            self.worker.submit(lambda n=n: self.engine.transcribe(audio, model=n),
                               self._post(on_row))
        restore = self.cfg.model

        def finish(r):
            self._pending -= 1
            if isinstance(r, Exception):
                self._say(f"Could not reload model {restore}: {r}")
            if self._recorder is None and self._pending == 0:
                self._set_state(IDLE)
            on_done()
        self.worker.submit(lambda: self.engine.load(restore), self._post(finish))

    def record_accuracy(self, reference: str, result) -> float:
        w = wer.wer(reference, result.text)
        try:
            history.append(self.history_path, {
                "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "model": result.model, "wer": w, "seconds": round(result.seconds, 3)})
        except OSError as e:
            self._say(f"Could not write history: {e}")
        return w

    def accuracy_averages(self) -> dict:
        return history.averages(self.history_path)

    def shutdown(self) -> None:
        if self.hotkey is not None:
            self.hotkey.stop()
            if self.hotkey.is_alive():
                self.hotkey.join(timeout=1.0)
        self._take_audio()
        if self._shared is not None:
            self._shared.stop()
            self._shared = None
        self.set_monitor(False)
        for w in (self.worker, self.output_worker):
            stop = getattr(w, "stop", None)
            if stop is not None:
                stop()
