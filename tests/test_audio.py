import sys
import threading
import unittest
from unittest import mock

import numpy as np

from vtt import audio, sounds


class FakeStream:
    start_exc = None

    def __init__(self, **kw):
        self.kw = kw
        self.started = False
        self.stopped = False
        self.closed = False

    def start(self):
        if self.start_exc is not None:
            raise self.start_exc
        self.started = True

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


class FakeSD:
    def __init__(self, devices=None, fail=False, native=None):
        self.streams = []
        self.devices = devices
        self.fail = fail
        self.played = []
        self.native = native  # e.g. 48000: the device only opens at its own rate (JACK, Pulse)

    def check_input_settings(self, device=None, samplerate=None, channels=None, dtype=None):
        if self.native is not None and samplerate != self.native:
            raise RuntimeError("Invalid sample rate [PaErrorCode -9997]")

    def query_devices(self, device=None, kind=None):
        if device is not None or kind is not None:
            return {"default_samplerate": float(self.native or 16000)}
        if self.fail:
            raise RuntimeError("no portaudio")
        return self.devices

    def InputStream(self, **kw):
        s = FakeStream(**kw)
        self.streams.append(s)
        return s

    def query_hostapis(self, i=None):
        apis = getattr(self, "apis", None)
        return {"name": apis[i] if apis else "ALSA"}

    def play(self, samples, samplerate=None):
        self.played.append((samples, samplerate))


class LevelsTest(unittest.TestCase):
    def test_silence(self):
        self.assertEqual(audio.levels(np.zeros(100, np.float32)), (-100.0, -100.0))

    def test_empty(self):
        self.assertEqual(audio.levels(np.zeros(0, np.float32)), (-100.0, -100.0))

    def test_square(self):
        r, p = audio.levels(np.array([1.0, -1.0] * 50, np.float32))
        self.assertAlmostEqual(r, 0.0, delta=0.01)
        self.assertAlmostEqual(p, 0.0, delta=0.01)

    def test_sine(self):
        t = np.arange(16000) / 16000
        x = (0.5 * np.sin(2 * np.pi * 100 * t)).astype(np.float32)
        r, p = audio.levels(x)
        self.assertAlmostEqual(p, -6.02, delta=0.05)
        self.assertAlmostEqual(r, -9.03, delta=0.05)


class PeakHoldTest(unittest.TestCase):
    def test_hold(self):
        h = audio.PeakHold()
        self.assertEqual(h.update(-10, 0), -10)
        self.assertEqual(h.update(-30, 1.0), -10)
        self.assertEqual(h.update(-30, 2.0), -30)


class QuietTest(unittest.TestCase):
    def test_quiet(self):
        q = audio.QuietDetector()
        r = False
        for i in range(26):
            r = q.update(-60, i * 0.1)
        self.assertTrue(r)

    def test_not_enough_observed(self):
        q = audio.QuietDetector()
        self.assertFalse(q.update(-60, 0.0))
        self.assertFalse(q.update(-60, 1.0))

    def test_loud_blip(self):
        q = audio.QuietDetector()
        r = True
        for i in range(26):
            r = q.update(-20 if i == 20 else -60, i * 0.1)
        self.assertFalse(r)

    def test_clip_const(self):
        self.assertEqual(audio.CLIP_DB, -1.0)


class ImportTest(unittest.TestCase):
    def test_import_without_sounddevice(self):
        with mock.patch.dict(sys.modules, {"sounddevice": None}):
            import importlib
            importlib.reload(audio)
            importlib.reload(sounds)


