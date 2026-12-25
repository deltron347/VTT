"""Config dataclass with tolerant load and atomic save."""
import json
import logging
import os
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

VOICE_PRESETS = ("narration", "dictation", "noisy", "natural", "off", "custom")
_RANGES = {"max_seconds": (5, 1800), "voice_gain_db": (-12, 24), "voice_noise": (0, 100),
           "voice_gate": (0, 100), "voice_eq_low": (-12, 12), "voice_eq_mid": (-12, 12),
           "voice_eq_high": (-12, 12), "voice_compress": (0, 100), "voice_saturation": (0, 100)}
MODELS = ("tiny", "base", "small", "medium", "large-v3-turbo", "large-v3")
OUTPUT_MODES = ("auto-type", "clipboard")


@dataclass
class Config:
    ptt_key: str = "KEY_RIGHTCTRL"
    model: str = "large-v3-turbo"
    language: str = "en"
    autostart: bool = True
    sounds: bool = True
    max_seconds: int = 300
    output_mode: str = "auto-type"  # or "clipboard"
    input_device: str = ""  # "" = default
    paused: bool = False
    recordings_dir: str = ""  # "" = /media/narration
    # Voice chain (see voice.py). The six numbers are the current slider positions; voice_preset
    # names the preset they came from ("custom" once edited, "off" = no processing at all).
    voice_preset: str = "narration"
    voice_gain_db: int = 6
    voice_noise: int = 70
    voice_rumble: bool = True
    voice_gate: int = 25
    voice_eq_low: int = 1
    voice_eq_mid: int = 0
    voice_eq_high: int = 3
    voice_compress: int = 45
    voice_saturation: int = 10
    voice_for_record: bool = True       # processed Record tab takes
    voice_keep_original: bool = True    # ...and also keep the untouched take next to it
    voice_for_dictation: bool = True    # processed dictation
    voice_dictation_denoise: bool = False  # dictation: also use noise cleanup (can hurt accuracy)
    voice_share: bool = False           # offer the processed mic to other apps as "VTT Microphone"


def _valid(name: str, default, value) -> bool:
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        lo, hi = _RANGES.get(name, (None, None))
        return True if lo is None else lo <= value <= hi
    if not isinstance(value, str):
        return False
    if name == "model":
        return value in MODELS
    if name == "output_mode":
        return value in OUTPUT_MODES
    if name == "voice_preset":
        return value in VOICE_PRESETS
    return True


def load(path: Path) -> Config:
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        return Config()
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as e:
        logging.warning("could not read config %s: %s; using defaults", path, e)
        return Config()
    defaults = Config()
    kwargs = {}
    for f in fields(Config):
        if f.name in data and _valid(f.name, getattr(defaults, f.name), data[f.name]):
            kwargs[f.name] = data[f.name]
    return Config(**kwargs)


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return json.dumps(v)


def save(cfg: Config, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(f"{f.name} = {_toml_value(getattr(cfg, f.name))}\n" for f in fields(Config))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
