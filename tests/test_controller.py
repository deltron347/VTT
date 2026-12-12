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


class DeferredWorker:
    def __init__(self):
        self.jobs = []

    def submit(self, fn, done):
        self.jobs.append((fn, done))

    def run_all(self):
        while self.jobs:
            fn, done = self.jobs.pop(0)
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
    def __init__(self, log=None):
        self.log = log if log is not None else []
        self.started = 0
        self.stopped = 0
        self.max_seconds = None

    def start(self):
        self.started += 1
        self.log.append("rec.start")

    def stop(self):
        self.stopped += 1
        return np.zeros(16000, np.float32)


class FakeOutput:
    def __init__(self):
        self.calls = []
        self.last_error = None
        self.interrupts = 0

    def interrupt(self):
        self.interrupts += 1
        return True

    def deliver(self, text, mode):
        self.calls.append((text, mode))
        return "typed"


class Sounds:
    def __init__(self, log=None):
        self.log = log if log is not None else []
        self.played = []

    def __call__(self, kind):
        self.played.append(kind)
        self.log.append("beep." + kind)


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

    def make(self, engine=None, recorder_factory=None, worker=None, output_worker=None,
             downloader=None):
        self.log = []
        self.engine = engine or FakeEngine()
        self.recorder = FakeRecorder(self.log)
        self.output = FakeOutput()
        self.sounds = Sounds(self.log)
        self.runner = Runner()
        self.c = Controller(
            self.cfg_path, self.root / "state", self.engine, worker or SyncWorker(),
            recorder_factory or (lambda device, on_level: self.recorder),
            self.output, self.sounds, runner=self.runner,
            autostart_exec="/x/bin/vtt", autostart_dir=self.root / "autostart",
            output_worker=output_worker or SyncWorker(),
            downloader=downloader or (lambda name, progress: None),
            spawn=lambda fn: fn())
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

    def test_result_held_until_next_stop(self):
        w = DeferredWorker()
        self.make(worker=w)
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.c.on_ptt("start")  # key down again before the first result arrives
        w.run_all()
        self.assertEqual(self.output.calls, [])  # never type while the PTT key is held
        self.c.on_ptt("stop")
        self.assertEqual(self.output.calls, [("hello", "auto-type")])
        w.run_all()
        self.assertEqual(len(self.output.calls), 2)
        self.assertEqual(self.states[-1], "idle")

    def test_result_held_until_cancel(self):
        w = DeferredWorker()
        self.make(worker=w)
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.c.on_ptt("start")
        w.run_all()
        self.assertEqual(self.output.calls, [])
        self.c.on_ptt("cancel")
        self.assertEqual(self.output.calls, [("hello", "auto-type")])
        self.assertEqual(self.states[-1], "idle")

    def test_capped_stop_holds_result_until_release(self):
        w = DeferredWorker()
        self.make(worker=w)
        self.c.ptt.max_seconds = 1.0
        self.assertEqual(self.c.ptt.press(0.0), "start")
        self.c.on_ptt("start")
        self.assertEqual(self.c.ptt.tick(1.0), "stop")
        self.c.on_ptt("stop")  # the length cap: the key is still held
        w.run_all()
        self.assertEqual(self.output.calls, [])  # typing now would become Ctrl+letter
        self.assertEqual(self.states[-1], "idle")
        self.assertEqual(self.c.ptt.release(2.0), "release")
        self.c.on_ptt("release")
        self.assertEqual(self.output.calls, [("hello", "auto-type")])

    def test_capped_stop_keeps_earlier_held_result(self):
        w = DeferredWorker()
        self.make(worker=w)
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.c.ptt.max_seconds = 1.0
        self.c.ptt.press(0.0)
        self.c.on_ptt("start")
        w.run_all()  # first result arrives while recording: held
        self.c.ptt.tick(1.0)
        self.c.on_ptt("stop")
        self.assertEqual(self.output.calls, [])
        w.run_all()
        self.assertEqual(self.output.calls, [])
        self.c.ptt.release(2.0)
        self.c.on_ptt("release")
        self.assertEqual(len(self.output.calls), 2)

    def test_release_without_held_results_is_harmless(self):
        self.c.on_ptt("release")
        self.assertEqual(self.output.calls, [])
        self.assertEqual(self.states, [])

    def test_start_while_delivering_interrupts_typing(self):
        ow = DeferredWorker()
        self.make(output_worker=ow)
        self.c.on_ptt("start")
        self.c.on_ptt("stop")  # delivery submitted, not finished
        self.c.on_ptt("start")
        self.assertEqual(self.output.interrupts, 1)

    def test_start_without_delivery_does_not_interrupt(self):
        self.c.on_ptt("start")
        self.c.on_ptt("stop")  # delivered synchronously
        self.c.on_ptt("start")
        self.assertEqual(self.output.interrupts, 0)

    def test_queued_delivery_waits_while_key_is_down(self):
        ow = DeferredWorker()
        self.make(output_worker=ow)
        outcomes = []
        self.c.delivered.connect(outcomes.append)
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.c.on_ptt("start")  # key down before the queued delivery runs
        ow.run_all()
        self.assertEqual(self.output.calls, [])
        self.assertEqual(outcomes, [])
        self.c.on_ptt("cancel")
        ow.run_all()
        self.assertEqual(self.output.calls, [("hello", "auto-type")])
        self.assertEqual(outcomes, ["typed"])
        self.c.on_ptt("start")
        self.assertEqual(self.output.interrupts, 1)  # nothing in flight any more

    def test_accuracy_record_does_not_set_key_down_or_interrupt(self):
        ow = DeferredWorker()
        self.make(output_worker=ow)
        self.c.on_ptt("start")
        self.c.on_ptt("stop")  # delivery in flight
        self.c.record_start()  # the Accuracy RECORD button: no key is held
        self.assertEqual(self.output.interrupts, 0)
        self.assertFalse(self.c._key_down.is_set())
        self.assertEqual(self.states[-1], "recording")
        ow.run_all()
        self.assertEqual(self.output.calls, [("hello", "auto-type")])  # typed, not deferred
        self.c.record_stop()
        self.assertFalse(self.c._key_down.is_set())

    def test_key_down_cleared_when_start_is_paused(self):
        self.c.set_paused(True)
        self.c.on_ptt("start")
        self.assertFalse(self.c._key_down.is_set())

    def test_key_down_held_after_microphone_fails_until_release(self):
        def broken(device, on_level):
            raise OSError("no mic")
        self.make(recorder_factory=broken)
        self.c.on_ptt("start")
        self.assertEqual(self.states, ["error"])
        self.assertTrue(self.c._key_down.is_set())  # the key is still physically held
        self.c.on_ptt("stop")  # the release
        self.assertFalse(self.c._key_down.is_set())

    def test_deferred_texts_go_before_later_held_texts(self):
        ow = DeferredWorker()
        self.make(output_worker=ow)
        self.engine.text = "a"
        self.c.on_ptt("start")
        self.c.on_ptt("stop")  # "a" queued for delivery
        self.engine.text = "b"
        self.c.on_ptt("start")
        self.c.on_ptt("stop")  # "b" queued for delivery
        self.c.ptt.max_seconds = 1.0
        self.c.ptt.press(0.0)
        self.c.on_ptt("start")  # key down: queued deliveries will defer
        self.c.ptt.tick(1.0)
        self.engine.text = "c"
        self.c.on_ptt("stop")  # length cap: "c" held while the key is down
        ow.run_all()  # "a" and "b" come back deferred
        self.assertEqual(self.output.calls, [])
        self.c.ptt.release(2.0)
        self.c.on_ptt("release")
        ow.run_all()
        self.assertEqual([t for t, _ in self.output.calls], ["a", "b", "c"])

    def test_delivery_and_notify_run_on_output_worker(self):
        ow = DeferredWorker()
        self.make(output_worker=ow)
        outcomes = []
        self.c.delivered.connect(outcomes.append)
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.assertEqual(self.output.calls, [])
        ow.run_all()
        self.assertEqual(self.output.calls, [("hello", "auto-type")])
        self.assertEqual(outcomes, ["typed"])
        self.c.notify("x")
        self.assertEqual(self.runner.cmds, [])
        ow.run_all()
        self.assertEqual(self.runner.cmds[0][0], "notify-send")

    def test_pause_while_recording_cancels_take(self):
        self.c.on_ptt("start")
        self.c.set_paused(True)
        self.assertEqual(self.recorder.stopped, 1)
        self.c.on_ptt("stop")
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.states[-1], "idle")

    def test_start_beep_before_recording_starts(self):
        about = []
        self.c.about_to_record.connect(lambda: about.append(list(self.log)))
        self.c.on_ptt("start")
        self.assertEqual(self.log, ["beep.start", "rec.start"])
        self.assertEqual(about, [[]])

    def test_download_of_configured_model_warm_loads(self):
        self.c.download("small")
        self.assertEqual(self.engine.loaded, [])
        self.c.download("large-v3-turbo")
        self.assertEqual(self.engine.loaded, ["large-v3-turbo"])

    def test_shutdown_joins_hotkey(self):
        class Listener:
            stopped = joined = False

            def stop(self):
                self.stopped = True

            def is_alive(self):
                return True

            def join(self, timeout=None):
                self.joined = timeout
        lst = Listener()
        self.c.attach_hotkey(lst)
        self.c.shutdown()
        self.assertTrue(lst.stopped)
        self.assertEqual(lst.joined, 1.0)


if __name__ == "__main__":
    unittest.main()
