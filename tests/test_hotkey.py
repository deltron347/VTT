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


if __name__ == "__main__":
    unittest.main()
