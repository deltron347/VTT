"""RNNoise: a small neural network that removes steady background noise from speech.

RNNoise is an open-source library from Xiph.org (the same one OBS, Mumble and PipeWire's
noise-suppression filter use). It only works on 48 kHz mono audio in 10 ms frames (480 samples),
so Denoiser buffers whatever block size the sound card delivers and hands back the same number
of samples, delayed by one frame (10 ms).

The library is found in this order: the system one (apt `librnnoise0`), then the copy that ships
inside the `pyrnnoise` pip package (installed with --no-deps by scripts/install.sh, so none of its
other requirements are needed). If neither exists, `available()` is False and VTT simply offers no
noise-suppression control.
"""
import ctypes
import ctypes.util
import importlib.util
import os
from typing import Optional

import numpy as np

RATE = 48000
FRAME = 480
_SCALE = 32768.0  # RNNoise wants floats on the 16-bit scale

_lib = None
_lib_path: Optional[str] = None
_lib_tried = False


def find_library() -> Optional[str]:
    """Path (or soname) of a usable librnnoise, or None."""
    found = ctypes.util.find_library("rnnoise")
    if found:
        return found
    try:
        spec = importlib.util.find_spec("pyrnnoise")  # locate only: never import its heavy deps
    except (ImportError, ValueError):
        spec = None
    for base in (spec.submodule_search_locations or []) if spec else []:
        candidate = os.path.join(base, "librnnoise.so")
        if os.path.exists(candidate):
            return candidate
    return None


def _load(path: Optional[str] = None):
    global _lib, _lib_path, _lib_tried
    if path is None and _lib_tried:
        return _lib
    target = path or find_library()
    lib = None
    if target:
        try:
            lib = ctypes.CDLL(target)
            lib.rnnoise_create.argtypes = [ctypes.c_void_p]
            lib.rnnoise_create.restype = ctypes.c_void_p
            lib.rnnoise_destroy.argtypes = [ctypes.c_void_p]
            lib.rnnoise_get_frame_size.restype = ctypes.c_int
            lib.rnnoise_process_frame.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_float),
                                                  ctypes.POINTER(ctypes.c_float)]
            lib.rnnoise_process_frame.restype = ctypes.c_float
            if lib.rnnoise_get_frame_size() != FRAME:
                lib = None
        except (OSError, AttributeError):
            lib = None
    if path is None:
        _lib, _lib_path, _lib_tried = lib, (target if lib else None), True
    return lib


def available() -> bool:
    return _load() is not None


class Denoiser:
    """Streaming RNNoise. `strength` 0..1 blends the cleaned signal with the original."""

    def __init__(self, strength: float = 1.0, lib=None):
        self._lib = lib or _load()
        if self._lib is None:
            raise RuntimeError("RNNoise is not installed")
        self._state = self._lib.rnnoise_create(None)
        self.strength = float(min(1.0, max(0.0, strength)))
        self._pending = np.zeros(0, np.float32)           # input not yet a whole frame
        self._wet = np.zeros(FRAME, np.float32)           # cleaned output, primed with 1 frame of delay
        self._dry = np.zeros(FRAME, np.float32)           # the original, delayed the same amount
        self.speech_prob = 0.0                            # RNNoise's own voice-activity estimate

    def process(self, block) -> np.ndarray:
        x = np.asarray(block, dtype=np.float32)
        n = len(x)
        self._dry = np.concatenate([self._dry, x])
        self._pending = np.concatenate([self._pending, x])
        whole = len(self._pending) // FRAME
        if whole:
            frames = np.ascontiguousarray(self._pending[:whole * FRAME] * _SCALE, dtype=np.float32)
            self._pending = self._pending[whole * FRAME:]
            ptr = ctypes.POINTER(ctypes.c_float)
            for i in range(whole):
                chunk = frames[i * FRAME:(i + 1) * FRAME]
                p = chunk.ctypes.data_as(ptr)
                self.speech_prob = float(self._lib.rnnoise_process_frame(self._state, p, p))
            self._wet = np.concatenate([self._wet, frames / _SCALE])
        wet, self._wet = self._wet[:n], self._wet[n:]
        dry, self._dry = self._dry[:n], self._dry[n:]
        if len(wet) < n:  # cannot happen with the priming frame; keep the length contract anyway
            wet = np.pad(wet, (0, n - len(wet)))
        return (self.strength * wet + (1.0 - self.strength) * dry).astype(np.float32, copy=False)

    def close(self) -> None:
        if self._state:
            self._lib.rnnoise_destroy(self._state)
            self._state = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
