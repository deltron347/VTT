"""Deliver dictated text: ydotool typing with a wl-copy clipboard fallback.

Typing runs through subprocess.Popen so the GUI thread can interrupt it (interrupt()) when the
push-to-talk key goes down again: letters typed while Ctrl is held would become shortcuts.
"""
import os
import subprocess
import threading

from . import paths

NOTIFY_TIMEOUT = 10
KEY_DELAY_MS = "4"
KEY_HOLD_MS = "4"

MSG_COPIED = "Copied to clipboard"
MSG_COULD_NOT_TYPE = "Copied to clipboard (could not type)"
MSG_NON_ASCII = "Copied to clipboard (text has characters ydotool cannot type)"
MSG_INTERRUPTED = "Typing interrupted: full text copied to clipboard"

# Typographic punctuation Whisper likes to emit; ydotool's US keymap can only type ASCII.
_ASCII_MAP = str.maketrans({
    "’": "'", "‘": "'",
    "“": '"', "”": '"',
    "—": "-", "–": "-",
    "…": "...",
})


def ydotool_timeout(text: str) -> float:
    """Seconds to allow ydotool: about 8 ms per character (delay + hold) plus a margin."""
    return 10 + 0.02 * len(text)


def to_typeable(text: str) -> str:
    return text.translate(_ASCII_MAP)


class Output:
    def __init__(self, runner=subprocess.run, env=None, popen=subprocess.Popen):
        self._run = runner
        self._popen = popen
        self._env = dict(os.environ) if env is None else dict(env)
        self._env.setdefault("YDOTOOL_SOCKET", paths.ydotool_socket(self._env))
        self.last_error: str | None = None
        self._lock = threading.Lock()
        self._proc = None
        self._interrupted = False

    def interrupt(self) -> bool:
        """Kill the running ydotool, if any (thread-safe). True if one was running."""
        with self._lock:
            proc = self._proc
            if proc is None:
                return False
            self._interrupted = True
        try:
            proc.kill()
        except Exception:
            pass
        return True

    def deliver(self, text: str, mode: str) -> str:
        """Return "typed" | "clipboard" | "interrupted" | "failed" | "empty"."""
        text = text.strip()
        if not text:
            return "empty"
        text += " "
        self.last_error = None
        if mode == "auto-type":
            typeable = to_typeable(text)
            if not typeable.isascii():
                return self._clipboard(text, MSG_NON_ASCII)
            result = self._type(typeable)
            if result == "typed":
                return "typed"
            if result == "interrupted":
                if self._clipboard(text, MSG_INTERRUPTED) == "clipboard":
                    return "interrupted"
                return "failed"
            return self._clipboard(text, MSG_COULD_NOT_TYPE)
        return self._clipboard(text, MSG_COPIED)

    def _type(self, text: str) -> str:
        """Return "typed" | "interrupted" | "failed"."""
        argv = ["ydotool", "type", "--key-delay", KEY_DELAY_MS, "--key-hold", KEY_HOLD_MS,
                "--", text]
        with self._lock:
            self._interrupted = False
            try:
                proc = self._popen(argv, env=self._env, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE)
            except (FileNotFoundError, OSError) as e:
                self.last_error = str(e) or type(e).__name__
                return "failed"
            self._proc = proc
        err = b""
        try:
            try:
                _out, err = proc.communicate(timeout=ydotool_timeout(text))
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.communicate()
                except Exception:
                    pass
                self.last_error = "ydotool timed out"
                return "failed"
            except OSError as e:
                self.last_error = str(e) or type(e).__name__
                return "failed"
        finally:
            with self._lock:
                self._proc = None
                interrupted, self._interrupted = self._interrupted, False
        if interrupted:
            self.last_error = "typing interrupted by the push-to-talk key"
            return "interrupted"
        if proc.returncode == 0:
            return "typed"
        if isinstance(err, bytes):
            err = err.decode(errors="replace")
        self.last_error = (err or "").strip() or f"ydotool exited {proc.returncode}"
        return "failed"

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
