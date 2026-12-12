import threading
import unittest

import numpy as np

from vtt import models
from vtt.engine import Engine, EngineWorker, ModelMissing, Result, default_factory


class Seg:
    def __init__(self, text):
        self.text = text


class FakeModel:
    def __init__(self, name, texts=(" Hello", " world. ")):
        self.name = name
        self.texts = texts
        self.calls = []

    def transcribe(self, audio, **kw):
        self.calls.append(kw)
        return (Seg(t) for t in self.texts), object()


class Factory:
    def __init__(self):
        self.names = []
        self.models = {}

    def __call__(self, name):
        self.names.append(name)
        self.models[name] = FakeModel(name)
        return self.models[name]


AUDIO = np.zeros(16000, dtype=np.float32)


class EngineTest(unittest.TestCase):
    def test_load_twice_calls_factory_once(self):
        f = Factory()
        e = Engine(f)
        e.load("small")
        e.load("small")
        self.assertEqual(f.names, ["small"])
        self.assertEqual(e.loaded_name, "small")

    def test_transcribe_kwargs_and_text(self):
        f = Factory()
        e = Engine(f)
        e.load("small")
        r = e.transcribe(AUDIO)
        self.assertEqual(r.text, "Hello world.")
        self.assertEqual(r.model, "small")
        self.assertGreaterEqual(r.seconds, 0.0)
        self.assertEqual(f.models["small"].calls,
                         [dict(language="en", beam_size=5, vad_filter=True)])

    def test_set_language(self):
        f = Factory()
        e = Engine(f)
        e.set_language("de")
        e.transcribe(AUDIO, "small")
        self.assertEqual(f.models["small"].calls[0]["language"], "de")

    def test_short_audio_skips_model(self):
        f = Factory()
        e = Engine(f)
        e.load("small")
        r = e.transcribe(np.zeros(1599, dtype=np.float32))
        self.assertEqual(r, Result("", 0.0, "small"))
        self.assertEqual(f.models["small"].calls, [])

    def test_different_model_loads_it(self):
        f = Factory()
        e = Engine(f)
        e.load("small")
        r = e.transcribe(AUDIO, "base")
        self.assertEqual(r.model, "base")
        self.assertEqual(e.loaded_name, "base")
        self.assertEqual(f.names, ["small", "base"])

    def test_no_model_loaded_raises(self):
        with self.assertRaises(RuntimeError):
            Engine(Factory()).transcribe(AUDIO)

    def test_model_missing_propagates(self):
        def factory(name):
            raise ModelMissing(name)
        e = Engine(factory)
        with self.assertRaises(ModelMissing):
            e.load("small")
        self.assertIsNone(e.loaded_name)

    def test_default_factory_missing_and_unknown(self):
        orig = models.is_downloaded
        models.is_downloaded = lambda name, cache_dir=None: False
        try:
            with self.assertRaises(ModelMissing):
                default_factory("small")
        finally:
            models.is_downloaded = orig
        with self.assertRaises(ValueError):
            default_factory("nope")


class WorkerTest(unittest.TestCase):
    def test_fifo_and_exceptions(self):
        w = EngineWorker()
        w.start()
        out = []
        done_evt = threading.Event()
        threads = set()

        def done(r):
            out.append(r)
            threads.add(threading.current_thread())
            if len(out) == 3:
                done_evt.set()

        def boom():
            raise ValueError("x")

        w.submit(lambda: 1, done)
        w.submit(boom, done)
        w.submit(lambda: 3, done)
        self.assertTrue(done_evt.wait(5))
        w.stop()
        self.assertEqual(out[0], 1)
        self.assertIsInstance(out[1], ValueError)
        self.assertEqual(out[2], 3)
        self.assertEqual(threads, {w})
        self.assertFalse(w.is_alive())


if __name__ == "__main__":
    unittest.main()
