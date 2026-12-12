import tempfile
import unittest
from pathlib import Path

from vtt import history


def rec(model, wer, seconds):
    return {"ts": "t", "model": model, "wer": wer, "seconds": seconds,
            "reference": "a", "transcript": "b"}


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "state" / "history.jsonl"

    def test_missing(self):
        self.assertEqual(history.averages(self.path), {})

    def test_averages_skip_garbage(self):
        history.append(self.path, rec("small", 0.1, 2.0))
        with self.path.open("a") as f:
            f.write("garbage\n{\"model\": 3}\n")
        history.append(self.path, rec("small", 0.3, 4.0))
        history.append(self.path, rec("large-v3-turbo", 0.05, 6.0))
        a = history.averages(self.path)
        self.assertEqual(a["small"]["runs"], 2)
        self.assertAlmostEqual(a["small"]["wer"], 0.2)
        self.assertAlmostEqual(a["small"]["seconds"], 3.0)
        self.assertEqual(a["large-v3-turbo"]["runs"], 1)


if __name__ == "__main__":
    unittest.main()