class InputDevicesTest(unittest.TestCase):
    def test_filter_sort_label(self):
        sd = FakeSD([
            {"name": "hw:0", "max_input_channels": 2, "hostapi": 0},
            {"name": "out", "max_input_channels": 0, "hostapi": 0},
            {"name": "pipewire", "max_input_channels": 2, "hostapi": 0},
        ])
        res = audio.input_devices(sd=sd)
        self.assertEqual(res[0], ("", "System default (PipeWire)"))
        # sounddevice matches "name, host API" exactly; a bare name can be ambiguous
        # (no PulseAudio view here, so every non-monitor input is kept)
        self.assertEqual(res[1], ("hw:0, ALSA", "hw:0"))
        self.assertEqual(res[2][0], "pipewire, ALSA")
        self.assertEqual(len(res), 3)

    def test_pipewire_list_is_short(self):
        sd = FakeSD([
            {"name": "default", "max_input_channels": 128, "hostapi": 0},
            {"name": "VMic (Clean)", "max_input_channels": 1, "hostapi": 1},
            {"name": "haruna", "max_input_channels": 2, "hostapi": 1},
            {"name": "Default Source", "max_input_channels": 32, "hostapi": 2},
            {"name": "vmic_clean", "max_input_channels": 1, "hostapi": 2},
            {"name": "alsa_input.pci-1.analog-stereo", "max_input_channels": 2, "hostapi": 2},
            {"name": "alsa_output.pci-1.analog-stereo.monitor", "max_input_channels": 2, "hostapi": 2},
            {"name": "bluez_input.AA:BB", "max_input_channels": 1, "hostapi": 2},
        ])
        sd.apis = ["ALSA", "JACK", "PulseAudio"]
        res = audio.input_devices(sd=sd)
        self.assertEqual([i for i, _ in res],
                         ["", "alsa_input.pci-1.analog-stereo, PulseAudio",
                          "bluez_input.AA:BB, PulseAudio"])
        self.assertEqual(res[2][1], "Bluetooth headset mic")

    def test_saved_missing_device_kept(self):
        sd = FakeSD([{"name": "vmic_clean", "max_input_channels": 1, "hostapi": 0}])
        sd.apis = ["PulseAudio"]
        res = audio.input_devices(sd=sd, saved="gone, PulseAudio")
        self.assertEqual(res[-1], ("gone, PulseAudio", "gone (not listed)"))

    def test_error(self):
        self.assertEqual(audio.input_devices(sd=FakeSD(fail=True)),
                         [("", "System default (PipeWire)")])


class RecorderTest(unittest.TestCase):
    def test_capture(self):
        sd = FakeSD()
        levels = []
        r = audio.Recorder(device="mic", on_level=lambda a, b: levels.append((a, b)), sd=sd)
        r.start()
        self.assertTrue(r.running)
        kw = sd.streams[0].kw
        self.assertEqual((kw["samplerate"], kw["channels"], kw["dtype"], kw["device"]),
                         (16000, 1, "float32", "mic"))
        blk = np.full((100, 1), 0.5, np.float32)
        kw["callback"](blk, 100, None, None)
        kw["callback"](blk, 100, None, None)
        out = r.stop()
        self.assertFalse(r.running)
        self.assertEqual(out.dtype, np.float32)
        self.assertEqual(out.shape, (200,))
        self.assertEqual(len(levels), 2)
        self.assertTrue(sd.streams[0].stopped and sd.streams[0].closed)

    def test_start_failure_closes_stream(self):
        sd = FakeSD()
        r = audio.Recorder(sd=sd)
        FakeStream.start_exc = OSError("device busy")
        try:
            with self.assertRaises(OSError):
                r.start()
        finally:
            FakeStream.start_exc = None
        self.assertTrue(sd.streams[0].closed)
        self.assertIsNone(r._stream)
        self.assertFalse(r.running)
        r.start()  # a later start opens a fresh stream
        self.assertTrue(r.running)
        self.assertEqual(len(sd.streams), 2)

    def test_default_device_none(self):
        sd = FakeSD()
        audio.Recorder(sd=sd).start()
        self.assertIsNone(sd.streams[0].kw["device"])

    def test_empty(self):
        r = audio.Recorder(sd=FakeSD())
        r.start()
        out = r.stop()
        self.assertEqual(out.shape, (0,))
        self.assertEqual(out.dtype, np.float32)

    def test_level_exception_swallowed(self):
        sd = FakeSD()
        def boom(a, b):
            raise ValueError
        r = audio.Recorder(on_level=boom, sd=sd)
        r.start()
        sd.streams[0].kw["callback"](np.ones((10, 1), np.float32), 10, None, None)
        self.assertEqual(r.stop().shape, (10,))

    def test_max_seconds(self):
        sd = FakeSD()
        r = audio.Recorder(sd=sd)
        r.max_seconds = 0.01  # 160 samples
        r.start()
        cb = sd.streams[0].kw["callback"]
        for _ in range(5):
            cb(np.ones((100, 1), np.float32), 100, None, None)
        self.assertLessEqual(r.stop().shape[0], 260)
        self.assertGreaterEqual(r.stop().shape[0], 0)

    def test_play(self):
        sd = FakeSD()
        audio.play(np.zeros(5, np.float32), sd=sd)
        self.assertEqual(sd.played[0][1], 16000)


