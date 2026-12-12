"""Thin Qt widgets over the controller. No logic lives here that a test would need."""
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
ICONS = REPO / "icons"

STATE_ICON = {"idle": "idle", "recording": "recording", "transcribing": "busy", "error": "error"}


def icon_path(state: str) -> Path:
    return ICONS / f"vtt-{STATE_ICON.get(state, 'idle')}.svg"
