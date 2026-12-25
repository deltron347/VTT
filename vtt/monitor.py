"""Live monitoring: hear your own processed voice in the headphones while you talk.

Off every time VTT starts, never saved to a recording, and played only to the system's default
OUTPUT (never to the microphone jack, which is input-only). Delay: the input and output blocks
are small (about 5 ms each) so the software adds roughly 15-25 ms. Bluetooth headphones add
their own delay (often 150-250 ms), which no program can remove; wired or USB headphones are
the way to monitor in real time.
"""
import collections
import logging
import threading

import numpy as np

log = logging.getLogger(__name__)

RATE = 48000
BLOCK = 256          # samples per audio block (5.3 ms)
MAX_QUEUED = 4       # blocks; beyond this the oldest is dropped so delay never builds up


class Monitor:
    def __init__(self, device: str, chain_factory, sd=None):
        self.device = device
        self.chain_factory = chain_factory
        self._sd = sd
        self.running = False
        self._in = self._out = None
        self._q = collections.deque()
        self._lock = threading.Lock()
        self._chain = None

    def _callback_in(self, indata, frames, time_info, status):
        block = indata[:, 0].copy()
        if self._chain is not None:
            try:
                block = self._chain.process(block)
            except Exception:
                self._chain = None
        with self._lock:
            self._q.append(block)
            while len(self._q) > MAX_QUEUED:
                self._q.popleft()

    def _callback_out(self, outdata, frames, time_info, status):
        with self._lock:
            block = self._q.popleft() if self._q else None
        outdata[:] = 0
        if block is not None:
            n = min(frames, len(block))
            outdata[:n, 0] = block[:n]

    def start(self) -> None:
        if self.running:
            return
        from . import audio
        sd = audio._sd(self._sd)
        self._chain = self.chain_factory(RATE) if self.chain_factory else None
        try:
            self._out = sd.OutputStream(samplerate=RATE, channels=1, dtype="float32",
                                        blocksize=BLOCK, latency="low", callback=self._callback_out)
            self._in = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                      blocksize=BLOCK, latency="low", device=self.device or None,
                                      callback=self._callback_in)
            self._out.start()
            self._in.start()
        except BaseException:
            self.stop()
            raise
        self.running = True

    def stop(self) -> None:
        for name in ("_in", "_out"):
            s = getattr(self, name)
            setattr(self, name, None)
            if s is not None:
                for fn in (s.stop, s.close):
                    try:
                        fn()
                    except Exception:
                        pass
        with self._lock:
            self._q.clear()
        self.running = False
