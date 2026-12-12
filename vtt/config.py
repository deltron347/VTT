"""Config dataclass with tolerant load and atomic save."""
import json
import logging
import os
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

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


def _valid(name: str, default, value) -> bool:
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        return 5 <= value <= 1800 if name == "max_seconds" else True
    if not isinstance(value, str):
        return False
    if name == "model":
        return value in MODELS
    if name == "output_mode":
        return value in OUTPUT_MODES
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
