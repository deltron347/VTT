import subprocess
import threading
import unittest
from types import SimpleNamespace

from vtt.output import Output, ydotool_timeout


class FakeRunner:
    """Fake subprocess.run for wl-copy and notify-send."""

    def __init__(self, behaviors=None):
        self.calls = []
        self.behaviors = behaviors or {}

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        b = self.behaviors.get(argv[0], 0)
        if isinstance(b, BaseException):
            raise b
        return SimpleNamespace(returncode=b, stderr=b"err" if b else b"", stdout=b"")


class FakeProc:
    def __init__(self, returncode=0, stderr=b"", timeout_exc=False, block=False):
        self._rc = returncode
        self.returncode = None
        self._stderr = stderr
        self._timeout_exc = timeout_exc
        self._block = block
        self.killed = threading.Event()
        self.timeouts = []

    def communicate(self, timeout=None):
        self.timeouts.append(timeout)
        if self._timeout_exc and len(self.timeouts) == 1:
            raise subprocess.TimeoutExpired("ydotool", timeout)
        if self._block:
            self.killed.wait(5)
        self.returncode = -9 if self.killed.is_set() else self._rc
        return b"", self._stderr

    def kill(self):
        self.killed.set()


class FakePopen:
    """Fake subprocess.Popen for ydotool; behavior is a FakeProc or an exception."""

    def __init__(self, behavior=None):
        self.calls = []
        self.behavior = behavior
        self.procs = []
        self.started = threading.Event()

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        b = self.behavior if self.behavior is not None else FakeProc()
        if isinstance(b, BaseException):
            raise b
        if callable(b) and not isinstance(b, FakeProc):
            b = b()
        self.procs.append(b)
        self.started.set()
        return b


def names(r):
    return [c[0][0] for c in r.calls]


