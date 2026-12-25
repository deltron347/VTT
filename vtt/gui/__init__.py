"""Thin Qt widgets over the controller. No logic lives here that a test would need."""
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
ICONS = REPO / "icons"

STATE_ICON = {"idle": "idle", "recording": "recording", "transcribing": "busy", "error": "error"}


def icon_path(state: str) -> Path:
    return ICONS / f"vtt-{STATE_ICON.get(state, 'idle')}.svg"


MONITOR_HINT = ("Hear yourself in the headphones. Off every time VTT starts, never recorded. "
                "Wired or USB headphones are near real time; Bluetooth adds its own delay (about "
                "0.2 s) that VTT cannot remove.")


def make_monitor_button(controller):
    """A checkable "Monitor" button kept in step with the controller."""
    from PySide6.QtWidgets import QPushButton
    b = QPushButton("Monitor: off")
    b.setCheckable(True)
    b.setToolTip(MONITOR_HINT)

    def show(on: bool) -> None:
        b.blockSignals(True)
        b.setChecked(on)
        b.setText("Monitor: ON" if on else "Monitor: off")
        b.blockSignals(False)
    b.toggled.connect(controller.set_monitor)
    controller.monitor_changed.connect(show)
    return b
