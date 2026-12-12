"""Start/stop beeps. Never raises: dictation must work without PortAudio."""
import numpy as np

_FREQ = {"start": 880.0, "stop": 660.0}
RATE = 16000


def beep(kind: str) -> np.ndarray:
    n = int(RATE * 0.08)
    t = np.arange(n) / RATE
    x = np.sin(2 * np.pi * _FREQ[kind] * t)
    f = int(RATE * 0.01)
    ramp = np.linspace(0.0, 1.0, f)
    x[:f] *= ramp
    x[-f:] *= ramp[::-1]
    return (0.2 * x).astype(np.float32)


def play(kind: str, sd=None) -> None:
    try:
        from vtt import audio
        audio.play(beep(kind), RATE, sd=sd)
    except Exception:
        pass