class SoundsTest(unittest.TestCase):
    def test_beep(self):
        b = sounds.beep("start")
        self.assertEqual(len(b), 1280)
        self.assertLessEqual(float(np.abs(b).max()), 0.2 + 1e-6)
        self.assertEqual(b.dtype, np.float32)
        self.assertEqual(len(sounds.beep("stop")), 1280)

    def test_play_swallows(self):
        class Bad:
            def play(self, *a, **k):
                raise OSError("x")
        sounds.play("start", sd=Bad())
        sounds.play("start", sd=FakeSD())

    def test_play_no_portaudio(self):
        with mock.patch.dict(sys.modules, {"sounddevice": None}):
            sounds.play("stop")


if __name__ == "__main__":
    unittest.main()


def tone(freq, rate, seconds=1.0):
    t = np.arange(int(rate * seconds)) / rate
    return (0.5 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.square(x[200:-200]))) + 1e-12)


class ResampleTest(unittest.TestCase):
    def test_same_rate_is_unchanged(self):
        x = tone(440, 16000)
        self.assertIs(audio.resample(x, 16000, 16000), x)

    def test_48k_to_16k_keeps_speech_band(self):
        y = audio.resample(tone(1000, 48000), 48000, 16000)
        self.assertEqual(y.dtype, np.float32)
        self.assertEqual(len(y), 16000)
        self.assertAlmostEqual(rms_db(y), rms_db(tone(1000, 16000)), delta=0.5)

    def test_48k_to_16k_removes_content_above_8k(self):
        y = audio.resample(tone(12000, 48000), 48000, 16000)
        self.assertLess(rms_db(y), rms_db(tone(1000, 16000)) - 30)

    def test_44100_to_16k_length(self):
        self.assertEqual(len(audio.resample(tone(500, 44100), 44100, 16000)), 16000)

    def test_empty(self):
        self.assertEqual(len(audio.resample(np.zeros(0, np.float32), 48000, 16000)), 0)


class NativeRateTest(unittest.TestCase):
    def test_device_that_rejects_16k_opens_at_its_own_rate_and_returns_16k(self):
        sd = FakeSD(native=48000)
        r = audio.Recorder(device="VMic (Clean), JACK Audio Connection Kit", sd=sd)
        r.start()
        kw = sd.streams[0].kw
        self.assertEqual(kw["samplerate"], 48000)
        blk = tone(1000, 48000, 0.5).reshape(-1, 1)
        kw["callback"](blk, len(blk), None, None)
        kw["callback"](blk, len(blk), None, None)
        out = r.stop()
        self.assertEqual(out.dtype, np.float32)
        self.assertEqual(len(out), 16000)  # 1 s at 16 kHz, as the engine expects

    def test_max_seconds_counts_device_rate(self):
        sd = FakeSD(native=48000)
        r = audio.Recorder(sd=sd)
        r.max_seconds = 1
        r.start()
        blk = np.zeros((48000, 1), np.float32)
        cb = sd.streams[0].kw["callback"]
        cb(blk, 48000, None, None)
        cb(blk, 48000, None, None)  # beyond the cap: dropped
        self.assertEqual(len(r.stop()), 16000)

    def test_device_that_accepts_16k_opens_at_16k(self):
        sd = FakeSD()
        r = audio.Recorder(sd=sd)
        r.start()
        self.assertEqual(sd.streams[0].kw["samplerate"], 16000)


