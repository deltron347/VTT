import unittest

from vtt.ptt import PTT, START, STOP, CANCEL, RELEASE


class PTTTest(unittest.TestCase):
    def test_short_press_cancels(self):
        p = PTT()
        self.assertEqual(p.press(0.0), START)
        self.assertEqual(p.release(0.1), CANCEL)

    def test_normal_hold_stops(self):
        p = PTT()
        self.assertEqual(p.press(1.0), START)
        self.assertEqual(p.release(2.0), STOP)

    def test_repeat_press_ignored(self):
        p = PTT()
        p.press(0.0)
        self.assertIsNone(p.press(0.1))

    def test_paused(self):
        p = PTT()
        p.paused = True
        self.assertIsNone(p.press(0.0))
        self.assertIsNone(p.release(1.0))

    def test_cap(self):
        p = PTT()
        p.press(0.0)
        self.assertIsNone(p.tick(299.9))
        self.assertEqual(p.tick(300.0), STOP)
        self.assertIsNone(p.tick(300.5))
        self.assertTrue(p.capped)
        self.assertEqual(p.release(301.0), RELEASE)
        self.assertFalse(p.capped)
        self.assertIsNone(p.release(301.5))
        self.assertEqual(p.press(302.0), START)

    def test_capped_false_while_recording(self):
        p = PTT()
        self.assertFalse(p.capped)
        p.press(0.0)
        self.assertFalse(p.capped)

    def test_release_idle(self):
        self.assertIsNone(PTT().release(0.0))

    def test_tick_idle(self):
        self.assertIsNone(PTT().tick(1000.0))


if __name__ == "__main__":
    unittest.main()
