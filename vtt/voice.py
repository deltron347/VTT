"""The voice chain: the one place that cleans up the microphone.

The same chain runs for dictation, for kept recordings and for the shared "VTT Microphone", so a
voice sounds the same everywhere. Order matters, and each step is chosen for a reason:

  1. Mic level      software gain. VTT never touches the sound card's own (hardware) gain, which
                    is deliberately fixed so it cannot distort.
  2. Rumble cut     a gentle high-pass at 75 Hz: removes desk thumps, fan hum and breath pops that
                    carry no voice.
  3. Noise cleanup  RNNoise (neural). Done BEFORE compression, because compression lifts quiet
                    sounds and would lift the noise with them.
  4. Noise gate     optional: turns what is left between words down further.
  5. Clarity        a small lift around 3 kHz (where consonants live) and a small cut around
                    300 Hz (where a voice gets boxy).
  6. Compression    evens out loud and soft words, with automatic make-up gain.
  7. Safety limiter always on, at -1 dBFS, so nothing can ever clip.

Audio runs at 48 kHz because that is what the sound server and RNNoise use.
"""
import dataclasses
from dataclasses import dataclass
from typing import Optional

import numpy as np

from . import rnnoise

RATE = 48000
LIMIT_DB = -1.0
CEILING = 10 ** (LIMIT_DB / 20)
LOOKAHEAD = int(RATE * 0.003)  # limiter look-ahead, samples

GAIN_RANGE = (-12, 24)


@dataclass(frozen=True)
class VoiceSettings:
    gain_db: int = 0        # software mic level, dB
    noise: int = 70         # noise cleanup strength, 0 (off) .. 100
    rumble: bool = True     # cut low rumble
    gate: int = 0           # noise gate amount, 0 (off) .. 100
    clarity: int = 30       # presence lift, 0 .. 100
    compress: int = 40      # compression amount, 0 (off) .. 100

    def clamped(self) -> "VoiceSettings":
        c = lambda v, lo, hi: int(min(hi, max(lo, v)))
        return VoiceSettings(c(self.gain_db, *GAIN_RANGE), c(self.noise, 0, 100), bool(self.rumble),
                             c(self.gate, 0, 100), c(self.clarity, 0, 100), c(self.compress, 0, 100))


# Presets: (label, settings). "off" has no processing at all.
PRESETS = {
    "narration": ("Narration (clear, clean voice)", VoiceSettings(0, 70, True, 25, 35, 45)),
    "dictation": ("Dictation (speech to text)", VoiceSettings(0, 0, True, 0, 0, 30)),
    "noisy": ("Noisy room (stronger cleanup)", VoiceSettings(0, 100, True, 50, 30, 50)),
    "natural": ("Natural (light touch)", VoiceSettings(0, 40, True, 0, 15, 20)),
    "off": ("Off (original sound)", None),
}
DEFAULT_PRESET = "narration"
SETTING_FIELDS = tuple(f.name for f in dataclasses.fields(VoiceSettings))


def preset_settings(name: str) -> Optional[VoiceSettings]:
    return PRESETS[name][1]


def matching_preset(settings: VoiceSettings) -> str:
    """The preset these settings equal, or "custom"."""
    for name, (_label, s) in PRESETS.items():
        if s is not None and s == settings:
            return name
    return "custom"


def for_dictation(settings: VoiceSettings, denoise: bool) -> VoiceSettings:
    """Speech recognition copes with background noise better than with the artefacts a heavy
    cleanup leaves, so dictation skips the noise cleanup and the gate unless asked."""
    if denoise:
        return settings
    return dataclasses.replace(settings, noise=0, gate=0)


def _board(plugins, pb):
    return pb.Pedalboard(plugins) if plugins else None


