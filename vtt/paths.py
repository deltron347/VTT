"""XDG-aware locations. All functions take an env mapping so tests can fake it."""
import os
from collections.abc import Mapping
from pathlib import Path


def _home(env: Mapping[str, str]) -> Path:
    h = env.get("HOME")
    return Path(h) if h else Path.home()


def _config_home(env: Mapping[str, str]) -> Path:
    x = env.get("XDG_CONFIG_HOME")
    return Path(x) if x else _home(env) / ".config"


def config_dir(env: Mapping[str, str] = os.environ) -> Path:
    return _config_home(env) / "vtt"


def state_dir(env: Mapping[str, str] = os.environ) -> Path:
    x = env.get("XDG_STATE_HOME")
    base = Path(x) if x else _home(env) / ".local" / "state"
    return base / "vtt"


def autostart_dir(env: Mapping[str, str] = os.environ) -> Path:
    return _config_home(env) / "autostart"


def ydotool_socket(env: Mapping[str, str] = os.environ) -> str:
    rt = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return f"{rt}/vtt-ydotool.sock"  # own name: never shares the distro ydotoold's socket


def recordings_dir(env: Mapping[str, str] = os.environ) -> Path:
    """Where kept recordings go: ~/Music/VTT Recordings (easy to find, and importable in a DAW)."""
    return _home(env) / "Music" / "VTT Recordings"