class OutputTests(unittest.TestCase):
    def make(self, behaviors=None, env=None, proc=None):
        r = FakeRunner(behaviors)
        p = FakePopen(proc)
        return r, p, Output(runner=r, popen=p, env={} if env is None else env)

    def test_typed(self):
        r, p, o = self.make()
        self.assertEqual(o.deliver("hello world", "auto-type"), "typed")
        self.assertEqual(len(p.calls), 1)
        self.assertEqual(r.calls, [])
        self.assertEqual(p.calls[0][0],
                         ["ydotool", "type", "--key-delay", "4", "--key-hold", "4",
                          "--", "hello world "])
        self.assertIs(p.calls[0][1]["stderr"], subprocess.PIPE)
        self.assertIs(p.calls[0][1]["stdout"], subprocess.DEVNULL)

    def test_timeout_scales_with_length(self):
        self.assertAlmostEqual(ydotool_timeout("x" * 1000), 30.0)
        self.assertAlmostEqual(ydotool_timeout(""), 10.0)
        r, p, o = self.make()
        o.deliver("a" * 499, "auto-type")  # 500 chars with the trailing space
        self.assertAlmostEqual(p.procs[0].timeouts[0], 20.0)

    def test_nonzero_falls_back(self):
        r, p, o = self.make(proc=FakeProc(returncode=1, stderr=b"err"))
        self.assertEqual(o.deliver("hello", "auto-type"), "clipboard")
        self.assertEqual(r.calls[0][0], ["wl-copy", "--", "hello "])
        self.assertEqual(r.calls[1][0][0], "notify-send")
        self.assertIn("Copied to clipboard (could not type)", r.calls[1][0])
        self.assertEqual(o.last_error, "err")

    def test_missing_ydotool(self):
        r, p, o = self.make(proc=FileNotFoundError("ydotool"))
        self.assertEqual(o.deliver("hi", "auto-type"), "clipboard")
        self.assertIn("ydotool", o.last_error)

    def test_timeout_kills_and_falls_back(self):
        proc = FakeProc(timeout_exc=True)
        r, p, o = self.make(proc=proc)
        self.assertEqual(o.deliver("hi", "auto-type"), "clipboard")
        self.assertTrue(proc.killed.is_set())
        self.assertIn("timed out", o.last_error)

    def test_interrupt_copies_full_text(self):
        proc = FakeProc(block=True)
        r, p, o = self.make(proc=proc)
        out = []
        t = threading.Thread(target=lambda: out.append(o.deliver("a long sentence", "auto-type")))
        t.start()
        self.assertTrue(p.started.wait(2))
        self.assertTrue(o.interrupt())
        t.join(2)
        self.assertEqual(out, ["interrupted"])
        self.assertTrue(proc.killed.is_set())
        self.assertEqual(r.calls[0][0], ["wl-copy", "--", "a long sentence "])
        self.assertIn("Typing interrupted: full text copied to clipboard", r.calls[1][0])

    def test_interrupt_idle_is_noop(self):
        r, p, o = self.make()
        self.assertFalse(o.interrupt())
        self.assertEqual(o.deliver("hi", "auto-type"), "typed")

    def test_interrupt_with_clipboard_failure_is_failed(self):
        proc = FakeProc(block=True)
        r, p, o = self.make({"wl-copy": 1}, proc=proc)
        out = []
        t = threading.Thread(target=lambda: out.append(o.deliver("x", "auto-type")))
        t.start()
        p.started.wait(2)
        o.interrupt()
        t.join(2)
        self.assertEqual(out, ["failed"])

    def test_smart_punctuation_mapped_to_ascii(self):
        r, p, o = self.make()
        self.assertEqual(o.deliver("it’s ‘a’ “b” — c – d…", "auto-type"), "typed")
        self.assertEqual(p.calls[0][0][-1], "it's 'a' \"b\" - c - d... ")

    def test_non_ascii_goes_to_clipboard(self):
        r, p, o = self.make()
        self.assertEqual(o.deliver("café ’", "auto-type"), "clipboard")
        self.assertEqual(p.calls, [])
        self.assertEqual(r.calls[0][0], ["wl-copy", "--", "café ’ "])
        self.assertIn("Copied to clipboard (text has characters ydotool cannot type)",
                      r.calls[1][0])

    def test_clipboard_mode(self):
        r, p, o = self.make()
        self.assertEqual(o.deliver("hi", "clipboard"), "clipboard")
        self.assertEqual(p.calls, [])
        self.assertIn("Copied to clipboard", r.calls[1][0])
        self.assertNotIn("Copied to clipboard (could not type)", r.calls[1][0])

    def test_wlcopy_and_notify_use_devnull_not_capture(self):
        r, p, o = self.make(proc=FakeProc(returncode=1))
        o.deliver("hi", "auto-type")
        for argv, kw in r.calls:
            self.assertNotIn("capture_output", kw, argv)
            self.assertIs(kw["stdout"], subprocess.DEVNULL, argv)
            self.assertIs(kw["stderr"], subprocess.DEVNULL, argv)
            self.assertEqual(kw["timeout"], 10)

    def test_empty(self):
        r, p, o = self.make()
        self.assertEqual(o.deliver("   ", "auto-type"), "empty")
        self.assertEqual(r.calls, [])
        self.assertEqual(p.calls, [])

    def test_dash_text(self):
        r, p, o = self.make()
        o.deliver("-n x", "auto-type")
        self.assertEqual(p.calls[0][0][-2:], ["--", "-n x "])

    def test_both_fail(self):
        r, p, o = self.make({"wl-copy": 1}, proc=FakeProc(returncode=1))
        self.assertEqual(o.deliver("hi", "auto-type"), "failed")

    def test_wlcopy_missing(self):
        r, p, o = self.make({"wl-copy": FileNotFoundError("wl-copy")}, proc=FakeProc(returncode=1))
        self.assertEqual(o.deliver("hi", "auto-type"), "failed")

    def test_notify_error_swallowed(self):
        r, p, o = self.make({"notify-send": FileNotFoundError("x")}, proc=FakeProc(returncode=1))
        self.assertEqual(o.deliver("hi", "auto-type"), "clipboard")

    def test_env_has_socket(self):
        r, p, o = self.make(env={"XDG_RUNTIME_DIR": "/run/user/7"})
        o.deliver("hi", "auto-type")
        self.assertEqual(p.calls[0][1]["env"]["YDOTOOL_SOCKET"], "/run/user/7/.ydotool_socket")

    def test_env_keeps_existing_socket(self):
        r, p, o = self.make(env={"YDOTOOL_SOCKET": "/x/s"})
        o.deliver("hi", "auto-type")
        self.assertEqual(p.calls[0][1]["env"]["YDOTOOL_SOCKET"], "/x/s")

    def test_success_clears_last_error(self):
        r, p, o = self.make(proc=FakeProc(returncode=1))
        o.deliver("a", "auto-type")
        p.behavior = None
        o.deliver("a", "auto-type")
        self.assertIsNone(o.last_error)


if __name__ == "__main__":
    unittest.main()
