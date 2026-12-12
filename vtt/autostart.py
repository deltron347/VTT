"""XDG autostart desktop entry management."""
from pathlib import Path

FILENAME = "vtt.desktop"


def desktop_entry(exec_path: str, tray: bool) -> str:
    exec_line = f"{exec_path} --tray" if tray else exec_path
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=VTT\n"
        "Comment=Push-to-talk speech to text\n"
        "Icon=vtt\n"
        f"Exec={exec_line}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def set_enabled(enabled: bool, exec_path: str, directory: Path) -> None:
    target = directory / FILENAME
    if enabled:
        directory.mkdir(parents=True, exist_ok=True)
        target.write_text(desktop_entry(exec_path, True), encoding="utf-8")
    else:
        target.unlink(missing_ok=True)


def is_enabled(directory: Path) -> bool:
    return (directory / FILENAME).is_file()
