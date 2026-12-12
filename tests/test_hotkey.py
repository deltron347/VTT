import os
import types
import unittest

from evdev import ecodes

from vtt.hotkey import HotkeyListener, is_keyboard, key_code
from vtt.ptt import PTT


def make(actions, key="KEY_RIGHTCTRL"):
    return HotkeyListener(key, actions.append, PTT(),
                          list_devices=lambda: [], open_device=lambda p: None)


class HotkeyTest(unittest.TestCase):
    def test_hold_flow_ignores_repeat(self):
        acts = []
        h = make(acts)
        c = ecodes.KEY_RIGHTCTRL
        h.process_event(c, 1, 0.0)
        h.process_event(c, 2, 0.1)
        h.process_event(c, 0, 1.0)
        self.assertEqual(acts, ["start", "stop"])

    def test_release_after_cap_dispatched(self):
        acts = []
        h = HotkeyListener("KEY_RIGHTCTRL", acts.append, PTT(max_seconds=1.0),
                           list_devices=lambda: [], open_device=lambda p: None)
        c = ecodes.KEY_RIGHTCTRL
        h.process_event(c, 1, 0.0)
        h._dispatch(h._ptt.tick(1.0))
        h.process_event(c, 0, 2.0)
        self.assertEqual(acts, ["start", "stop", "release"])

    def test_other_keys_ignored(self):
        acts = []
        h = make(acts)
        h.process_event(ecodes.KEY_A, 1, 0.0)
        h.process_event(ecodes.KEY_A, 0, 1.0)
        self.assertEqual(acts, [])

    def test_capture(self):
        acts, got = [], []
        h = make(acts)
        h.capture_next(got.append)
        h.process_event(ecodes.KEY_F9, 1, 0.0)
        self.assertEqual(got, ["KEY_F9"])
        self.assertEqual(acts, [])
        h.process_event(ecodes.KEY_RIGHTCTRL, 1, 1.0)
        self.assertEqual(acts, ["start"])

    def test_capture_ignores_release(self):
        got = []
        h = make([])
        h.capture_next(got.append)
        h.process_event(ecodes.KEY_F9, 0, 0.0)
        self.assertEqual(got, [])

    def test_set_key(self):
        acts = []
        h = make(acts)
        h.set_key("KEY_F9")
        h.process_event(ecodes.KEY_RIGHTCTRL, 1, 0.0)
        self.assertEqual(acts, [])
        h.process_event(ecodes.KEY_F9, 1, 0.0)
        self.assertEqual(acts, ["start"])
        with self.assertRaises(ValueError):
            h.set_key("KEY_NOPE")

    def test_on_action_exception_swallowed(self):
        def boom(a):
            raise RuntimeError("x")
        h = HotkeyListener("KEY_RIGHTCTRL", boom, PTT(),
                           list_devices=lambda: [], open_device=lambda p: None)
        h.process_event(ecodes.KEY_RIGHTCTRL, 1, 0.0)

    def test_is_keyboard(self):
        ok = {ecodes.EV_KEY: [ecodes.KEY_A, ecodes.KEY_SPACE]}
        self.assertTrue(is_keyboard(ok))
        self.assertFalse(is_keyboard({ecodes.EV_KEY: [ecodes.KEY_A]}))
        self.assertFalse(is_keyboard({ecodes.EV_REL: [0]}))

    def test_key_code(self):
        self.assertEqual(key_code("KEY_A"), ecodes.KEY_A)
        with self.assertRaises(ValueError):
            key_code("KEY_NOPE")

    def test_run_stops_without_devices(self):
        h = make([])
        h.start()
        h.stop()
        h.join(2)
        self.assertFalse(h.is_alive())


