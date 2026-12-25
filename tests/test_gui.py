import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from vtt import audio
from vtt.engine import Result

APP = QApplication.instance() or QApplication([])

from vtt.controller import Controller  # noqa: E402
from vtt.gui.accuracy_tab import transcript_html  # noqa: E402
from vtt.gui.main_window import MainWindow  # noqa: E402
from tests.test_controller import (DeferredWorker, FakeEngine, FakeOutput,  # noqa: E402
                                   FakeRecorder, Runner, Sounds, SyncWorker)


class FakeListener:
    def __init__(self):
        self.captures = []

    def capture_next(self, cb):
        self.captures.append(cb)

    def set_key(self, name):
        pass


class MainWindowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.recorders = []
        self.output = FakeOutput()
        self.worker = DeferredWorker()
        self.c = Controller(
            root / "config.toml", root / "state", FakeEngine(), self.worker,
            self.new_recorder, self.output, Sounds(), runner=Runner(),
            autostart_exec="/x/bin/vtt", autostart_dir=root / "autostart",
            is_downloaded=lambda n: n == "tiny", downloader=lambda n, p: None,
            device_lister=lambda: [audio.DEFAULT_DEVICE], output_worker=SyncWorker(),
            spawn=lambda fn: fn(), portaudio_check=lambda: None)
        self.w = MainWindow(self.c)

    def new_recorder(self, device, on_level):
        r = FakeRecorder()
        self.recorders.append(r)
        return r

    def live(self):
        return [r for r in self.recorders if r.started > r.stopped]

    def tearDown(self):
        self.w.shutdown()
        self.w.close()
        self.tmp.cleanup()

    def test_tabs_switch(self):
        names = [self.w.tabs.tabText(i) for i in range(self.w.tabs.count())]
        self.assertEqual(names, ["Mic", "Record", "Routing", "Accuracy", "Settings"])
        for i in range(self.w.tabs.count()):
            self.w.tabs.setCurrentIndex(i)
            APP.processEvents()
            self.assertIs(self.w.tabs.currentIndex(), i)

    def test_record_tab_saves_wav_and_plays_back(self):
        d = Path(self.tmp.name) / "recs"
        self.c.recordings_dir = d

        class FileRec:
            samplerate = 48000

            def __init__(self, device, path, on_level):
                self.path = path

            def start(self):
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)

            def stop(self):
                import wave
                with wave.open(str(self.path), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(48000)
                    w.writeframes(b"\x00\x10" * 4800)
                return self.path, 0.1

        self.c.file_recorder_factory = FileRec
        t = self.w.record
        t.toggle.click()
        self.assertTrue(t.recording)
        self.assertEqual(t.toggle.text(), "Stop recording")
        t.toggle.click()
        self.assertFalse(t.recording)
        self.assertTrue(t.last_path.exists() and t.last_path.parent == d)
        self.assertTrue(t.play.isEnabled())

    def test_record_tab_reports_unavailable_mic(self):
        def boom(device, path, on_level):
            raise RuntimeError("no mic")
        self.c.file_recorder_factory = boom
        self.w.record.toggle.click()
        self.assertFalse(self.w.record.recording)
        self.assertIn("no mic", self.w.record.info.text())

    def test_close_hides(self):
        self.w.show()
        self.w.close()
        self.assertFalse(self.w.isVisible())

    def test_accuracy_record_button_adds_row_not_output(self):
        tab = self.w.accuracy
        tab.toggle_record()
        self.assertEqual(self.c.state, "recording")
        self.assertEqual(tab.record_btn.text(), "STOP")
        tab.toggle_record()
        self.assertIsNone(self.c.accuracy_sink)  # cleared at STOP, before the result
        self.worker.run_all()
        self.assertEqual(tab.table.rowCount(), 1)
        self.assertEqual(self.output.calls, [])
        self.assertIsNone(self.c.accuracy_sink)
        self.assertIn("runs", tab.averages.text())

    def test_routing_shows_delivery(self):
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.worker.run_all()
        self.assertIn("typed", self.w.routing.result.text())

    def test_settings_save_applies(self):
        s = self.w.settings
        s.model.setCurrentIndex(s.model.findData("tiny"))
        s.max_seconds.setValue(60)
        s.save()
        self.assertEqual(self.c.cfg.model, "tiny")
        self.assertEqual(self.c.cfg.max_seconds, 60)
        self.assertFalse(s.download_btn.isEnabled())  # tiny is downloaded

    def test_transcript_html_marks_differences(self):
        h = transcript_html("the red car", "the blue car")
        self.assertIn('color:#d93025">blue', h)
        self.assertTrue(h.startswith("the "))

    def test_later_ptt_after_accuracy_record_is_typed(self):
        tab = self.w.accuracy
        tab.toggle_record()
        tab.toggle_record()
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
        self.worker.run_all()
        self.assertEqual(tab.table.rowCount(), 1)
        self.assertEqual(self.output.calls, [("hello", "auto-type")])

    def test_record_button_waits_for_ptt_recording(self):
        tab = self.w.accuracy
        self.c.on_ptt("start")
        self.assertFalse(tab.record_btn.isEnabled())
        tab.toggle_record()  # ignored
        self.assertIsNone(self.c.accuracy_sink)
        self.c.on_ptt("stop")
        self.assertTrue(tab.record_btn.isEnabled())

    def test_compare_button_disabled_until_compare_done(self):
        tab = self.w.accuracy
        tab.toggle_record()
        tab.toggle_record()
        self.worker.run_all()
        self.assertTrue(tab.compare_btn.isEnabled())
        tab.compare()
        self.assertFalse(tab.compare_btn.isEnabled())
        fn, done = self.worker.jobs.pop(0)  # first model row arrives
        done(fn())
        self.assertFalse(tab.compare_btn.isEnabled())
        self.worker.run_all()
        self.assertTrue(tab.compare_btn.isEnabled())

    def test_pause_cancels_accuracy_recording(self):
        tab = self.w.accuracy
        tab.toggle_record()
        self.c.set_paused(True)
        self.assertEqual(tab.record_btn.text(), "RECORD")
        self.assertIsNone(self.c.accuracy_sink)

    def test_mic_monitor_follows_visibility_and_dictation(self):
        self.w.tabs.setCurrentWidget(self.w.mic)
        self.w.show()
        APP.processEvents()
        self.assertEqual(len(self.live()), 1)
        self.assertEqual(self.live()[0].max_seconds, 0)
        self.w.tabs.setCurrentWidget(self.w.routing)
        APP.processEvents()
        self.assertEqual(self.live(), [])
        self.w.tabs.setCurrentWidget(self.w.mic)
        APP.processEvents()
        self.assertEqual(len(self.live()), 1)
        monitor = self.live()[0]
        self.c.on_ptt("start")  # dictation closes the monitor first
        self.assertEqual(monitor.stopped, 1)
        self.assertEqual(len(self.live()), 1)
        self.c.on_ptt("stop")
        self.assertEqual(len(self.live()), 1)  # monitor back
        self.assertIsNot(self.live()[0], monitor)
        self.w.hide()
        APP.processEvents()
        self.assertEqual(self.live(), [])

    def test_mic_record_test_pauses_monitor(self):
        self.w.tabs.setCurrentWidget(self.w.mic)
        self.w.show()
        APP.processEvents()
        mic = self.w.mic
        mic.start_test()
        self.assertEqual(len(self.live()), 1)
        self.assertIsNotNone(mic._rec)
        mic.stop_test()
        self.assertTrue(mic.play.isEnabled())
        self.assertEqual(len(self.live()), 1)  # monitor restarted
        self.assertIsNone(mic._rec)

    def test_key_capture_escape_and_timeout(self):
        lst = FakeListener()
        self.c.attach_hotkey(lst)
        kc = self.w.settings.key
        import vtt.gui.keycapture as kcmod
        orig = kcmod.hotkey.permission_problem
        kcmod.hotkey.permission_problem = lambda: None
        try:
            kc.start_capture()
            self.c.key_captured.emit("KEY_ESC")
            self.assertEqual(kc.key, "KEY_RIGHTCTRL")
            self.assertEqual(lst.captures[-1], None)
            kc.start_capture()
            kc.timeout.timeout.emit()
            self.assertIn("timed out", kc.note.text())
            self.assertEqual(lst.captures[-1], None)
            kc.start_capture()
            self.c.key_captured.emit("KEY_F9")
            self.assertEqual(kc.key, "KEY_F9")
        finally:
            kcmod.hotkey.permission_problem = orig


if __name__ == "__main__":
    unittest.main()
