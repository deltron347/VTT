#!/usr/bin/env bash
# VTT installer. Idempotent: every step checks first.
# Usage: scripts/install.sh [--dry-run] [--no-sudo]
#   --dry-run  print every action (including sudo commands), change nothing
#   --no-sudo  skip the sudo steps and print them instead
set -euo pipefail

DRY=0
NOSUDO=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --no-sudo) NOSUDO=1 ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
if [ "$(id -u)" -eq 0 ]; then echo "Run as your normal user, without sudo; the script calls sudo itself where needed." >&2; exit 1; fi

REPO="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
USER_NAME="${USER:-$(id -un)}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
PKGS=(ydotool wl-clipboard libportaudio2 python3-venv python3-dev build-essential)
RULE_SRC="$REPO/packaging/80-vtt-uinput.rules"
RULE_DST=/etc/udev/rules.d/80-vtt-uinput.rules
MODLOAD=/etc/modules-load.d/vtt-uinput.conf
UNIT_SRC="$REPO/packaging/vtt-ydotoold.service"
UNIT_DST="$CONFIG_HOME/systemd/user/vtt-ydotoold.service"
ICON_SRC="$REPO/icons/vtt.svg"
ICON_DST="$DATA_HOME/icons/hicolor/scalable/apps/vtt.svg"
APP_DST="$DATA_HOME/applications/vtt.desktop"
AUTO_DST="$CONFIG_HOME/autostart/vtt.desktop"

ok()   { echo "[ok]   $*"; }
done_() { echo "[done] $*"; }
warn() { echo "[warn] $*" >&2; }
plan() { echo "[dry]  $*"; }

# run_user "description" cmd...   : a step that needs no sudo
run_user() {
  local desc="$1"; shift
  if [ "$DRY" = 1 ]; then plan "$desc: $*"; return 0; fi
  "$@"
}

# run_sudo "description" "command string": print the exact command first
run_sudo() {
  local desc="$1" cmd="$2"
  echo "[sudo] $desc"
  echo "       $cmd"
  if [ "$DRY" = 1 ]; then return 0; fi
  if [ "$NOSUDO" = 1 ]; then echo "       (skipped: --no-sudo; run it yourself)"; return 0; fi
  bash -c "$cmd"
}

# install_file src dst : copy if content differs
install_file() {
  local src="$1" dst="$2"
  if [ -f "$dst" ] && cmp -s "$src" "$dst"; then ok "$dst up to date"; return 0; fi
  if [ "$DRY" = 1 ]; then plan "install $src -> $dst"; return 0; fi
  mkdir -p "$(dirname "$dst")"
  cp "$src" "$dst"
  done_ "installed $dst"
}

# render_desktop dst exec : write the desktop entry if content differs
render_desktop() {
  local dst="$1" exec_line="$2" extra="${3:-}"
  local content
  content="$(sed "s|@EXEC@|$exec_line|" "$REPO/packaging/vtt.desktop.in")"
  [ -n "$extra" ] && content="$content"$'\n'"$extra"
  if [ -f "$dst" ] && [ "$(cat "$dst")" = "$content" ]; then ok "$dst up to date"; return 0; fi
  if [ "$DRY" = 1 ]; then plan "write $dst (Exec=$exec_line)"; return 0; fi
  mkdir -p "$(dirname "$dst")"
  printf '%s\n' "$content" > "$dst"
  done_ "wrote $dst"
}

echo "VTT install from $REPO"
[ "$DRY" = 1 ] && echo "(dry run: nothing will be changed)"
[ "$NOSUDO" = 1 ] && echo "(--no-sudo: sudo steps are printed, not run)"

# 1. apt packages
missing=()
for p in "${PKGS[@]}"; do
  dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p")
done
APT_CMD="sudo apt-get install -y ${PKGS[*]}"
if [ "${#missing[@]}" -eq 0 ]; then
  ok "apt packages present (${PKGS[*]})"
  [ "$DRY" = 1 ] && echo "       would otherwise run: $APT_CMD"
