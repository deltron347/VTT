"""VTT entry point: single instance, tray, controller, main window."""
import argparse
import logging
import logging.handlers
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import audio, config, paths, single, sounds
from .controller import Controller
from .engine import Engine, EngineWorker
from .gui import REPO, icon_path
from .output import Output

log = logging.getLogger("vtt")

SMOKE_MS = 500


def setup_logging(state_dir: Path) -> None:
    handlers = [logging.StreamHandler()]
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        handlers.insert(0, logging.handlers.RotatingFileHandler(
            state_dir / "vtt.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


class NullRecorder:
    """Smoke-run recorder: never opens a device."""
    max_seconds = None

    def start(self):
        pass

    def stop(self):
        return np.zeros(0, np.float32)


class Tray(QSystemTrayIcon):
    def __init__(self, controller, window, quit_fn, problem=None):
        super().__init__()
        self.c = controller
        self.window = window
        self.problem = problem
        self.icons = {s: QIcon(str(icon_path(s))) for s in ("idle", "recording", "transcribing", "error")}
        menu = QMenu()
        self.open_action = QAction("Open", menu)
        self.pause_action = QAction("Pause dictation", menu)
        self.pause_action.setCheckable(True)
        self.pause_action.setChecked(controller.cfg.paused)
        self.quit_action = QAction("Quit", menu)
        menu.addAction(self.open_action)
        menu.addAction(self.pause_action)
        menu.addSeparator()
        menu.addAction(self.quit_action)
        self.menu = menu
        self.setContextMenu(menu)
        self.open_action.triggered.connect(window.show_raise)
        self.pause_action.toggled.connect(controller.set_paused)
        self.quit_action.triggered.connect(quit_fn)
        self.activated.connect(self._activated)
        controller.state_changed.connect(self.set_state)
        controller.paused_changed.connect(self._paused)
        controller.config_changed.connect(lambda: self.set_state(controller.state))
        self.set_state(controller.state)

    def _activated(self, reason) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self.window.show_raise()

    def _paused(self, paused: bool) -> None:
        self.pause_action.blockSignals(True)
        self.pause_action.setChecked(paused)
        self.pause_action.blockSignals(False)
        self.set_state(self.c.state)

    def set_state(self, state: str) -> None:
        self.setIcon(self.icons.get(state, self.icons["idle"]))
        tip = f"VTT: {state}"
        if self.c.cfg.paused:
            tip += " (paused)"
        tip += f"\nHold {self.c.cfg.ptt_key} to dictate"
        if state == "error" and self.c.last_message:
            tip += f"\n{self.c.last_message}"
        if self.problem:
            tip += f"\n{self.problem}"
        self.setToolTip(tip)


def build(env, smoke=False):
    """Create controller, window and tray. Returns (controller, window, tray, listener)."""
    from .gui.main_window import MainWindow
    from . import hotkey

    cfg_path = paths.config_dir(env) / "config.toml"
    state = paths.state_dir(env)
    engine = Engine()
    worker = EngineWorker()
    worker.start()
    if smoke:
        def recorder_factory(device, on_level):
            return NullRecorder()
        device_lister = lambda: [audio.DEFAULT_DEVICE]  # noqa: E731
    else:
        def recorder_factory(device, on_level):
            return audio.Recorder(device=device, on_level=on_level)
        device_lister = None
    controller = Controller(
        cfg_path, state, engine, worker, recorder_factory, Output(env=env), sounds.play,
        autostart_exec=str(REPO / "bin" / "vtt"), autostart_dir=paths.autostart_dir(env),
        device_lister=device_lister)
    window = MainWindow(controller)
    problem = hotkey.permission_problem()
    tray = Tray(controller, window, QApplication.quit, problem)

    listener = None
    if not smoke:
        key = controller.cfg.ptt_key
        try:
            hotkey.key_code(key)
        except ValueError:
            log.warning("unknown ptt_key %r; using %s", key, config.Config.ptt_key)
            key = config.Config.ptt_key
        listener = hotkey.HotkeyListener(key, controller.ptt_requested.emit, controller.ptt)
        controller.attach_hotkey(listener)
        listener.start()
        if problem:
            log.warning("hotkey: %s", problem)
            controller.message.emit(problem)
    return controller, window, tray, listener


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = argparse.ArgumentParser(prog="vtt", description="Push-to-talk speech to text")
    parser.add_argument("--tray", action="store_true", help="start hidden in the tray")
    parser.add_argument("--smoke", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    env = dict(os.environ)
    tmp = None
    if args.smoke:
        tmp = tempfile.TemporaryDirectory(prefix="vtt-smoke-")
        env["XDG_CONFIG_HOME"] = str(Path(tmp.name) / "config")
        env["XDG_STATE_HOME"] = str(Path(tmp.name) / "state")
    setup_logging(paths.state_dir(env))

    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName("VTT")
    QGuiApplication.setDesktopFileName("vtt")
    app.setQuitOnLastWindowClosed(False)

    name = f"vtt-smoke-{os.getpid()}" if args.smoke else f"vtt-{os.getuid()}"
    if single.notify_running(name, b"tray" if args.tray else b"show"):
        log.info("VTT is already running; asked it to %s", "stay in the tray" if args.tray else "show")
        return 0
    server = single.claim(name)
    if server is None:
        log.error("could not claim the single-instance socket %s", name)
        return 1

    controller, window, tray, _listener = build(env, smoke=args.smoke)

    def incoming():
        sock = server.nextPendingConnection()
        if sock is None:
            return
        sock.waitForReadyRead(300)
        msg = bytes(sock.readAll())
        sock.deleteLater()
        if msg.strip() == b"show":
            window.show_raise()
    server.newConnection.connect(incoming)

    if QSystemTrayIcon.isSystemTrayAvailable():
        tray.show()
    elif args.tray:
        log.warning("no system tray available; showing the window instead")
        args.tray = False
    if not args.tray:
        window.show()

    if args.smoke:
        for i in range(window.tabs.count()):
            window.tabs.setCurrentIndex(i)
        QTimer.singleShot(SMOKE_MS, app.quit)
    elif not controller.load_configured_if_downloaded():
        controller.message.emit(
            f"Model {controller.cfg.model} is not downloaded: open VTT > Settings")

    if not args.smoke and controller.cfg.voice_share:
        controller.sync_shared_mic()
    log.info("VTT started (model %s, key %s)", controller.cfg.model, controller.cfg.ptt_key)
    code = app.exec()
    window.allow_close = True
    window.shutdown()
    tray.hide()
    controller.shutdown()
    server.close()
    if tmp is not None:
        tmp.cleanup()
    log.info("VTT stopped")
    return code
