import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

from vtt import config
from vtt.engine import Result
from vtt.models import ModelMissing

APP = QApplication.instance() or QApplication([])

from vtt.controller import Controller  # noqa: E402


class SyncWorker:
    def submit(self, fn, done):
        try:
            r = fn()
        except Exception as e:
            r = e
        done(r)


class FakeEngine:
    def __init__(self, text="hello", raise_exc=None):
        self.text = text
        self.raise_exc = raise_exc
        self.calls = []
        self.loaded = []
        self.language = None

    def set_language(self, lang):
        self.language = lang

    def load(self, name):
        self.loaded.append(name)

    def transcribe(self, audio, model=None):
        self.calls.append((len(audio), model))
        if self.raise_exc is not None:
            raise self.raise_exc
        return Result(self.text, 0.5, model or "tiny")


class FakeRecorder:
    def __init__(self):
        self.started = 0
        self.stopped = 0
        self.max_seconds = None

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1
        return np.zeros(16000, np.float32)


class FakeOutput:
    def __init__(self):
        self.calls = []
        self.last_error = None

    def deliver(self, text, mode):
        self.calls.append((text, mode))
        return "typed"


class Sounds:
    def __init__(self):
        self.played = []

    def __call__(self, kind):
        self.played.append(kind)


class Runner:
    def __init__(self):
        self.cmds = []

    def __call__(self, cmd, **kw):
        self.cmds.append(cmd)


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg_path = self.root / "config" / "config.toml"
        self.make()

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, engine=None, recorder_factory=None):
        self.engine = engine or FakeEngine()
        self.recorder = FakeRecorder()
        self.output = FakeOutput()
        self.sounds = Sounds()
        self.runner = Runner()
        self.c = Controller(
            self.cfg_path, self.root / "state", self.engine, SyncWorker(),
            recorder_factory or (lambda device, on_level: self.recorder),
            self.output, self.sounds, runner=self.runner,
            autostart_exec="/x/bin/vtt", autostart_dir=self.root / "autostart")
        self.states = []
        self.messages = []
        self.c.state_changed.connect(self.states.append)
        self.c.message.connect(self.messages.append)

    def test_start_stop_delivers_text(self):
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.assertEqual(self.output.calls, [("hello", "auto-type")])
        self.assertEqual(self.states, ["recording", "transcribing", "idle"])
        self.assertEqual(self.sounds.played, ["start", "stop"])
        self.assertEqual(self.recorder.max_seconds, 300)
        self.assertEqual(self.engine.calls, [(16000, "large-v3-turbo")])

    def test_cancel_never_calls_engine(self):
        self.c.on_ptt("start")
        self.c.on_ptt("cancel")
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.output.calls, [])
        self.assertEqual(self.recorder.stopped, 1)
        self.assertEqual(self.states[-1], "idle")

    def test_model_missing_is_error_with_notification(self):
        self.make(engine=FakeEngine(raise_exc=ModelMissing("large-v3-turbo")))
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.assertEqual(self.states[-1], "error")
        self.assertTrue(any("not downloaded" in m for m in self.messages))
        self.assertTrue(any(cmd[0] == "notify-send" for cmd in self.runner.cmds))
        self.assertEqual(self.output.calls, [])
        # the next successful START clears the error
        self.c.on_ptt("start")
        self.assertEqual(self.states[-1], "recording")

    def test_accuracy_sink_gets_text_instead_of_output(self):
        got = []
        self.c.accuracy_sink = lambda result, audio: got.append(result.text)
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.assertEqual(got, ["hello"])
        self.assertEqual(self.output.calls, [])

    def test_paused_ignores_start(self):
        self.c.set_paused(True)
        self.c.on_ptt("start")
        self.assertEqual(self.recorder.started, 0)
        self.assertNotIn("recording", self.states)
        self.assertTrue(config.load(self.cfg_path).paused)

    def test_microphone_failure_is_error(self):
        def broken(device, on_level):
            raise OSError("PortAudio library not found")
        self.make(recorder_factory=broken)
        self.c.on_ptt("start")
        self.assertEqual(self.states, ["error"])
        self.assertTrue(any(m.startswith("Microphone unavailable: ") for m in self.messages))
        self.c.on_ptt("stop")  # no recorder: ignored, no crash
        self.assertEqual(self.engine.calls, [])

    def test_sounds_off_plays_nothing(self):
        cfg = config.Config(sounds=False, autostart=False)
        self.c.apply_config(cfg)
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.assertEqual(self.sounds.played, [])

    def test_apply_config_saves_reloads_and_autostart(self):
        cfg = config.Config(model="tiny", language="de", autostart=True, max_seconds=60)
        self.c.apply_config(cfg)
        self.assertEqual(config.load(self.cfg_path).model, "tiny")
        self.assertEqual(self.engine.loaded, ["tiny"])
        self.assertEqual(self.engine.language, "de")
        self.assertEqual(self.c.ptt.max_seconds, 60)
        self.assertTrue((self.root / "autostart" / "vtt.desktop").is_file())
        self.c.apply_config(config.Config(model="tiny", autostart=False))
        self.assertEqual(self.engine.loaded, ["tiny"])  # unchanged model: no reload
        self.assertFalse((self.root / "autostart" / "vtt.desktop").exists())

    def test_compare_runs_each_model_then_restores(self):
        rows, done = [], []
        audio = np.zeros(16000, np.float32)
        self.c.compare(audio, ["tiny", "small"], rows.append, lambda: done.append(1))
        self.assertEqual([m for _, m in self.engine.calls], ["tiny", "small"])
        self.assertEqual([r.model for r in rows], ["tiny", "small"])
        self.assertEqual(self.engine.loaded, ["large-v3-turbo"])
        self.assertEqual(done, [1])
        self.assertEqual(self.states[-1], "idle")

    def test_record_accuracy_appends_history(self):
        w = self.c.record_accuracy("hello world", Result("hello word", 1.0, "tiny"))
        self.assertAlmostEqual(w, 0.5)
        avg = self.c.accuracy_averages()
        self.assertEqual(avg["tiny"]["runs"], 1)


if __name__ == "__main__":
    unittest.main()
