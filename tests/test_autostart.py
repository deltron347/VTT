import tempfile
import unittest
from pathlib import Path

from vtt import autostart


class AutostartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "autostart"

    def test_entry(self):
        e = autostart.desktop_entry("/x/vtt", True)
        for line in ("[Desktop Entry]", "Type=Application", "Name=VTT", "Icon=vtt",
                     "Exec=/x/vtt --tray", "Terminal=false", "X-GNOME-Autostart-enabled=true"):
            self.assertIn(line, e.splitlines())
        self.assertIn("Exec=/x/vtt", autostart.desktop_entry("/x/vtt", False).splitlines())

    def test_enable_disable_idempotent(self):
        for _ in range(2):
            autostart.set_enabled(True, "/x/vtt", self.dir)
            self.assertTrue(autostart.is_enabled(self.dir))
        text = (self.dir / "vtt.desktop").read_text()
        self.assertIn("Exec=/x/vtt --tray", text)
        self.assertIn("X-GNOME-Autostart-enabled=true", text)
        for _ in range(2):
            autostart.set_enabled(False, "/x/vtt", self.dir)
            self.assertFalse(autostart.is_enabled(self.dir))


if __name__ == "__main__":
    unittest.main()
