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


def input_devices(sd=None) -> list[tuple[str, str]]:
    """(id, label) pairs. The id is "name, host API", which sounddevice matches exactly
    (a bare name can match several devices); "" means the system default."""
    default = [DEFAULT_DEVICE]
    try:
        sd = _sd(sd)
        found = []
        for d in sd.query_devices():
            if d.get("max_input_channels", 0) <= 0:
                continue
            try:
                api = sd.query_hostapis(d["hostapi"])["name"]
            except Exception:
                api = "?"
            name = d["name"]
            pref = (api in ("PulseAudio", "PipeWire")
                    or "pipewire" in name.lower() or "pulse" in name.lower())
            dev_id = f"{name}, {api}" if api != "?" else name
            found.append((not pref, (dev_id, f"{name} ({api})")))
        found.sort(key=lambda x: x[0])
        return default + [e for _, e in found]
    except Exception:
        return default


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

    def _callback(self, indata, frames, time_info, status):
        block = indata[:, 0].copy()
        with self._lock:
            if self.max_seconds is None or self._count < self.max_seconds * self.samplerate:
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
        self._stream = sd.InputStream(
            samplerate=self.samplerate, channels=1, dtype="float32",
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
        return np.concatenate(chunks).astype(np.float32, copy=False)


def play(samples, samplerate: int = 16000, sd=None) -> None:
    _sd(sd).play(samples, samplerate)