else
  run_sudo "install missing packages (${missing[*]})" "$APT_CMD"
fi

# 2. udev rule, uinput module
rule_changed=0
if [ -f "$RULE_DST" ] && cmp -s "$RULE_SRC" "$RULE_DST"; then
  ok "$RULE_DST up to date"
else
  rule_changed=1
  run_sudo "install udev rule" "sudo install -m 644 '$RULE_SRC' '$RULE_DST'"
  run_sudo "reload udev" "sudo udevadm control --reload-rules && sudo udevadm trigger --name-match=uinput"
fi
if [ -f "$MODLOAD" ] && grep -qx uinput "$MODLOAD"; then
  ok "uinput loads at boot"
else
  run_sudo "load uinput at boot" "echo uinput | sudo tee '$MODLOAD' >/dev/null"
fi
if [ -e /dev/uinput ] && [ "$rule_changed" = 0 ]; then
  ok "/dev/uinput present"
else
  run_sudo "load uinput now" "sudo modprobe uinput"
fi

# 3. input group
if id -nG "$USER_NAME" | tr ' ' '\n' | grep -qx input; then
  ok "$USER_NAME is in the input group"
else
  run_sudo "add $USER_NAME to the input group" "sudo usermod -aG input '$USER_NAME'"
fi

# 4. ydotoold user unit
install_file "$UNIT_SRC" "$UNIT_DST"
if [ "$DRY" = 1 ]; then
  plan "systemctl --user daemon-reload && systemctl --user enable --now vtt-ydotoold.service"
elif command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload || warn "daemon-reload failed"
  if systemctl --user enable --now vtt-ydotoold.service; then
    done_ "vtt-ydotoold.service enabled and started"
  else
    warn "vtt-ydotoold could not start yet (needs the input group: reboot once, then it starts by itself)"
  fi
else
  warn "systemctl not found; start ydotoold yourself"
fi

# 5. venv + dependencies
if [ -x "$REPO/.venv/bin/python" ]; then
  ok "venv exists"
else
  run_user "create venv" python3 -m venv "$REPO/.venv"
fi
if [ "$DRY" = 1 ]; then
  plan "$REPO/.venv/bin/pip install -r $REPO/requirements.txt"
  plan "$REPO/.venv/bin/pip install --no-deps pyrnnoise   # only for its bundled RNNoise library"
else
  "$REPO/.venv/bin/pip" install --quiet -r "$REPO/requirements.txt"
  done_ "python dependencies installed"
  # Noise cleanup (RNNoise). pyrnnoise ships the compiled library; its own dependencies are not
  # needed, so it is installed without them. Optional: VTT works without it, minus noise cleanup.
  if "$REPO/.venv/bin/pip" install --quiet --no-deps pyrnnoise; then
    done_ "noise cleanup library installed"
  else
    warn "could not install pyrnnoise: VTT works, but the noise cleanup control stays off"
  fi
fi

# 6. icon and desktop entries
if [ -f "$ICON_SRC" ]; then
  install_file "$ICON_SRC" "$ICON_DST"
else
  warn "icons/vtt.svg not found; skipping the hicolor icon"
fi
render_desktop "$APP_DST" "$REPO/bin/vtt"
render_desktop "$AUTO_DST" "$REPO/bin/vtt --tray" "X-GNOME-Autostart-enabled=true"
if [ "$DRY" = 1 ]; then
  plan "update-desktop-database / gtk-update-icon-cache (if installed)"
else
  command -v update-desktop-database >/dev/null && update-desktop-database "$DATA_HOME/applications" 2>/dev/null || true
  command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$DATA_HOME/icons/hicolor" 2>/dev/null || true
fi

echo
echo "Install finished. Reboot once (or log out, wait 15 seconds, and log back in) so the new input group applies to your session and to the ydotoold service."
