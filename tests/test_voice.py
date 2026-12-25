import dataclasses
import unittest

import numpy as np

from vtt import rnnoise, voice

R = voice.RATE


def speechlike(seconds=4.0, noise_db=-40.0, seed=1):
    rng = np.random.default_rng(seed)
    t = np.arange(int(R * seconds)) / R
    env = (np.sin(2 * np.pi * 3 * t) > 0) * 0.5 * (0.6 + 0.4 * np.sin(2 * np.pi * 0.7 * t))
    sig = sum(np.sin(2 * np.pi * 120 * k * t) / k for k in range(1, 12)) * 0.15 * env
    noise = rng.standard_normal(len(t)) * 10 ** (noise_db / 20)
    return (sig + noise).astype(np.float32)


def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.square(x, dtype=np.float64))) + 1e-9)


OFF = voice.VoiceSettings(0, 0, False, 0, 0, 0, 0, 0, 0)


class SettingsTest(unittest.TestCase):
    def test_clamped(self):
        s = voice.VoiceSettings(99, -5, True, 500, 40, -40, 13, -1, 900).clamped()
        self.assertEqual((s.gain_db, s.noise, s.gate, s.eq_low, s.eq_mid, s.eq_high, s.compress,
                          s.saturation), (24, 0, 100, 12, -12, 12, 0, 100))

    def test_presets_are_valid_and_matched(self):
        for name, (label, s) in voice.PRESETS.items():
            self.assertTrue(label)
            if s is not None:
                self.assertEqual(s, s.clamped(), name)
                self.assertEqual(voice.matching_preset(s), name)
        self.assertEqual(voice.matching_preset(voice.VoiceSettings(7, 1, True, 2, 3, 4, 5, 6, 7)), "custom")
        self.assertIn(voice.DEFAULT_PRESET, voice.PRESETS)

    def test_dictation_drops_cleanup_unless_asked(self):
        s = voice.VoiceSettings(3, 80, True, 40, 1, 2, 3, 20, 5)
        d = voice.for_dictation(s, denoise=False)
        self.assertEqual((d.noise, d.gate, d.gain_db, d.compress), (0, 0, 3, 20))
        self.assertEqual(voice.for_dictation(s, denoise=True), s)


