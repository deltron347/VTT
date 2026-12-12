"""Deliver dictated text: ydotool typing with a wl-copy clipboard fallback.

Text is typed in short chunks, one `ydotool type` each, so the GUI thread can interrupt typing
between chunks (interrupt()) when the push-to-talk key goes down again: letters typed while Ctrl
is held would become shortcuts. A running ydotool is never killed: a kill mid-character could
leave a key or Shift held down on the virtual keyboard.
"""
import os
import subprocess
import threading

from . import paths

NOTIFY_TIMEOUT = 10
KEY_DELAY_MS = "4"
KEY_HOLD_MS = "4"
CHUNK_CHARS = 16

MSG_COPIED = "Copied to clipboard"
MSG_COULD_NOT_TYPE = "Copied to clipboard (could not type)"
MSG_NON_ASCII = "Copied to clipboard (text has characters ydotool cannot type)"
MSG_INTERRUPTED = "Typing interrupted: the rest was copied to the clipboard"

# Typographic punctuation Whisper likes to emit; ydotool's US keymap can only type ASCII.
_ASCII_MAP = str.maketrans({
    "\u2019": "'", "\u2018": "'",
    "\u201c": '"', "\u201d": '"',
    "\u2014": "-", "\u2013": "-",
    "\u2026": "...",
})


def ydotool_timeout(text: str) -> float:
    """Seconds to allow ydotool: about 8 ms per character (delay + hold) plus a margin."""
    return 10 + 0.02 * len(text)


def to_typeable(text: str) -> str:
    return text.translate(_ASCII_MAP)


def chunks(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """Split text into pieces of at most `size` characters, preferring to cut after a space."""
    out = []
    rest = text
    while rest:
        if len(rest) <= size:
            out.append(rest)
            break
        cut = rest.rfind(" ", 0, size) + 1 or size
        out.append(rest[:cut])
        rest = rest[cut:]
    return out


class Output:
    def __init__(self, runner=subprocess.run, env=None):
        self._run = runner
        self._env = dict(os.environ) if env is None else dict(env)
        self._env["YDOTOOL_SOCKET"] = paths.ydotool_socket(self._env)  # always VTT's own daemon
        self.last_error: str | None = None
        self._interrupt = threading.Event()

    def interrupt(self) -> None:
        """Stop typing after the current chunk (thread-safe). Never kills ydotool."""
        self._interrupt.set()

    def deliver(self, text: str, mode: str) -> str:
        """Return "typed" | "clipboard" | "interrupted" | "failed" | "empty"."""
        self._interrupt.clear()
        text = text.strip()
        if not text:
            return "empty"
        text += " "
        self.last_error = None
        if mode != "auto-type":
            return self._clipboard(text, MSG_COPIED)
        typeable = to_typeable(text)
        if not typeable.isascii():
            return self._clipboard(text, MSG_NON_ASCII)
        parts = chunks(typeable)
        for i, part in enumerate(parts):
            if i > 0 and self._interrupt.is_set():
                self.last_error = "typing interrupted by the push-to-talk key"
                rest = "".join(parts[i:])
                if self._clipboard(rest, MSG_INTERRUPTED) == "clipboard":
                    return "interrupted"
                return "failed"
            if not self._type(part):
                # Nothing typed yet: copy the original text (keeps typographic punctuation).
                rest = text if i == 0 else "".join(parts[i:])
                return self._clipboard(rest, MSG_COULD_NOT_TYPE)
        return "typed"

    def _type(self, chunk: str) -> bool:
        argv = ["ydotool", "type", "--key-delay", KEY_DELAY_MS, "--key-hold", KEY_HOLD_MS,
                "--", chunk]
        try:
            r = self._run(argv, env=self._env, timeout=ydotool_timeout(chunk),
                          capture_output=True)
        except subprocess.TimeoutExpired:
            self.last_error = "ydotool timed out"
            return False
        except (FileNotFoundError, OSError) as e:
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
