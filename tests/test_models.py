import tempfile
import unittest

from vtt import models


class ModelsTest(unittest.TestCase):
    def test_repo_id(self):
        self.assertEqual(models.repo_id("large-v3-turbo"),
                         "mobiuslabsgmbh/faster-whisper-large-v3-turbo")

    def test_repo_id_unknown(self):
        with self.assertRaises(ValueError):
            models.repo_id("nope")

    def test_not_downloaded_in_empty_cache(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(models.is_downloaded("small", cache_dir=d))
            self.assertEqual(models.downloaded(("tiny", "small"), cache_dir=d), [])

    def test_unknown_not_downloaded(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                models.is_downloaded("nope", cache_dir=d)


if __name__ == "__main__":
    unittest.main()
