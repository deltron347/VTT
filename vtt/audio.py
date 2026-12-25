"""Recording, level meter maths and playback. sounddevice is imported lazily."""
import threading

import numpy as np

CLIP_DB = -1.0
DEFAULT_DEVICE = ("", "System default (PipeWire)")


def _db(x: float) -> float:
    if x <= 1e-5:
        return -100.0
    return max(-100.0, float(20.0 * np.log10(x)))


def levels(block) -> tuple[float, float]:
    """Return (rms_dbfs, peak_dbfs) of a block, floor -100.0."""
    a = np.asarray(block, dtype=np.float64)
    if a.size == 0:
        return (-100.0, -100.0)
    return (_db(float(np.sqrt(np.mean(a * a)))), _db(float(np.max(np.abs(a)))))


class PeakHold:
    def __init__(self, hold_seconds: float = 1.5):
        self.hold = hold_seconds
        self._peak = -100.0
        self._at = 0.0

    def update(self, peak_db: float, now: float) -> float:
        if peak_db >= self._peak or now - self._at >= self.hold:
            self._peak = peak_db
            self._at = now
        return self._peak


class QuietDetector:
    def __init__(self, window: float = 2.0, threshold_db: float = -50.0):
        self.window = window
        self.threshold = threshold_db
        self._items: list[tuple[float, float]] = []

    def update(self, rms_db: float, now: float) -> bool:
        self._items.append((now, rms_db))
        # keep one sample older than the window so coverage can be judged
        while len(self._items) > 1 and self._items[1][0] <= now - self.window:
            self._items.pop(0)
        if now - self._items[0][0] < self.window:
            return False
        return all(r < self.threshold for t, r in self._items if t >= now - self.window)


def _sd(sd=None):
    if sd is not None:
        return sd
    import sounddevice
    return sounddevice


def _friendly(name: str) -> str:
    low = name.lower()
    if low.startswith("alsa_input."):
        return f"Built-in / wired mic ({name.split('.', 1)[1]})"
    if low.startswith("bluez_input."):
        return "Bluetooth headset mic"
    return name


def input_devices(sd=None, saved: str = "") -> list[tuple[str, str]]:
    """(id, label) pairs of real microphones. The id is "name, host API", which
    sounddevice matches exactly; "" means the system default.

    Only PipeWire's PulseAudio view is queried: ALSA and JACK each repeat every
    PipeWire node again (that is why the list used to show ~27 entries), and
    ".monitor" sources are just loopbacks of speakers. If the PulseAudio view is
    missing (non-PipeWire system) every non-monitor input is kept instead.
    A saved choice that is no longer present stays selectable so it never breaks."""
    default = [DEFAULT_DEVICE]
    try:
        sd = _sd(sd)
        pulse, other = [], []
        for d in sd.query_devices():
            if d.get("max_input_channels", 0) <= 0:
                continue
            name = d["name"]
            low = name.lower()
            if low.endswith(".monitor") or name == "Default Source":
                continue
            if "clean" in low or "echo" in low:  # noise-suppressed / echo-cancel copies
                continue
            try:
                api = sd.query_hostapis(d["hostapi"])["name"]
            except Exception:
                api = "?"
            dev_id = f"{name}, {api}" if api != "?" else name
            (pulse if api == "PulseAudio" else other).append((dev_id, _friendly(name)))
        found = pulse or other
        if saved and saved not in [i for i, _ in found]:
            found.append((saved, f"{saved.split(',')[0]} (not listed)"))
        return default + found
    except Exception:
        return default


def resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    """Resample mono float32 audio from src Hz to dst Hz.

    Downsampling low-passes with a windowed-sinc FIR just below the new Nyquist
    frequency, then interpolates onto the new sample grid. Good enough for speech.
    """
    if src == dst:
        return x
    n_out = int(round(len(x) * dst / src))
    if len(x) == 0 or n_out == 0:
        return np.zeros(0, np.float32)
    y = x.astype(np.float64, copy=False)
    if dst < src:
        taps = 255
        fc = 0.45 * dst / src  # cutoff in cycles per input sample (0.45 of the new rate)
        n = np.arange(taps) - (taps - 1) / 2
        h = 2 * fc * np.sinc(2 * fc * n) * np.blackman(taps)
        h /= h.sum()
        y = np.convolve(y, h, mode="same")
    t = np.arange(n_out) * (src / dst)
    return np.interp(t, np.arange(len(y)), y).astype(np.float32)


class Recorder:
    def __init__(self, device: str = "", samplerate: int = 16000, on_level=None, sd=None):
        self.device = device
        self.samplerate = samplerate
        self.on_level = on_level
        self.max_seconds = None
        self._sd = sd
        self._stream = None
        self._chunks: list = []
        self._count = 0
        self._lock = threading.Lock()
        self.running = False
        self.capture_rate = samplerate  # the rate the device actually opened at

    def _open_rate(self, sd) -> int:
        """16 kHz when the device accepts it; otherwise the device's own rate.

        PipeWire's JACK and PulseAudio devices only open at the server rate (48 kHz);
        the audio is then resampled to 16 kHz in stop().
        """
        check = getattr(sd, "check_input_settings", None)
        if check is None:
            return self.samplerate
        device = self.device or None
        try:
            check(device=device, samplerate=self.samplerate, channels=1, dtype="float32")
            return self.samplerate
        except Exception:
            return int(sd.query_devices(device, "input")["default_samplerate"])

    def _callback(self, indata, frames, time_info, status):
        block = indata[:, 0].copy()
        with self._lock:
            if self.max_seconds is None or self._count < self.max_seconds * self.capture_rate:
                self._chunks.append(block)
                self._count += len(block)
        if self.on_level is not None:
            try:
                self.on_level(*levels(block))
            except Exception:
                pass

    def start(self) -> None:
        if self.running:
            return
        sd = _sd(self._sd)
        with self._lock:
            self._chunks = []
            self._count = 0
        self.capture_rate = self._open_rate(sd)
        self._stream = sd.InputStream(
            samplerate=self.capture_rate, channels=1, dtype="float32",
            device=self.device or None, callback=self._callback)
        try:
            self._stream.start()
        except BaseException:
            stream, self._stream = self._stream, None
            try:
                stream.close()
            except Exception:
                pass
            raise
        self.running = True

    def stop(self) -> np.ndarray:
        stream, self._stream = self._stream, None
        self.running = False
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()
        with self._lock:
            chunks, self._chunks = self._chunks, []
        if not chunks:
            return np.zeros(0, np.float32)
        if self.max_seconds is not None:
            chunks = [np.concatenate(chunks)[: int(self.max_seconds * self.capture_rate)]]
        audio = np.concatenate(chunks).astype(np.float32, copy=False)
        return resample(audio, self.capture_rate, self.samplerate)


def play(samples, samplerate: int = 16000, sd=None) -> None:
    _sd(sd).play(samples, samplerate)
