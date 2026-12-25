import logging
import tempfile
import unittest
from pathlib import Path

from vtt import paths
from vtt.config import Config, MODELS, load, save


class PathsTest(unittest.TestCase):
    def test_xdg(self):
        env = {"XDG_CONFIG_HOME": "/c", "XDG_STATE_HOME": "/s", "XDG_RUNTIME_DIR": "/r"}
        self.assertEqual(paths.config_dir(env), Path("/c/vtt"))
        self.assertEqual(paths.state_dir(env), Path("/s/vtt"))
        self.assertEqual(paths.autostart_dir(env), Path("/c/autostart"))
        self.assertEqual(paths.ydotool_socket(env), "/r/vtt-ydotool.sock")

    def test_home_fallback(self):
        env = {"HOME": "/h"}
        self.assertEqual(paths.config_dir(env), Path("/h/.config/vtt"))
        self.assertEqual(paths.state_dir(env), Path("/h/.local/state/vtt"))
        self.assertEqual(paths.autostart_dir(env), Path("/h/.config/autostart"))
        self.assertTrue(paths.ydotool_socket(env).endswith("/vtt-ydotool.sock"))
        self.assertTrue(paths.ydotool_socket(env).startswith("/run/user/"))


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "sub" / "config.toml"

    def write(self, text):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text)

    def test_models(self):
        self.assertEqual(MODELS, ("tiny", "base", "small", "medium", "large-v3-turbo", "large-v3"))

    def test_missing(self):
        self.assertEqual(load(self.path), Config())

    def test_roundtrip(self):
        cfg = Config(ptt_key="KEY_F9", model="small", language="de", autostart=False,
                     sounds=False, max_seconds=60, output_mode="clipboard",
                     input_device='My "mic" \\ x', paused=True)
        save(cfg, self.path)
        self.assertEqual(load(self.path), cfg)

    def test_invalid_values(self):
        self.write('model = "huge"\nmax_seconds = 2\nlanguage = "fr"\n')
        cfg = load(self.path)
        self.assertEqual(cfg.model, "large-v3-turbo")
        self.assertEqual(cfg.max_seconds, 300)
        self.assertEqual(cfg.language, "fr")

    def test_wrong_types_and_output_mode(self):
        self.write('sounds = "yes"\nmax_seconds = true\noutput_mode = "fax"\npaused = true\n')
        cfg = load(self.path)
        self.assertTrue(cfg.sounds)
        self.assertEqual(cfg.max_seconds, 300)
        self.assertEqual(cfg.output_mode, "auto-type")
        self.assertTrue(cfg.paused)

    def test_corrupt(self):
        self.write("[[[[")
        with self.assertLogs(level=logging.WARNING):
            self.assertEqual(load(self.path), Config())
        self.assertEqual(self.path.read_text(), "[[[[")

    def test_unknown_key(self):
        self.write('bogus = 1\nmodel = "tiny"\n')
        self.assertEqual(load(self.path), Config(model="tiny"))

    def test_save_leaves_no_tmp(self):
        save(Config(), self.path)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["config.toml"])


if __name__ == "__main__":
    unittest.main()


class VoiceConfigTest(unittest.TestCase):
    def test_ranges_and_preset_validated(self):
        d = tempfile.mkdtemp()
        p = Path(d) / "c.toml"
        p.write_text('voice_gain_db = 99\nvoice_noise = 40\nvoice_preset = "bogus"\nvoice_share = true\n')
        c = load(p)
        self.assertEqual((c.voice_gain_db, c.voice_noise, c.voice_preset, c.voice_share),
                         (6, 40, "narration", True))
        save(c, p)
        self.assertEqual(load(p), c)
