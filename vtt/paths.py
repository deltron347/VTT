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


DEFAULT_RECORDINGS = "/media/narration"


def fallback_recordings_dir(env: Mapping[str, str] = os.environ) -> Path:
    """Used when the chosen folder is missing or not writable, so a take is never lost."""
    return _home(env) / "Music" / "Narration"


def writable_dir(path) -> bool:
    """True if `path` exists (or can be created) and this user can write into it."""
    p = Path(path)
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return os.access(p, os.W_OK | os.X_OK)