class FakeDev:
    def __init__(self, caps_exc=None, events=None, keyboard=True, read_exc=None):
        self.r, self.w = os.pipe()
        os.write(self.w, b"x")
        self.fd = self.r
        self.caps_exc = caps_exc
        self.events = events or []
        self.closed = False
        self.keyboard = keyboard
        self.read_exc = read_exc

    def fileno(self):
        return self.r

    def capabilities(self):
        if self.caps_exc:
            raise self.caps_exc
        if not self.keyboard:
            return {ecodes.EV_KEY: [ecodes.BTN_LEFT]}
        return {ecodes.EV_KEY: [ecodes.KEY_A, ecodes.KEY_SPACE]}

    def read(self):
        if self.read_exc is not None:
            raise self.read_exc
        if self.events:
            return [self.events.pop(0)]
        raise OSError("unplugged")

    def close(self):
        if not self.closed:
            self.closed = True
            os.close(self.r)
            os.close(self.w)


class DeviceHandlingTest(unittest.TestCase):
    def test_failed_capabilities_closes_device(self):
        for exc in (OSError("x"), RuntimeError("y")):
            dev = FakeDev(caps_exc=exc)
            h = HotkeyListener("KEY_RIGHTCTRL", lambda a: None, PTT(),
                               list_devices=lambda: ["p"],
                               open_device=lambda p: dev)
            h._scan()
            self.assertTrue(dev.closed)
            self.assertEqual(h._devices, {})

    def test_unplug_while_held_releases(self):
        ev = types.SimpleNamespace(type=ecodes.EV_KEY,
                                   code=ecodes.KEY_RIGHTCTRL, value=1)
        dev = FakeDev(events=[ev])
        acts = []
        t = [0.0]
        h = HotkeyListener("KEY_RIGHTCTRL", acts.append, PTT(min_hold=0.25),
                           clock=lambda: t[0], list_devices=lambda: ["p"],
                           open_device=lambda p: dev)
        h._scan()
        h._poll()
        self.assertEqual(acts, ["start"])
        t[0] = 1.0
        h._poll()  # read raises OSError -> dropped -> release
        self.assertEqual(acts, ["start", "stop"])
        self.assertTrue(dev.closed)

    def test_unexpected_read_error_drops_device(self):
        ev = types.SimpleNamespace(type=ecodes.EV_KEY,
                                   code=ecodes.KEY_RIGHTCTRL, value=1)
        dev = FakeDev(events=[ev])
        acts = []
        t = [0.0]
        h = HotkeyListener("KEY_RIGHTCTRL", acts.append, PTT(),
                           clock=lambda: t[0], list_devices=lambda: ["p"],
                           open_device=lambda p: dev)
        h._scan()
        h._poll()
        dev.read_exc = RuntimeError("driver bug")
        t[0] = 1.0
        with self.assertLogs("vtt.hotkey", level="ERROR"):
            h._poll()  # must not raise: the listener thread never dies
        self.assertEqual(h._devices, {})
        self.assertTrue(dev.closed)
        self.assertEqual(acts, ["start", "stop"])

    def test_non_keyboard_not_reopened_until_it_disappears(self):
        opened = []
        paths = ["mouse"]

        def open_device(p):
            opened.append(p)
            return FakeDev(keyboard=False)
        h = HotkeyListener("KEY_RIGHTCTRL", lambda a: None, PTT(),
                           list_devices=lambda: list(paths), open_device=open_device)
        h._scan()
        h._scan()
        self.assertEqual(opened, ["mouse"])
        paths.clear()
        h._scan()  # gone: forgotten
        paths.append("mouse")
        h._scan()
        self.assertEqual(opened, ["mouse", "mouse"])

    def test_unplug_short_hold_cancels(self):
        ev = types.SimpleNamespace(type=ecodes.EV_KEY,
                                   code=ecodes.KEY_RIGHTCTRL, value=1)
        dev = FakeDev(events=[ev])
        acts = []
        h = HotkeyListener("KEY_RIGHTCTRL", acts.append, PTT(),
                           clock=lambda: 0.0, list_devices=lambda: ["p"],
                           open_device=lambda p: dev)
        h._scan()
        h._poll()
        h._poll()
        self.assertEqual(acts, ["start", "cancel"])


if __name__ == "__main__":
    unittest.main()
