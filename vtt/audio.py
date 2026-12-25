"""Recording, level meter maths and playback. sounddevice is imported lazily."""
import logging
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
            if "vtt_mic" in low or "vtt microphone" in low:  # VTT's own shared mic: never listen to it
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


VOICE_RATE = 48000


def _through_chain(rec, block):
    """Run one block through rec's voice chain. Never raises: on any failure the raw audio is
    used from then on (a broken filter must not stop a recording)."""
    if rec.on_raw_level is not None:
        try:
            rec.on_raw_level(*levels(block))
        except Exception:
            pass
    chain = rec._chain
    if chain is None or rec._chain_failed:
        return block
    try:
        out = chain.process(block)
        if len(out) == len(block):
            return out
        raise ValueError("voice chain changed the block length")
    except Exception:
        rec._chain_failed = True
        logging.getLogger(__name__).exception("voice chain failed; recording the original sound")
        return block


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
        # Optional voice chain: called as processor_factory(capture_rate) once the rate is known;
        # it returns an object with .process(block) (or None for "leave the audio alone").
        self.processor_factory = None
        self.on_raw_level = None   # (rms_db, peak_db) of the audio before the chain
        self._chain = None
        self._chain_failed = False

    def _open_rate(self, sd) -> int:
        """16 kHz when the device accepts it; otherwise the device's own rate.

        PipeWire's JACK and PulseAudio devices only open at the server rate (48 kHz);
        the audio is then resampled to 16 kHz in stop(). With a voice chain the
        capture is 48 kHz (what the chain and RNNoise work at) and is resampled the same way.
        """
        want = VOICE_RATE if self.processor_factory is not None else self.samplerate
        check = getattr(sd, "check_input_settings", None)
        if check is None:
            return want
        device = self.device or None
        try:
            check(device=device, samplerate=want, channels=1, dtype="float32")
            return want
        except Exception:
            return int(sd.query_devices(device, "input")["default_samplerate"])

    def _callback(self, indata, frames, time_info, status):
        block = indata[:, 0].copy()
        block = _through_chain(self, block)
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
        self._chain = self.processor_factory(self.capture_rate) if self.processor_factory else None
        self._chain_failed = False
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


def stop_playback(sd=None) -> None:
    _sd(sd).stop()


def list_recordings(directory) -> list:
    """Kept takes in `directory`, newest first, as dicts. Reads only WAV headers (fast)."""
    import wave
    from pathlib import Path
    out = []
    try:
        files = [p for p in Path(directory).glob("*.wav") if not p.stem.endswith("-original")]
    except OSError:
        return []
    for p in files:
        try:
            st = p.stat()
            with wave.open(str(p), "rb") as w:
                secs = w.getnframes() / w.getframerate()
                rate, width = w.getframerate(), w.getsampwidth()
        except (OSError, wave.Error, EOFError, ZeroDivisionError):
            continue
        orig = original_path(p)
        out.append({"path": p, "seconds": secs, "bytes": st.st_size, "rate": rate,
                    "bits": width * 8, "mtime": st.st_mtime,
                    "original": orig if orig.exists() else None})
    out.sort(key=lambda r: r["mtime"], reverse=True)
    return out


# ---- keeping a take as an audio file -------------------------------------------------------
# VTT's own dictation capture is 16 kHz mono because that is what speech recognition wants. A
# kept recording is for listening, so FileRecorder captures at the device's own rate (48 kHz
# on PipeWire) and streams 24-bit PCM straight to a WAV file: no downsampling, and a long take
# never builds up in memory.

def read_wav(path):
    """Return (mono float32 samples, samplerate) from a 16- or 24-bit PCM WAV file."""
    import wave
    with wave.open(str(path), "rb") as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        v = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8)
             | (b[:, 2].astype(np.int8).astype(np.int32) << 16))
        data = v.astype(np.float32) / 8388608.0
    else:
        raise ValueError("only 16- and 24-bit WAV files are supported")
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return data, rate


def new_recording_path(directory, now=None):
    """A fresh, sortable file name like voice-2026-12-25_14-30-05.wav (never overwrites)."""
    import time
    from pathlib import Path
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S", now or time.localtime())
    base = Path(directory) / f"voice-{stamp}"
    path, n = base.with_suffix(".wav"), 2
    while path.exists():
        path = Path(f"{base}-{n}.wav")
        n += 1
    return path


def write_wav(path, samples, samplerate: int):
    """Write mono float samples as a 16-bit WAV; returns the Path."""
    import wave
    from pathlib import Path
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(3)
        w.setframerate(samplerate)
        w.writeframes(_pcm24(np.asarray(samples, dtype=np.float32)))
    return path