class VoiceChain:
    """Streaming processor. process() takes and returns blocks of any (equal) length."""

    def __init__(self, settings: VoiceSettings, samplerate: int = RATE, denoiser=None):
        import pedalboard as pb
        s = self.settings = settings.clamped()
        self.samplerate = samplerate
        pre = []
        if s.gain_db:
            pre.append(pb.Gain(gain_db=float(s.gain_db)))
        if s.rumble:
            # two gentle stages = 12 dB per octave (one alone is too weak to matter at 30 Hz)
            pre.append(pb.HighpassFilter(cutoff_frequency_hz=75.0))
            pre.append(pb.HighpassFilter(cutoff_frequency_hz=75.0))
        post = []
        if s.gate:
            post.append(pb.NoiseGate(threshold_db=-70.0 + 0.50 * s.gate, ratio=2.0 + 0.08 * s.gate,
                                     attack_ms=2.0, release_ms=180.0))
        if s.clarity:
            post.append(pb.PeakFilter(cutoff_frequency_hz=300.0, gain_db=-0.02 * s.clarity, q=1.0))
            post.append(pb.PeakFilter(cutoff_frequency_hz=3000.0, gain_db=0.04 * s.clarity, q=0.8))
        if s.compress:
            thr = -10.0 - 0.18 * s.compress
            ratio = 1.5 + 0.045 * s.compress
            post.append(pb.Compressor(threshold_db=thr, ratio=ratio, attack_ms=6.0, release_ms=120.0))
            post.append(pb.Gain(gain_db=-thr * (1.0 - 1.0 / ratio) * 0.5))  # make-up
        # A brick-wall limiter with a true ceiling and no automatic make-up gain. (pedalboard's plain
        # Limiter is a loudness maximizer: it boosts quiet signals, which would undo the settings.)
        post.append(pb.BrickwallLimiter(ceiling_db=LIMIT_DB, release_ms=100.0, lookahead_ms=LOOKAHEAD * 1000.0 / RATE))
        self._pre = _board(pre, pb)
        self._post = _board(post, pb)
        self.denoiser = denoiser
        if self.denoiser is None and s.noise and samplerate == rnnoise.RATE and rnnoise.available():
            self.denoiser = rnnoise.Denoiser(s.noise / 100.0)

    @property
    def noise_cleanup_active(self) -> bool:
        return self.denoiser is not None

    def process(self, block) -> np.ndarray:
        x = np.ascontiguousarray(block, dtype=np.float32)
        n = x.size
        if n == 0:
            return x
        if self._pre is not None:
            x = self._pre(x, self.samplerate, reset=False)
        if self.denoiser is not None:
            x = self.denoiser.process(x)
        x = self._post(x, self.samplerate, reset=False)
        if len(x) < n:  # the limiter's look-ahead swallows a few samples at the very start
            x = np.concatenate([np.zeros(n - len(x), np.float32), x])
        x = np.nan_to_num(np.asarray(x, dtype=np.float32), copy=False)
        return np.clip(x, -CEILING, CEILING, out=x)  # last-resort guard: nothing can ever clip

    @property
    def latency_samples(self) -> int:
        """How far the output trails the input: the limiter's look-ahead plus RNNoise's frame."""
        return LOOKAHEAD + (rnnoise.FRAME if self.denoiser is not None else 0)

    def process_clip(self, clip, block: int = 1024) -> np.ndarray:
        """Run a whole recording through this (fresh) chain. The delay is taken out again, so the
        result lines up sample for sample with the input, which makes before/after comparison fair."""
        clip = np.asarray(clip, dtype=np.float32)
        if clip.size == 0:
            return clip
        lag = self.latency_samples
        data = np.concatenate([clip, np.zeros(lag, np.float32)])
        out = np.concatenate([self.process(data[i:i + block]) for i in range(0, len(data), block)])
        return out[lag:lag + len(clip)]


def make_chain(settings: Optional[VoiceSettings], samplerate: int = RATE) -> Optional[VoiceChain]:
    """None means "no processing" (the Off preset)."""
    if settings is None:
        return None
    return VoiceChain(settings, samplerate)


# ---- measuring a clip --------------------------------------------------------------------------

def _db(x: float) -> float:
    return -100.0 if x <= 1e-5 else max(-100.0, 20.0 * float(np.log10(x)))


def analyze(clip, samplerate: int = RATE) -> Optional[dict]:
    """Rough numbers a person can read: how loud the background is, how loud the voice is.

    noise_db  RMS of the quietest 10 % of 20 ms frames (the room between words)
    voice_db  RMS over the frames clearly above that (the speech)
    peak_db   the loudest sample
    Returns None for a clip too short to judge.
    """
    x = np.asarray(clip, dtype=np.float64)
    n = int(samplerate * 0.02)
    frames = len(x) // n
    if frames < 10:
        return None
    f = x[:frames * n].reshape(frames, n)
    power = np.mean(f * f, axis=1)
    rms = np.sqrt(power)
    noise = float(np.percentile(rms, 10))
    floor_db = _db(noise)
    loud = rms > max(noise * 4.0, 1e-4)  # about 12 dB above the room
    voice = float(np.sqrt(np.mean(power[loud]))) if loud.any() else None
    return {"noise_db": floor_db, "voice_db": _db(voice) if voice is not None else None,
            "peak_db": _db(float(np.max(np.abs(x)))), "seconds": len(x) / samplerate}


def suggest_gain(stats: Optional[dict], target_db: float = -20.0) -> Optional[int]:
    """The mic level that would put the voice near target_db RMS without pushing peaks past -3 dBFS.
    `stats` must come from the UNPROCESSED clip. Returns None when there is no voice to measure."""
    if not stats or stats.get("voice_db") is None:
        return None
    want = target_db - stats["voice_db"]
    want = min(want, -3.0 - stats["peak_db"])
    return int(round(min(GAIN_RANGE[1], max(GAIN_RANGE[0], want))))


# ---- bridging to the saved config ---------------------------------------------------------------

def settings_from_config(cfg) -> VoiceSettings:
    return VoiceSettings(cfg.voice_gain_db, cfg.voice_noise, cfg.voice_rumble, cfg.voice_gate,
                         cfg.voice_clarity, cfg.voice_compress).clamped()


def config_fields(settings: VoiceSettings) -> dict:
    """The Config field values that hold these settings (for dataclasses.replace)."""
    s = settings.clamped()
    return {"voice_gain_db": s.gain_db, "voice_noise": s.noise, "voice_rumble": s.rumble,
            "voice_gate": s.gate, "voice_clarity": s.clarity, "voice_compress": s.compress}


def settings_for(cfg, purpose: str) -> Optional[VoiceSettings]:
    """What to apply for "record", "dictation" or "share"; None means leave the sound alone."""
    if cfg.voice_preset == "off":
        return None
    s = settings_from_config(cfg)
    if purpose == "record":
        return s if cfg.voice_for_record else None
    if purpose == "dictation":
        return for_dictation(s, cfg.voice_dictation_denoise) if cfg.voice_for_dictation else None
    if purpose == "share":
        return s
    raise ValueError(purpose)
