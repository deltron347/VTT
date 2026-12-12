import subprocess
import unittest
from types import SimpleNamespace

from vtt.output import Output


class FakeRunner:
    def __init__(self, behaviors=None):
        self.calls = []
        self.behaviors = behaviors or {}

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        b = self.behaviors.get(argv[0], 0)
        if isinstance(b, BaseException):
            raise b
        return SimpleNamespace(returncode=b, stderr=b"err" if b else b"", stdout=b"")


def names(r):
    return [c[0][0] for c in r.calls]


class OutputTests(unittest.TestCase):
    def make(self, behaviors=None, env=None):
        r = FakeRunner(behaviors)
        return r, Output(runner=r, env={} if env is None else env)

    def test_typed(self):
        r, o = self.make()
        self.assertEqual(o.deliver("hello world", "auto-type"), "typed")
        self.assertEqual(len(r.calls), 1)
        self.assertEqual(r.calls[0][0],
                         ["ydotool", "type", "--key-delay", "3", "--", "hello world "])
        self.assertEqual(r.calls[0][1]["timeout"], 30)
        self.assertTrue(r.calls[0][1]["capture_output"])

    def test_nonzero_falls_back(self):
        r, o = self.make({"ydotool": 1})
        self.assertEqual(o.deliver("hello", "auto-type"), "clipboard")
        self.assertEqual(r.calls[1][0], ["wl-copy", "--", "hello "])
        self.assertEqual(r.calls[2][0][0], "notify-send")
        self.assertIn("Copied to clipboard (could not type)", r.calls[2][0])
        self.assertEqual(o.last_error, "err")

    def test_missing_ydotool(self):
        r, o = self.make({"ydotool": FileNotFoundError("ydotool")})
        self.assertEqual(o.deliver("hi", "auto-type"), "clipboard")
        self.assertIn("ydotool", o.last_error)

    def test_timeout(self):
        r, o = self.make({"ydotool": subprocess.TimeoutExpired("ydotool", 30)})
        self.assertEqual(o.deliver("hi", "auto-type"), "clipboard")

    def test_clipboard_mode(self):
        r, o = self.make()
        self.assertEqual(o.deliver("hi", "clipboard"), "clipboard")
        self.assertNotIn("ydotool", names(r))
        self.assertIn("Copied to clipboard", r.calls[1][0])
        self.assertNotIn("Copied to clipboard (could not type)", r.calls[1][0])

    def test_wlcopy_and_notify_use_devnull_not_capture(self):
        r, o = self.make({"ydotool": 1})
        o.deliver("hi", "auto-type")
        for argv, kw in r.calls[1:]:
            self.assertNotIn("capture_output", kw, argv)
            self.assertIs(kw["stdout"], subprocess.DEVNULL, argv)
            self.assertIs(kw["stderr"], subprocess.DEVNULL, argv)
            self.assertEqual(kw["timeout"], 10)

    def test_empty(self):
        r, o = self.make()
        self.assertEqual(o.deliver("   ", "auto-type"), "empty")
        self.assertEqual(r.calls, [])

    def test_dash_text(self):
        r, o = self.make()
        o.deliver("-n x", "auto-type")
        self.assertEqual(r.calls[0][0][-2:], ["--", "-n x "])

    def test_both_fail(self):
        r, o = self.make({"ydotool": 1, "wl-copy": 1})
        self.assertEqual(o.deliver("hi", "auto-type"), "failed")

    def test_wlcopy_missing(self):
        r, o = self.make({"ydotool": 1, "wl-copy": FileNotFoundError("wl-copy")})
        self.assertEqual(o.deliver("hi", "auto-type"), "failed")

    def test_notify_error_swallowed(self):
        r, o = self.make({"ydotool": 1, "notify-send": FileNotFoundError("x")})
        self.assertEqual(o.deliver("hi", "auto-type"), "clipboard")

    def test_env_has_socket(self):
        r, o = self.make(env={"XDG_RUNTIME_DIR": "/run/user/7"})
        o.deliver("hi", "auto-type")
        self.assertEqual(r.calls[0][1]["env"]["YDOTOOL_SOCKET"], "/run/user/7/.ydotool_socket")

    def test_env_keeps_existing_socket(self):
        r, o = self.make(env={"YDOTOOL_SOCKET": "/x/s"})
        o.deliver("hi", "auto-type")
        self.assertEqual(r.calls[0][1]["env"]["YDOTOOL_SOCKET"], "/x/s")

    def test_success_clears_last_error(self):
        r, o = self.make({"ydotool": 1})
        o.deliver("a", "auto-type")
        r.behaviors["ydotool"] = 0
        o.deliver("a", "auto-type")
        self.assertIsNone(o.last_error)


if __name__ == "__main__":
    unittest.main()
