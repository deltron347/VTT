"""Optional "VTT Microphone": the processed voice offered to every other app (Bitwig, calls...).

How it works, in plain terms: VTT makes a silent virtual sound card with two ends. VTT plays its
cleaned-up voice into one end (through `pw-cat`), and other apps record from the other end, which
shows up in their microphone list as "VTT Microphone". It exists only while VTT is running with
the option switched on; VTT removes it again on exit (and removes a leftover from a crash on start).

Tested on PipeWire with its PulseAudio layer. A plain "Audio/Source/Virtual" node cannot be fed
from a playback stream, so the classic null-sink + remap-source pair is used.
"""
import logging
import queue
import subprocess
import threading
from typing import Callable, Optional

import numpy as np

log = logging.getLogger(__name__)

SINK = "vtt_mic_feed"
SOURCE = "vtt_mic"
RATE = 48000
HIDDEN_NAMES = (SINK, SOURCE)  # kept out of VTT's own input list so it can never listen to itself


def is_ours(device_name: str) -> bool:
    low = device_name.lower()
    return any(n in low for n in HIDDEN_NAMES) or "vtt microphone" in low


class SharedMic:
    def __init__(self, device: str, chain_factory: Callable, runner=subprocess.run,
                 popen=subprocess.Popen, sd=None, on_level=None):
        self.device = device
        self.chain_factory = chain_factory
        self._run = runner
        self._popen = popen
        self._sd = sd
        self.on_level = on_level
        self.running = False
        self.error: Optional[str] = None
        self._modules: list = []
        self._proc = None
        self._stream = None
        self._queue: "queue.Queue" = queue.Queue(maxsize=64)
        self._writer = None
        self._chain = None

    # ---- pactl ----------------------------------------------------------------------------
    def _pactl(self, *args) -> str:
        r = self._run(["pactl", *args], capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout or "pactl failed").strip())
        return r.stdout.strip()

    def remove_leftovers(self) -> None:
        """Unload modules a crashed VTT left behind."""
        try:
            listing = self._pactl("list", "short", "modules")
        except Exception:
            return
        for line in listing.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and (f"sink_name={SINK}" in line or f"source_name={SOURCE}" in line):
                try:
                    self._pactl("unload-module", parts[0])
                except Exception:
                    pass

    def start(self) -> None:
        if self.running:
            return
        from . import audio
        sd = audio._sd(self._sd)
        self.error = None
        self.remove_leftovers()
        try:
            self._modules.append(self._pactl(
                "load-module", "module-null-sink", f"sink_name={SINK}", "channels=1",
                "channel_map=mono", "sink_properties=device.description=VTT-Microphone-feed"))
            self._modules.append(self._pactl(
                "load-module", "module-remap-source", f"master={SINK}.monitor",
                f"source_name={SOURCE}", "channels=1", "channel_map=mono",
                "source_properties=device.description=VTT-Microphone"))
            self._proc = self._popen(
                ["pw-cat", "--playback", "--target", SINK, "--rate", str(RATE), "--channels", "1",
                 "--format", "f32", "--latency", "20ms", "--raw", "-"],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._chain = self.chain_factory(RATE)
            self._queue = queue.Queue(maxsize=64)
            self._writer = threading.Thread(target=self._write, daemon=True, name="vtt-vmic")
            self._writer.start()
            self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                          device=self.device or None, callback=self._callback)
            self._stream.start()
        except BaseException as e:
            self.error = str(e)
            self.stop()
            raise
        self.running = True

    def _callback(self, indata, frames, time_info, status):
        block = indata[:, 0].copy()
        if self._chain is not None:
            try:
                block = self._chain.process(block)
            except Exception:
                self._chain = None
        if self.on_level is not None:
            try:
                from .audio import levels
                self.on_level(*levels(block))
            except Exception:
                pass
        try:
            self._queue.put_nowait(block.astype("<f4", copy=False).tobytes())
        except queue.Full:  # pw-cat fell behind: drop this block rather than grow without bound
            pass

    def _write(self) -> None:
        proc = self._proc
        try:
            while True:
                data = self._queue.get()
                if data is None:
                    return
                proc.stdin.write(data)
                proc.stdin.flush()
        except Exception as e:
            self.error = f"audio feed stopped: {e}"
            log.warning("%s", self.error)

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            for fn in (stream.stop, stream.close):
                try:
                    fn()
                except Exception:
                    pass
        if self._writer is not None:
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                pass
            self._writer.join(timeout=1.0)
            self._writer = None
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                pass
        for mod in reversed(self._modules):
            try:
                self._pactl("unload-module", mod)
            except Exception:
                pass
        self._modules = []
        self.running = False
