import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import numpy as np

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
        self.assertEqual(names, ["Mic", "Voice", "Record", "Routing", "Accuracy", "Settings"])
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
        self.assertEqual(t.list.count(), 1)
        t.list.setCurrentRow(0)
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


class VoiceTabTest(MainWindowTest):
    def test_slider_saves_and_marks_custom(self):
        t = self.w.voice
        t.gain.slider.setValue(7)
        self.assertEqual(self.c.cfg.voice_gain_db, 7)
        self.assertEqual(self.c.cfg.voice_preset, "custom")
        self.assertEqual(t.preset.currentData(), "custom")

    def test_preset_sets_sliders_and_off_disables(self):
        t = self.w.voice
        t.preset.setCurrentIndex(t.preset.findData("noisy"))
        t._preset_chosen(0)
        self.assertEqual((self.c.cfg.voice_noise, self.c.cfg.voice_preset), (100, "noisy"))
        self.assertEqual(t.noise.slider.value(), 100)
        t.preset.setCurrentIndex(t.preset.findData("off"))
        t._preset_chosen(0)
        self.assertEqual(self.c.cfg.voice_preset, "off")
        self.assertFalse(t.gain.slider.isEnabled())

    def test_test_take_compare_and_auto_level(self):
        import numpy as np
        from tests.test_voice import speechlike
        x = speechlike(5.0) * 0.1

        class Rec:
            max_seconds = None
            def start(self): pass
            def stop(self): return x
        self.c.voice_test_recorder_factory = lambda d, cb: Rec()
        t = self.w.voice
        t.start_test()
        t.stop_test()
        self.assertTrue(t.play_processed.isEnabled())
        self.assertIn("Original", t.stats.text())
        t.auto_level()
        self.assertGreater(self.c.cfg.voice_gain_db, 0)
        played = []
        audio.play = lambda s, r: played.append((len(s), r))
        t._play(False)
        t._play(True)
        self.assertEqual(played, [(len(x), 48000)] * 2)

    def test_save_both_wavs(self):
        from tests.test_voice import speechlike
        self.c.recordings_dir = Path(self.tmp.name) / "rec"
        self.w.voice.raw = speechlike(1.0)
        self.w.voice.save_clip()
        names = sorted(p.name for p in self.c.recordings_dir.iterdir())
        self.assertEqual(len(names), 2)
        self.assertTrue(names[0].endswith("-original.wav") and names[1].endswith("-processed.wav"))

    def test_share_toggle_starts_and_stops_shared_mic(self):
        events = []

        class Mic:
            running = True
            def __init__(self, device, factory): self.factory = factory
            def start(self): events.append("start")
            def stop(self): events.append("stop")
        self.c.shared_mic_factory = Mic
        self.w.voice.share.setChecked(True)
        self.assertEqual(events, ["start"])
        self.assertIn("VTT Microphone", self.c.share_status())
        self.w.voice.share.setChecked(False)
        self.assertEqual(events, ["start", "stop"])

    def test_dictation_recorder_gets_chain_without_cleanup(self):
        self.c._start()
        rec = self.recorders[-1]
        chain = rec.processor_factory(48000)
        self.assertFalse(chain.noise_cleanup_active)
        self.c._stop()


class RecordingListTest(MainWindowTest):
    def make_take(self, name, with_original=True):
        d = Path(self.tmp.name) / "rec"
        d.mkdir(exist_ok=True)
        x = np.zeros(4800, np.float32)
        audio.write_wav(d / name, x, 48000)
        if with_original:
            audio.write_wav(audio.original_path(d / name), x, 48000)
        self.c.recordings_dir = d
        return d / name

    def test_list_shows_takes_not_originals_and_selecting_enables_buttons(self):
        self.make_take("voice-a.wav")
        t = self.w.record
        t.reload_list()
        self.assertEqual(t.list.count(), 1)
        self.assertIn("24-bit 48 kHz", t.list.item(0).text())
        self.assertFalse(t.delete.isEnabled())
        t.list.setCurrentRow(0)
        self.assertTrue(t.delete.isEnabled() and t.play_original.isEnabled())

    def test_delete_goes_to_trash_with_its_original(self):
        p = self.make_take("voice-a.wav")
        t = self.w.record
        trashed = []
        t.trasher = lambda f: trashed.append(f.name) or True
        t.reload_list()
        t.list.setCurrentRow(0)
        t.delete_selected()
        self.assertEqual(trashed, ["voice-a.wav", "voice-a-original.wav"])

    def test_play_reads_the_file(self):
        self.make_take("voice-a.wav")
        played = []
        audio.play = lambda s, r: played.append((len(s), r))
        t = self.w.record
        t.reload_list()
        t.list.setCurrentRow(0)
        t.play_selected()
        self.assertEqual(played, [(4800, 48000)])
        t._playback_done()

    def test_unwritable_folder_falls_back_and_says_so(self):
        import vtt.paths as paths
        self.c._recordings_dir_override = None
        self.c.cfg = __import__("dataclasses").replace(self.c.cfg, recordings_dir="/proc/nope/narration")
        fb = Path(self.tmp.name) / "fallback"
        orig = paths.fallback_recordings_dir
        paths.fallback_recordings_dir = lambda env=None: fb
        try:
            folder, note = self.c.usable_recordings_dir()
        finally:
            paths.fallback_recordings_dir = orig
        self.assertEqual(folder, fb)
        self.assertIn("not available", note)


class MonitorTest(MainWindowTest):
    def test_monitor_button_is_off_at_start_and_never_saved(self):
        events = []

        class Mon:
            def __init__(self, device, factory): events.append(("make", factory is not None))
            def start(self): events.append("start")
            def stop(self): events.append("stop")
        self.c.monitor_factory = Mon
        t = self.w.record
        self.assertFalse(t.monitor.isChecked())
        t.monitor.click()
        self.assertTrue(self.c.monitoring)
        self.assertEqual(t.monitor.text(), "Monitor: ON")
        self.assertEqual(self.w.voice.monitor.text(), "Monitor: ON")
        self.assertFalse(hasattr(self.c.cfg, "monitor"))
        t.monitor.click()
        self.assertEqual(events, [("make", True), "start", "stop"])

    def test_failed_monitor_stays_off_and_says_why(self):
        class Bad:
            def __init__(self, d, f): pass
            def start(self): raise RuntimeError("no output")
        self.c.monitor_factory = Bad
        self.w.record.monitor.click()
        self.assertFalse(self.c.monitoring)
        self.assertFalse(self.w.record.monitor.isChecked())
        self.assertIn("no output", self.c.last_message)
