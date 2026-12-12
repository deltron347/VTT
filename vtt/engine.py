"""Warm faster-whisper engine plus a FIFO worker thread."""
import queue
import threading
import time
from collections import namedtuple
from typing import Callable

from . import models
from .models import ModelMissing

__all__ = ["Engine", "EngineWorker", "ModelMissing", "Result", "default_factory"]

Result = namedtuple("Result", "text seconds model")

MIN_SAMPLES = 1600


def default_factory(name):
    from . import config
    if name not in config.MODELS:
        raise ValueError(f"unknown model: {name}")
    if not models.is_downloaded(name):
        raise ModelMissing(name)
    from faster_whisper import WhisperModel
    return WhisperModel(name, device="cpu", compute_type="int8", local_files_only=True)


class Engine:
    def __init__(self, factory=default_factory, language="en"):
        self._factory = factory
        self.language = language
        self.loaded_name = None
        self._model = None
        self._lock = threading.Lock()

    def set_language(self, language):
        self.language = language

    def _load(self, name):
        if self.loaded_name == name:
            return
        self._model = self._factory(name)
        self.loaded_name = name

    def load(self, name):
        with self._lock:
            self._load(name)

    def transcribe(self, audio, model=None):
        with self._lock:
            if model is not None:
                self._load(model)
            if self.loaded_name is None:
                raise RuntimeError("no model loaded")
            name = self.loaded_name
            if len(audio) < MIN_SAMPLES:
                return Result("", 0.0, name)
            start = time.perf_counter()
            segments, _info = self._model.transcribe(
                audio, language=self.language, beam_size=5, vad_filter=True)
            text = " ".join(s.text.strip() for s in segments)
            seconds = time.perf_counter() - start
            return Result(text.strip(), seconds, name)


_STOP = object()


class EngineWorker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="engine-worker")
        self._q = queue.Queue()

    def submit(self, fn: Callable[[], object], done: Callable[[object], None]):
        self._q.put((fn, done))

    def run(self):
        while True:
            item = self._q.get()
            if item is _STOP:
                return
            fn, done = item
            try:
                result = fn()
            except Exception as exc:
                result = exc
            try:
                done(result)
            except Exception:
                pass

    def stop(self):
        self._q.put(_STOP)
        if self.is_alive():
            self.join(timeout=5)
