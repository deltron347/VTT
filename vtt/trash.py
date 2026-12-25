"""Move files to the desktop Trash so a delete can be undone."""
import subprocess


def move_to_trash(path, run=subprocess.run) -> bool:
    """True if `gio trash` accepted the file. False means the caller should ask before deleting."""
    try:
        r = run(["gio", "trash", str(path)], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0