def original_path(path):
    """Where the untouched copy of a take goes: voice-….wav -> voice-…-original.wav."""
    from pathlib import Path
    path = Path(path)
    return path.with_name(f"{path.stem}-original{path.suffix}")


def _pcm16(block: np.ndarray) -> bytes:
    return (np.clip(block, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _pcm24(block: np.ndarray) -> bytes:
    """24-bit little-endian PCM: 144 dB of range, which is more than any microphone delivers."""
    v = np.rint(np.clip(block, -1.0, 1.0) * 8388607.0).astype("<i4")
    return v.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()


class FileRecorder:
    """Records one input device to a WAV file at the device's native rate (mono)."""

    PREFERRED_RATE = 48000

    def __init__(self, device: str = "", path=None, on_level=None, sd=None):
        self.device = device
        self.path = path
        self.on_level = on_level
        self.processor_factory = None  # see Recorder: chain applied to the saved audio
        self.on_raw_level = None
        self.raw_path = None           # when set, the untouched audio is also kept here
        self._chain = None
        self._chain_failed = False
        self.samplerate = 0
        self.frames = 0
        self.running = False
        self.error = None
        self._sd = sd
        self._stream = None
        self._queue = None
        self._thread = None

    def _open_wav(self, path):
        import wave
        wav = wave.open(str(path), "wb")
        wav.setnchannels(1)
        wav.setsampwidth(3)  # 24-bit: lossless for a 24-bit sound card, no dither or rounding noise
        wav.setframerate(self.samplerate)
        return wav

    def _open_rate(self, sd) -> int:
        device = self.device or None
        check = getattr(sd, "check_input_settings", None)
        if check is None:
            return self.PREFERRED_RATE
        try:
            check(device=device, samplerate=self.PREFERRED_RATE, channels=1, dtype="float32")
            return self.PREFERRED_RATE
        except Exception:
            return int(sd.query_devices(device, "input")["default_samplerate"])

    def _callback(self, indata, frames, time_info, status):
        raw = indata[:, 0].copy()
        block = _through_chain(self, raw)
        self._queue.put((block, raw if self.raw_path is not None else None))
        if self.on_level is not None:
            try:
                self.on_level(*levels(block))
            except Exception:
                pass

    def _write(self, wav, raw_wav=None) -> None:
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    return
                block, raw = item
                wav.writeframes(_pcm24(block))
                if raw_wav is not None and raw is not None:
                    raw_wav.writeframes(_pcm24(raw))
                self.frames += len(block)
        except Exception as e:  # disk full, folder removed...
            self.error = e
            while self._queue.get() is not None:  # keep draining so the audio callback never blocks
                pass
        finally:
            wav.close()
            if raw_wav is not None:
                raw_wav.close()

    def start(self) -> None:
        import queue
        from pathlib import Path
        if self.running:
            return
        sd = _sd(self._sd)
        self.samplerate = self._open_rate(sd)
        self._chain = self.processor_factory(self.samplerate) if self.processor_factory else None
        self._chain_failed = False
        path = Path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        wav = self._open_wav(path)
        raw_wav = None
        if self.raw_path is not None:
            try:
                raw_wav = self._open_wav(Path(self.raw_path))
            except Exception:
                wav.close()
                path.unlink(missing_ok=True)
                raise
        self._queue = queue.Queue()
        self.frames, self.error = 0, None
        try:
            self._stream = sd.InputStream(
                samplerate=self.samplerate, channels=1, dtype="float32",
                device=self.device or None, callback=self._callback)
            self._stream.start()
        except BaseException:
            stream, self._stream = self._stream, None
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            wav.close()
            path.unlink(missing_ok=True)
            if raw_wav is not None:
                raw_wav.close()
                Path(self.raw_path).unlink(missing_ok=True)
            raise
        self._thread = threading.Thread(target=self._write, args=(wav, raw_wav), daemon=True,
                                        name="vtt-file-recorder")
        self._thread.start()
        self.running = True

    @property
    def seconds(self) -> float:
        return self.frames / self.samplerate if self.samplerate else 0.0

    def stop(self):
        """Finish the file. Returns (path, seconds); raises if writing failed."""
        stream, self._stream = self._stream, None
        self.running = False
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()
        if self._thread is not None:
            self._queue.put(None)
            self._thread.join()
            self._thread = None
        if self.error is not None:
            raise self.error
        return self.path, self.seconds
