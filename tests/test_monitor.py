import unittest

import numpy as np

from vtt import monitor
from tests.test_audio import FakeSD


class FakeIO:
    def __init__(self, **kw):
        self.kw = kw
        self.running = False

    def start(self): self.running = True
    def stop(self): self.running = False
    def close(self): pass


class Sd(FakeSD):
    def OutputStream(self, **kw):
        self.out = FakeIO(**kw)
        return self.out

    def InputStream(self, **kw):
        self.inp = FakeIO(**kw)
        return self.inp


class Dbl:
    def process(self, b): return b * 2


class MonitorTest(unittest.TestCase):
    def test_small_blocks_processed_and_played_never_recorded(self):
        sd = Sd()
        m = monitor.Monitor("mic", lambda r: Dbl(), sd=sd)
        m.start()
        self.assertEqual(sd.inp.kw["blocksize"], monitor.BLOCK)
        self.assertEqual(sd.inp.kw["device"], "mic")
        self.assertNotIn("device", sd.out.kw)  # the system's default OUTPUT, never the mic jack
        sd.inp.kw["callback"](np.full((256, 1), 0.1, np.float32), 256, None, None)
        out = np.ones((256, 1), np.float32)
        sd.out.kw["callback"](out, 256, None, None)
        self.assertTrue(np.allclose(out, 0.2))
        silent = np.ones((256, 1), np.float32)
        sd.out.kw["callback"](silent, 256, None, None)
        self.assertTrue(np.allclose(silent, 0.0))
        m.stop()
        self.assertFalse(m.running)

    def test_delay_cannot_build_up(self):
        sd = Sd()
        m = monitor.Monitor("", None, sd=sd)
        m.start()
        for _ in range(50):
            sd.inp.kw["callback"](np.zeros((256, 1), np.float32), 256, None, None)
        self.assertLessEqual(len(m._q), monitor.MAX_QUEUED)