class FileRecorderTest(unittest.TestCase):
    def run_take(self, sd, blocks):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "t.wav"
            levels_seen = []
            rec = audio.FileRecorder(path=path, on_level=lambda r, p: levels_seen.append(p), sd=sd)
            rec.start()
            cb = sd.streams[0].kw["callback"]
            for b in blocks:
                cb(b.reshape(-1, 1), len(b), None, None)
            out, secs = rec.stop()
            data, rate = audio.read_wav(path)
            return rec, out, secs, data, rate, levels_seen, sd.streams[0]

    def test_writes_native_rate_wav(self):
        sd = FakeSD(native=44100)
        blocks = [np.full(4410, 0.5, np.float32), np.full(4410, -0.25, np.float32)]
        rec, out, secs, data, rate, lv, stream = self.run_take(sd, blocks)
        self.assertEqual(rate, 44100)
        self.assertEqual(stream.kw["samplerate"], 44100)
        self.assertAlmostEqual(secs, 0.2, places=3)
        self.assertEqual(len(data), 8820)
        self.assertAlmostEqual(float(data[0]), 0.5, places=3)
        self.assertAlmostEqual(float(data[-1]), -0.25, places=3)
        self.assertTrue(stream.stopped and stream.closed)
        self.assertEqual(len(lv), 2)

    def test_prefers_48k(self):
        sd = FakeSD()
        sd.check_input_settings = lambda **kw: None
        rec, *_ = self.run_take(sd, [np.zeros(480, np.float32)])
        self.assertEqual(rec.samplerate, 48000)

    def test_failed_start_removes_file(self):
        import tempfile
        from pathlib import Path
        sd = FakeSD()
        FakeStream.start_exc = RuntimeError("busy")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "t.wav"
                with self.assertRaises(RuntimeError):
                    audio.FileRecorder(path=path, sd=sd).start()
                self.assertFalse(path.exists())
                self.assertTrue(sd.streams[0].closed)
        finally:
            FakeStream.start_exc = None

    def test_new_recording_path_never_overwrites(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            a = audio.new_recording_path(tmp)
            a.touch()
            b = audio.new_recording_path(tmp)
            self.assertNotEqual(a, b)
            self.assertTrue(a.name.startswith("voice-") and a.suffix == ".wav")


class HalveChain:
    def process(self, block):
        return block * 0.5


class VoiceChainHookTest(unittest.TestCase):
    def test_recorder_runs_chain_at_48k_and_reports_both_levels(self):
        sd = FakeSD(native=48000)
        rates, raw, proc = [], [], []
        r = audio.Recorder(on_level=lambda a, b: proc.append(b), sd=sd)
        r.processor_factory = lambda rate: (rates.append(rate), HalveChain())[1]
        r.on_raw_level = lambda a, b: raw.append(b)
        r.start()
        self.assertEqual(rates, [48000])
        self.assertEqual(sd.streams[0].kw["samplerate"], 48000)
        sd.streams[0].kw["callback"](np.full((4800, 1), 0.5, np.float32), 4800, None, None)
        out = r.stop()
        self.assertEqual(len(out), 1600)  # 48 kHz resampled to the usual 16 kHz
        self.assertAlmostEqual(float(np.median(out)), 0.25, places=2)
        self.assertGreater(raw[0], proc[0] + 5)

    def test_recorder_without_chain_still_opens_at_16k(self):
        sd = FakeSD()
        r = audio.Recorder(sd=sd)
        r.start()
        self.assertEqual(sd.streams[0].kw["samplerate"], 16000)

    def test_broken_chain_falls_back_to_the_original_sound(self):
        class Boom:
            def process(self, block):
                raise RuntimeError("x")
        sd = FakeSD(native=48000)
        r = audio.Recorder(sd=sd)
        r.processor_factory = lambda rate: Boom()
        r.start()
        cb = sd.streams[0].kw["callback"]
        cb(np.full((480, 1), 0.5, np.float32), 480, None, None)
        cb(np.full((480, 1), 0.5, np.float32), 480, None, None)
        out = r.stop()
        self.assertAlmostEqual(float(np.median(out)), 0.5, places=2)

    def test_file_recorder_saves_processed_and_original(self):
        import tempfile
        from pathlib import Path
        sd = FakeSD(native=48000)
        with tempfile.TemporaryDirectory() as tmp:
            path, raw = Path(tmp) / "a.wav", Path(tmp) / "a-original.wav"
            rec = audio.FileRecorder(path=path, sd=sd)
            rec.raw_path = raw
            rec.processor_factory = lambda rate: HalveChain()
            rec.start()
            sd.streams[0].kw["callback"](np.full((480, 1), 0.5, np.float32), 480, None, None)
            rec.stop()
            clean, _ = audio.read_wav(path)
            orig, _ = audio.read_wav(raw)
        self.assertAlmostEqual(float(clean[0]), 0.25, places=3)
        self.assertAlmostEqual(float(orig[0]), 0.5, places=3)


class Wav24Test(unittest.TestCase):
    def test_24_bit_round_trip_is_exact_to_24_bits(self):
        import tempfile
        x = np.array([0.0, 0.5, -0.5, 0.999, -1.0, 1e-6], np.float32)
        with tempfile.TemporaryDirectory() as d:
            p = audio.write_wav(d + "/a.wav", x, 48000)
            y, rate = audio.read_wav(p)
            import wave
            with wave.open(str(p)) as w:
                self.assertEqual(w.getsampwidth(), 3)
        self.assertEqual(rate, 48000)
        self.assertLess(float(np.max(np.abs(y - x))), 2e-7 + 1e-7)
