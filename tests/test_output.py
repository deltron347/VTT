import subprocess
import unittest
from types import SimpleNamespace

from vtt.output import CHUNK_CHARS, Output, chunks, ydotool_timeout


class FakeRunner:
    """Fake subprocess.run. behaviors: argv[0] -> returncode, exception, or callable(argv)."""

    def __init__(self, behaviors=None):
        self.calls = []
        self.behaviors = behaviors or {}

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        b = self.behaviors.get(argv[0], 0)
        if callable(b) and not isinstance(b, BaseException):
            b = b(argv)
        if isinstance(b, BaseException):
            raise b
        return SimpleNamespace(returncode=b, stderr=b"err" if b else b"", stdout=b"")


def typed(r):
    return [argv for argv, _ in r.calls if argv[0] == "ydotool"]


def others(r):
    return [argv for argv, _ in r.calls if argv[0] != "ydotool"]


class ChunkTests(unittest.TestCase):
    def test_short_text_one_chunk(self):
        self.assertEqual(chunks("hello world "), ["hello world "])

    def test_splits_after_spaces_at_most_16(self):
        text = "the quick brown fox jumps over the lazy dog "
        parts = chunks(text)
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(len(p) <= CHUNK_CHARS for p in parts))
        self.assertTrue(all(p.endswith(" ") for p in parts), parts)
        self.assertEqual(parts[0], "the quick brown ")

    def test_long_word_hard_split(self):
        text = "x" * 40 + " "
        parts = chunks(text)
        self.assertEqual("".join(parts), text)
        self.assertEqual([len(p) for p in parts], [16, 16, 9])

    def test_empty(self):
        self.assertEqual(chunks(""), [])


class OutputTests(unittest.TestCase):
    def make(self, behaviors=None, env=None):
        r = FakeRunner(behaviors)
        return r, Output(runner=r, env={} if env is None else env)

    def test_typed(self):
        r, o = self.make()
        self.assertEqual(o.deliver("hello world", "auto-type"), "typed")
        self.assertEqual(len(r.calls), 1)
        argv, kw = r.calls[0]
        self.assertEqual(argv, ["ydotool", "type", "--key-delay", "4", "--key-hold", "4",
                                "--", "hello world "])
        self.assertTrue(kw["capture_output"])
        self.assertAlmostEqual(kw["timeout"], ydotool_timeout("hello world "))

    def test_typed_in_chunks(self):
        r, o = self.make()
        text = "the quick brown fox jumps over the lazy dog"
        self.assertEqual(o.deliver(text, "auto-type"), "typed")
        calls = typed(r)
        self.assertGreater(len(calls), 1)
        self.assertEqual("".join(a[-1] for a in calls), text + " ")
        for argv, kw in r.calls:
            self.assertEqual(argv[:-1], ["ydotool", "type", "--key-delay", "4",
                                         "--key-hold", "4", "--"])
            self.assertLessEqual(len(argv[-1]), 16)
            self.assertAlmostEqual(kw["timeout"], 10 + 0.02 * len(argv[-1]))
        self.assertEqual(others(r), [])

    def test_timeout_formula(self):
        self.assertAlmostEqual(ydotool_timeout("x" * 1000), 30.0)
        self.assertAlmostEqual(ydotool_timeout(""), 10.0)

    def test_interrupt_after_first_chunk_copies_remainder(self):
        r = FakeRunner()
        o = Output(runner=r, env={})

        def first_chunk(argv):
            o.interrupt()  # the PTT key goes down while chunk 1 is typed
            return 0
        r.behaviors["ydotool"] = first_chunk
        text = "the quick brown fox jumps over"
        self.assertEqual(o.deliver(text, "auto-type"), "interrupted")
        self.assertEqual(len(typed(r)), 1)  # no further ydotool calls
        self.assertEqual(typed(r)[0][-1], "the quick brown ")
        self.assertEqual(others(r)[0], ["wl-copy", "--", "fox jumps over "])
        self.assertIn("Typing interrupted: the rest was copied to the clipboard", others(r)[1])

    def test_interrupt_never_kills(self):
        r, o = self.make()
        self.assertIsNone(o.interrupt())
        self.assertEqual(r.calls, [])

    def test_interrupt_is_cleared_at_next_deliver(self):
        r, o = self.make()
        o.interrupt()
        self.assertEqual(o.deliver("hi", "auto-type"), "typed")

    def test_interrupt_with_clipboard_failure_is_failed(self):
        r = FakeRunner({"wl-copy": 1})
        o = Output(runner=r, env={})
        r.behaviors["ydotool"] = lambda argv: (o.interrupt(), 0)[1]
        self.assertEqual(o.deliver("the quick brown fox jumps", "auto-type"), "failed")

    def test_failed_chunk_copies_remainder(self):
        n = [0]

        def second_fails(argv):
            n[0] += 1
            return 0 if n[0] == 1 else 1
        r, o = self.make({"ydotool": second_fails})
        self.assertEqual(o.deliver("the quick brown fox jumps over", "auto-type"), "clipboard")
        self.assertEqual(len(typed(r)), 2)
        self.assertEqual(others(r)[0], ["wl-copy", "--", "fox jumps over "])
        self.assertIn("Copied to clipboard (could not type)", others(r)[1])
        self.assertEqual(o.last_error, "err")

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
        self.assertIn("timed out", o.last_error)

    def test_smart_punctuation_mapped_to_ascii(self):
        r, o = self.make()
        self.assertEqual(o.deliver("it’s ‘a’ “b” — c – d…", "auto-type"), "typed")
        self.assertEqual("".join(a[-1] for a in typed(r)), "it's 'a' \"b\" - c - d... ")

    def test_non_ascii_goes_to_clipboard(self):
        r, o = self.make()
        self.assertEqual(o.deliver("café ’", "auto-type"), "clipboard")
        self.assertEqual(typed(r), [])
        self.assertEqual(r.calls[0][0], ["wl-copy", "--", "café ’ "])
        self.assertIn("Copied to clipboard (text has characters ydotool cannot type)",
                      r.calls[1][0])

    def test_clipboard_mode(self):
        r, o = self.make()
        self.assertEqual(o.deliver("hi", "clipboard"), "clipboard")
        self.assertEqual(typed(r), [])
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
        self.assertEqual(r.calls[0][1]["env"]["YDOTOOL_SOCKET"], "/run/user/7/vtt-ydotool.sock")

    def test_env_overrides_stray_socket(self):
        # A YDOTOOL_SOCKET left by another ydotoold must not divert VTT from its own daemon.
        r, o = self.make(env={"YDOTOOL_SOCKET": "/x/s", "XDG_RUNTIME_DIR": "/run/user/7"})
        o.deliver("hi", "auto-type")
        self.assertEqual(r.calls[0][1]["env"]["YDOTOOL_SOCKET"], "/run/user/7/vtt-ydotool.sock")

    def test_success_clears_last_error(self):
        r, o = self.make({"ydotool": 1})
        o.deliver("a", "auto-type")
        r.behaviors["ydotool"] = 0
        o.deliver("a", "auto-type")
        self.assertIsNone(o.last_error)


if __name__ == "__main__":
    unittest.main()
