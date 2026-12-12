"""System readiness checks shown in the GUI."""
import grp
import importlib
import os
import shutil
from collections import namedtuple

from . import paths

Check = namedtuple("Check", "name ok detail fix")

LOGOUT = " Then reboot once (or log out, wait 15 seconds, and log back in)."
FIX = "Run scripts/install.sh." + LOGOUT


def _input_gid():
    try:
        return grp.getgrnam("input").gr_gid
    except KeyError:
        return None


def check(env=os.environ, which=shutil.which, access=os.access, groups=os.getgroups,
          importer=importlib.import_module, exists=os.path.exists):
    out = []
    p = which("ydotool")
    out.append(Check("ydotool installed", bool(p), p or "not found", FIX))
    sock = paths.ydotool_socket(env)
    ok = bool(exists(sock))
    out.append(Check("ydotoold socket", ok, sock if ok else f"{sock} missing", FIX))
    ok = bool(access("/dev/uinput", os.W_OK))
    out.append(Check("/dev/uinput writable", ok, "writable" if ok else "not writable", FIX))
    gid = _input_gid()
    ok = gid is not None and gid in groups()
    out.append(Check("input group", ok, "member" if ok else "not a member of 'input'", FIX))
    p = which("wl-copy")
    out.append(Check("wl-copy installed", bool(p), p or "not found", FIX))
    try:
        importer("sounddevice")
        out.append(Check("PortAudio", True, "available", FIX))
    except (OSError, ImportError) as e:
        out.append(Check("PortAudio", False, str(e), FIX))
    return out