class ChainTest(unittest.TestCase):
    def test_everything_off_is_clean_passthrough_below_limiter(self):
        x = speechlike() * 0.5
        y = voice.VoiceChain(OFF).process_clip(x)
        self.assertEqual(len(y), len(x))
        self.assertLess(np.max(np.abs(y - x)), 2e-3)

    def test_gain_is_applied(self):
        x = speechlike() * 0.1
        y = voice.VoiceChain(dataclasses.replace(OFF, gain_db=6)).process_clip(x)
        self.assertAlmostEqual(rms_db(y) - rms_db(x), 6.0, delta=0.2)

    def test_limiter_never_clips(self):
        x = np.clip(speechlike() * 20, -1, 1)
        y = voice.VoiceChain(voice.VoiceSettings(24, 0, True, 0, 12, 12, 12, 100, 100)).process_clip(x)
        self.assertLessEqual(float(np.max(np.abs(y))), 10 ** (voice.LIMIT_DB / 20) + 0.01)

    def test_rumble_cut_removes_low_hum(self):
        t = np.arange(R * 2) / R
        hum = (0.3 * np.sin(2 * np.pi * 30 * t)).astype(np.float32)
        y = voice.VoiceChain(dataclasses.replace(OFF, rumble=True)).process_clip(hum)
        self.assertLess(rms_db(y[R // 2:]), rms_db(hum) - 10)

    def test_compression_narrows_loud_vs_soft(self):
        t = np.arange(R * 2) / R
        tone = np.sin(2 * np.pi * 500 * t).astype(np.float32)
        x = np.concatenate([tone * 0.5, tone * 0.05])
        y = voice.VoiceChain(dataclasses.replace(OFF, compress=80)).process_clip(x)
        before = rms_db(x[R // 2:R * 2 - 2000]) - rms_db(x[R * 2 + R // 2:])
        after = rms_db(y[R // 2:R * 2 - 2000]) - rms_db(y[R * 2 + R // 2:])
        self.assertLess(after, before - 4)

    def test_gate_quiets_the_room_between_words(self):
        x = speechlike(noise_db=-45)
        plain = voice.VoiceChain(OFF).process_clip(x)
        gated = voice.VoiceChain(dataclasses.replace(OFF, gate=80)).process_clip(x)
        self.assertLess(voice.analyze(gated)["noise_db"], voice.analyze(plain)["noise_db"] - 6)

    def test_block_size_does_not_matter(self):
        x = speechlike(2.0)
        s = voice.PRESETS["narration"][1]
        a = voice.VoiceChain(s).process_clip(x, 1024)
        b = voice.VoiceChain(s).process_clip(x, 333)
        self.assertLess(float(np.max(np.abs(a - b))), 1e-3)

    def test_empty_block(self):
        self.assertEqual(len(voice.VoiceChain(OFF).process(np.zeros(0, np.float32))), 0)

    def test_off_preset_means_no_chain(self):
        self.assertIsNone(voice.make_chain(voice.preset_settings("off")))
        self.assertIsNotNone(voice.make_chain(voice.preset_settings("narration")))

    def test_noise_cleanup_skipped_at_other_sample_rates(self):
        c = voice.VoiceChain(voice.VoiceSettings(noise=100), samplerate=44100)
        self.assertFalse(c.noise_cleanup_active)

    def test_fake_denoiser_is_used_and_strength_zero_skips(self):
        class Fake:
            calls = 0

            def process(self, b):
                Fake.calls += 1
                return b * 0.0
        c = voice.VoiceChain(OFF, denoiser=Fake())
        y = c.process(np.ones(480, np.float32) * 0.1)
        self.assertEqual(Fake.calls, 1)
        self.assertLess(float(np.max(np.abs(y))), 1e-6)
        self.assertFalse(voice.VoiceChain(voice.VoiceSettings(noise=0)).noise_cleanup_active)


@unittest.skipUnless(rnnoise.available(), "RNNoise library not installed")
class RnnoiseTest(unittest.TestCase):
    def test_length_preserved_for_odd_blocks(self):
        d = rnnoise.Denoiser()
        x = speechlike(1.0)
        out = np.concatenate([d.process(x[i:i + 777]) for i in range(0, len(x), 777)])
        self.assertEqual(len(out), len(x))

    def test_steady_noise_is_removed(self):
        rng = np.random.default_rng(3)
        x = (rng.standard_normal(R * 3) * 0.01).astype(np.float32)
        d = rnnoise.Denoiser()
        out = np.concatenate([d.process(x[i:i + 1024]) for i in range(0, len(x), 1024)])
        self.assertLess(rms_db(out[R:]), rms_db(x) - 20)

    def test_strength_zero_is_the_original_delayed(self):
        x = speechlike(0.5)
        out = rnnoise.Denoiser(strength=0.0).process(x)
        self.assertTrue(np.allclose(out[rnnoise.FRAME:], x[:-rnnoise.FRAME], atol=1e-6))

    def test_chain_with_cleanup_lowers_noise(self):
        rng = np.random.default_rng(4)
        x = (rng.standard_normal(R * 3) * 0.01).astype(np.float32)
        s = dataclasses.replace(OFF, noise=100)
        c = voice.VoiceChain(s)
        self.assertTrue(c.noise_cleanup_active)
        self.assertLess(rms_db(c.process_clip(x)[R:]), rms_db(x) - 20)


class AnalyzeTest(unittest.TestCase):
    def test_numbers_make_sense(self):
        a = voice.analyze(speechlike(noise_db=-45))
        self.assertAlmostEqual(a["noise_db"], -45, delta=3)
        self.assertGreater(a["voice_db"], a["noise_db"] + 12)
        self.assertLess(a["peak_db"], 0)

    def test_too_short_or_silent(self):
        self.assertIsNone(voice.analyze(np.zeros(100)))
        a = voice.analyze(np.zeros(R))
        self.assertIsNone(a["voice_db"])

    def test_suggest_gain(self):
        stats = {"voice_db": -32.0, "peak_db": -20.0}
        self.assertEqual(voice.suggest_gain(stats), 12)
        # peaks limit it
        self.assertEqual(voice.suggest_gain({"voice_db": -32.0, "peak_db": -8.0}), 5)
        self.assertEqual(voice.suggest_gain({"voice_db": -5.0, "peak_db": -1.0}), -12)  # floor of the range
        self.assertIsNone(voice.suggest_gain({"voice_db": None, "peak_db": -30}))
        self.assertIsNone(voice.suggest_gain(None))


class ConfigBridgeTest(unittest.TestCase):
    def cfg(self, **kw):
        from vtt.config import Config
        return dataclasses.replace(Config(), **kw)

    def test_defaults_equal_the_default_preset(self):
        self.assertEqual(voice.settings_from_config(self.cfg()), voice.preset_settings(voice.DEFAULT_PRESET))
        self.assertEqual(self.cfg().voice_preset, voice.DEFAULT_PRESET)

    def test_round_trip(self):
        s = voice.VoiceSettings(5, 10, False, 20, 3, -4, 5, 40, 15)
        self.assertEqual(voice.settings_from_config(self.cfg(**voice.config_fields(s))), s)

    def test_purposes(self):
        c = self.cfg()
        self.assertEqual(voice.settings_for(c, "record"), voice.settings_from_config(c))
        self.assertEqual(voice.settings_for(c, "dictation").noise, 0)
        self.assertEqual(voice.settings_for(self.cfg(voice_dictation_denoise=True), "dictation").noise, 70)
        self.assertIsNone(voice.settings_for(self.cfg(voice_for_record=False), "record"))
        self.assertIsNone(voice.settings_for(self.cfg(voice_for_dictation=False), "dictation"))
        self.assertIsNotNone(voice.settings_for(self.cfg(voice_for_record=False), "share"))
        self.assertIsNone(voice.settings_for(self.cfg(voice_preset="off"), "share"))
        with self.assertRaises(ValueError):
            voice.settings_for(c, "other")


class EqSaturationTest(unittest.TestCase):
    def tone_gain(self, f, **kw):
        t = np.arange(R * 2) / R
        x = (0.1 * np.sin(2 * np.pi * f * t)).astype(np.float32)
        y = voice.VoiceChain(dataclasses.replace(OFF, **kw)).process_clip(x)
        return rms_db(y[R // 2:]) - rms_db(x[R // 2:])

    def test_three_bands_move_their_own_region(self):
        self.assertAlmostEqual(self.tone_gain(60, eq_low=6), 6, delta=1.5)
        self.assertAlmostEqual(self.tone_gain(1000, eq_mid=-6), -6, delta=1.0)
        self.assertAlmostEqual(self.tone_gain(10000, eq_high=6), 6, delta=1.5)
        self.assertLess(abs(self.tone_gain(1000, eq_low=6, eq_high=6)), 1.0)  # mid left alone

    def test_saturation_rounds_peaks_but_keeps_small_signals(self):
        self.assertLess(abs(self.tone_gain(500, saturation=100)), 1.0)  # quiet tone: ~unchanged
        t = np.arange(R) / R
        loud = (0.8 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
        y = voice.VoiceChain(dataclasses.replace(OFF, saturation=100)).process_clip(loud)
        self.assertLess(float(np.max(np.abs(y))), 0.75)
        self.assertGreater(float(np.max(np.abs(y))), 0.4)
