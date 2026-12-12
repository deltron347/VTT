"""Deliver dictated text: ydotool typing with a wl-copy clipboard fallback."""
import os
import subprocess

from . import paths

NOTIFY_TIMEOUT = 10


class Output:
    def __init__(self, runner=subprocess.run, env=None):
        self._run = runner
        self._env = dict(os.environ) if env is None else dict(env)
        self._env.setdefault("YDOTOOL_SOCKET", paths.ydotool_socket(self._env))
        self.last_error: str | None = None

    def deliver(self, text: str, mode: str) -> str:
        text = text.strip()
        if not text:
            return "empty"
        text += " "
        self.last_error = None
        if mode == "auto-type":
            if self._type(text):
                return "typed"
            return self._clipboard(text, "Copied to clipboard (could not type)")
        return self._clipboard(text, "Copied to clipboard")

    def _type(self, text: str) -> bool:
        try:
            r = self._run(["ydotool", "type", "--key-delay", "3", "--", text],
                          env=self._env, timeout=30, capture_output=True)
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as e:
            self.last_error = str(e) or type(e).__name__
            return False
        if r.returncode == 0:
            return True
        err = r.stderr
        if isinstance(err, bytes):
            err = err.decode(errors="replace")
        self.last_error = (err or "").strip() or f"ydotool exited {r.returncode}"
        return False

    def _clipboard(self, text: str, message: str) -> str:
        try:
            r = self._run(["wl-copy", "--", text], timeout=NOTIFY_TIMEOUT, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            return "failed"
        if r.returncode != 0:
            return "failed"
        try:
            self._run(["notify-send", "-a", "VTT", "-i", "vtt", "VTT", message],
                      timeout=NOTIFY_TIMEOUT, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)
        except Exception:
            pass
        return "clipboard"
