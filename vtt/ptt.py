"""Pure push-to-talk state machine."""

START = "start"
STOP = "stop"
CANCEL = "cancel"
RELEASE = "release"  # key released after a length-capped STOP

_IDLE, _RECORDING, _CAPPED = "idle", "recording", "capped"


class PTT:
    def __init__(self, min_hold: float = 0.25, max_seconds: float = 300.0):
        self.min_hold = min_hold
        self.max_seconds = max_seconds
        self.paused = False
        self._state = _IDLE
        self._t0 = 0.0

    @property
    def capped(self) -> bool:
        """True after the length cap stopped a take while the key is still held."""
        return self._state == _CAPPED

    def press(self, t: float):
        if self._state != _IDLE or self.paused:
            return None
        self._state = _RECORDING
        self._t0 = t
        return START

    def release(self, t: float):
        if self._state == _CAPPED:
            self._state = _IDLE
            return RELEASE
        if self._state != _RECORDING:
            return None
        self._state = _IDLE
        return CANCEL if t - self._t0 < self.min_hold else STOP

    def tick(self, t: float):
        if self._state == _RECORDING and t - self._t0 >= self.max_seconds:
            self._state = _CAPPED
            return STOP
        return None
