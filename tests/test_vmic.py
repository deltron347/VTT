import subprocess
import unittest

import numpy as np

from vtt import audio, vmic


class Run:
    def __init__(self, listing=""):
        self.calls, self.listing, self.n = [], listing, 100

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        out = ""
        if cmd[1:4] == ["list", "short", "modules"]:
            out = self.listing
        elif cmd[1] == "load-module":
            self.n += 1
            out = str(self.n)
        return subprocess.CompletedProcess(cmd, 0, out, "")


class Stdin:
    def __init__(self):
        self.data = b""

    def write(self, b):
        self.data += b

    def flush(self):
        pass

    def close(self):
        pass


class Proc:
    def __init__(self, *a, **k):
        self.args, self.stdin, self.ended = a, Stdin(), False

    def terminate(self):
        self.ended = True

    def wait(self, timeout=None):
        pass


class Half:
    def process(self, b):
        return b * 0.5


class SharedMicTest(unittest.TestCase):
    def make(self, listing=""):
        from tests.test_audio import FakeSD
        self.run, self.sd, self.procs = Run(listing), FakeSD(native=48000), []
        def popen(*a, **k):
            p = Proc(*a, **k)
            self.procs.append(p)
            return p
        return vmic.SharedMic("mic", lambda rate: Half(), runner=self.run, popen=popen, sd=self.sd)

    def test_start_feed_stop(self):
        m = self.make()
        m.start()
        loads = [c for c in self.run.calls if c[1] == "load-module"]
        self.assertEqual([c[2] for c in loads], ["module-null-sink", "module-remap-source"])
        self.assertIn("--target", self.procs[0].args[0])
        self.assertEqual(self.sd.streams[0].kw["device"], "mic")
        self.sd.streams[0].kw["callback"](np.full((480, 1), 0.5, np.float32), 480, None, None)
        m.stop()
        self.assertTrue(np.allclose(np.frombuffer(self.procs[0].stdin.data, "<f4"), 0.25))
        self.assertTrue(self.procs[0].ended)
        unloads = [c[2] for c in self.run.calls if c[1] == "unload-module"]
        self.assertEqual(unloads, ["102", "101"])
        self.assertFalse(m.running)

    def test_leftovers_from_a_crash_are_removed_first(self):
        m = self.make("7\tmodule-null-sink\tsink_name=vtt_mic_feed channels=1\n8\tmodule-x\t\n")
        m.start()
        self.assertIn(["pactl", "unload-module", "7"], self.run.calls)
        self.assertNotIn(["pactl", "unload-module", "8"], self.run.calls)
        m.stop()

    def test_failure_cleans_up(self):
        m = self.make()
        self.sd.InputStream = lambda **k: (_ for _ in ()).throw(RuntimeError("no mic"))
        with self.assertRaises(RuntimeError):
            m.start()
        self.assertFalse(m.running)
        self.assertEqual(len([c for c in self.run.calls if c[1] == "unload-module"]), 2)

    def test_own_devices_are_never_listed_as_inputs(self):
        self.assertTrue(vmic.is_ours("vtt_mic"))
        self.assertFalse(vmic.is_ours("alsa_input.pci"))
        from tests.test_audio import FakeSD
        sd = FakeSD(devices=[{"name": "vtt_mic", "max_input_channels": 1, "hostapi": 0},
                             {"name": "real mic", "max_input_channels": 1, "hostapi": 0}])
        sd.apis = ["PulseAudio"]
        labels = [l for _i, l in audio.input_devices(sd)]
        self.assertEqual(labels, [audio.DEFAULT_DEVICE[1], "real mic"])
