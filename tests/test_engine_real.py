import os
import unittest

import numpy as np

from vtt.engine import Engine, Result, default_factory


@unittest.skipUnless(os.environ.get("VTT_REAL_MODEL") == "1", "set VTT_REAL_MODEL=1")
class RealModelTest(unittest.TestCase):
    def test_silence(self):
        e = Engine(default_factory)
        r = e.transcribe(np.zeros(16000, dtype=np.float32), "small")
        self.assertIsInstance(r, Result)
        self.assertEqual(r.model, "small")


if __name__ == "__main__":
    unittest.main()
