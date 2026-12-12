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
from tests.test_controller import (FakeEngine, FakeOutput, FakeRecorder, Runner,  # noqa: E402
                                   Sounds, SyncWorker)


class MainWindowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.recorder = FakeRecorder()
        self.output = FakeOutput()
        self.c = Controller(
            root / "config.toml", root / "state", FakeEngine(), SyncWorker(),
            lambda device, on_level: self.recorder, self.output, Sounds(), runner=Runner(),
            autostart_exec="/x/bin/vtt", autostart_dir=root / "autostart",
            is_downloaded=lambda n: n == "tiny", downloader=lambda n, p: None,
            device_lister=lambda: [audio.DEFAULT_DEVICE])
        self.w = MainWindow(self.c)

    def tearDown(self):
        self.w.mic.timer.stop()
        self.w.close()
        self.tmp.cleanup()

    def test_tabs_switch(self):
        names = [self.w.tabs.tabText(i) for i in range(self.w.tabs.count())]
        self.assertEqual(names, ["Mic", "Routing", "Accuracy", "Settings"])
        for i in range(self.w.tabs.count()):
            self.w.tabs.setCurrentIndex(i)
            APP.processEvents()
            self.assertIs(self.w.tabs.currentIndex(), i)

    def test_close_hides(self):
        self.w.show()
        self.w.close()
        self.assertFalse(self.w.isVisible())

    def test_accuracy_record_button_adds_row_not_output(self):
        tab = self.w.accuracy
        tab.toggle_record()
        self.assertEqual(self.c.state, "recording")
        tab.toggle_record()
        self.assertEqual(tab.table.rowCount(), 1)
        self.assertEqual(self.output.calls, [])
        self.assertIsNone(self.c.accuracy_sink)
        self.assertIn("runs", tab.averages.text())

    def test_routing_shows_delivery(self):
        self.c.on_ptt("start")
        self.c.on_ptt("stop")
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


if __name__ == "__main__":
    unittest.main()
