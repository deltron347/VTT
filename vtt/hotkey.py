"""evdev push-to-talk hotkey listener. Never grabs a device."""
import glob
import logging
import os
import selectors
import threading
import time
from typing import Callable, Optional

import evdev
from evdev import ecodes

from vtt.ptt import PTT

log = logging.getLogger(__name__)

POLL_TIMEOUT = 0.1
RESCAN_SECONDS = 3.0


def is_keyboard(caps: dict) -> bool:
    keys = caps.get(ecodes.EV_KEY, [])
    return ecodes.KEY_A in keys and ecodes.KEY_SPACE in keys


def key_code(name: str) -> int:
    code = ecodes.ecodes.get(name) if isinstance(name, str) else None
    if not isinstance(code, int) or not name.startswith("KEY_"):
        raise ValueError(f"unknown key name: {name!r}")
    return code


def _key_name(code: int) -> Optional[str]:
    name = ecodes.KEY.get(code)
    if isinstance(name, (list, tuple)):
        name = next((n for n in name if n.startswith("KEY_")), None)
    if isinstance(name, str) and name.startswith("KEY_"):
        return name
    return None


def permission_problem() -> Optional[str]:
    paths = glob.glob("/dev/input/event*")
    if any(os.access(p, os.R_OK) for p in paths):
        return None
    return ("No input device is readable. Add your user to the 'input' group "
            "(sudo usermod -aG input $USER), then reboot once (or log out, wait 15 seconds, "
            "and log back in).")


class HotkeyListener(threading.Thread):
    def __init__(self, key_name: str, on_action: Callable[[str], None],
                 ptt: PTT, clock=time.monotonic,
                 list_devices=evdev.list_devices,
                 open_device=evdev.InputDevice):
        super().__init__(daemon=True, name="vtt-hotkey")
        self._code = key_code(key_name)
        self._on_action = on_action
        self._ptt = ptt
        self._clock = clock
        self._list_devices = list_devices
        self._open_device = open_device
        self._stop_event = threading.Event()
        self._capture: Optional[Callable[[str], None]] = None
        self._devices = {}  # path -> device
        self._rejected = set()  # paths that are not keyboards: not reopened until they vanish
        self._sel = selectors.DefaultSelector()
        self._capture_lock = threading.Lock()
        self._held_source = None

    def set_key(self, name: str) -> None:
        self._code = key_code(name)

    def capture_next(self, callback: Callable[[str], None]) -> None:
        with self._capture_lock:
            self._capture = callback

    def stop(self) -> None:
        self._stop_event.set()

    def _dispatch(self, action) -> None:
        if action is None:
            return
        try:
            self._on_action(action)
        except Exception:
            log.exception("on_action failed")

    def process_event(self, code: int, value: int, now: float,
                      source=None) -> None:
        with self._capture_lock:
            cb = self._capture
            if cb is not None:
                if value != 1:
                    return
                name = _key_name(code)
                if name is None:
                    return
                self._capture = None
            else:
                name = None
        if cb is not None:
            try:
                cb(name)
            except Exception:
                log.exception("capture callback failed")
            return
        if code != self._code:
            return
        if value == 1:
            action = self._ptt.press(now)
            if action is not None:
                self._held_source = source
            self._dispatch(action)
        elif value == 0:
            self._held_source = None
            self._dispatch(self._ptt.release(now))

    def _scan(self) -> None:
        try:
            paths = list(self._list_devices())
        except Exception:
            log.exception("device listing failed")
            return
        self._rejected &= set(paths)
        for path in paths:
            if path in self._devices or path in self._rejected:
                continue
            try:
                dev = self._open_device(path)
            except OSError:
                continue
            except Exception:
                log.exception("cannot open %s", path)
                continue
            try:
                ok = is_keyboard(dev.capabilities())
                if ok:
                    self._sel.register(dev, selectors.EVENT_READ, path)
                    self._devices[path] = dev
                else:
                    self._rejected.add(path)
            except Exception:
                ok = False
                log.warning("cannot inspect %s", path, exc_info=True)
            if not ok:
                try:
                    dev.close()
                except Exception:
                    pass

    def _drop(self, path: str, now: float) -> None:
        dev = self._devices.pop(path, None)
        if dev is not None:
            try:
                self._sel.unregister(dev)
            except Exception:
                pass
            try:
                dev.close()
            except Exception:
                pass
        if self._held_source == path:
            self._held_source = None
            self._dispatch(self._ptt.release(now))

    def _poll(self) -> None:
        try:
            ready = self._sel.select(POLL_TIMEOUT)
        except (OSError, ValueError):
            for p in list(self._devices):
                self._drop(p, self._clock())
            return
        for key, _ in ready:
            path = key.data
            dev = self._devices.get(path)
            if dev is None:
                continue
            try:
                for ev in dev.read():
                    if ev.type == ecodes.EV_KEY:
                        self.process_event(ev.code, ev.value, self._clock(), path)
            except OSError:
                self._drop(path, self._clock())
            except Exception:
                log.exception("reading %s failed; dropping it", path)
                self._drop(path, self._clock())

    def run(self) -> None:
        last_scan = -RESCAN_SECONDS
        try:
            while not self._stop_event.is_set():
                now = self._clock()
                if now - last_scan >= RESCAN_SECONDS:
                    last_scan = now
                    self._scan()
                self._dispatch(self._ptt.tick(now))
                if not self._devices:
                    self._stop_event.wait(POLL_TIMEOUT)
                    continue
                self._poll()
        finally:
            for p in list(self._devices):
                self._drop(p, self._clock())
            self._sel.close()
