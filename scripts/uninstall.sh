#!/usr/bin/env bash
# VTT uninstaller. Usage: scripts/uninstall.sh [--dry-run] [--no-sudo] [--purge]
#   --purge    also delete ~/.config/vtt and ~/.local/state/vtt (config, logs, history)
set -euo pipefail

DRY=0
NOSUDO=0
PURGE=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --no-sudo) NOSUDO=1 ;;
    --purge) PURGE=1 ;;
    -h|--help) sed -n '2,3p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
if [ "$(id -u)" -eq 0 ]; then echo "Run as your normal user, without sudo; the script calls sudo itself where needed." >&2; exit 1; fi

USER_NAME="${USER:-$(id -un)}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
STATE_HOME="${XDG_STATE_HOME:-$HOME/.local/state}"
UNIT="$CONFIG_HOME/systemd/user/vtt-ydotoold.service"
RULE=/etc/udev/rules.d/80-vtt-uinput.rules
MODLOAD=/etc/modules-load.d/vtt-uinput.conf

ok()   { echo "[ok]   $*"; }
done_() { echo "[done] $*"; }
plan() { echo "[dry]  $*"; }

remove_file() {
  if [ ! -e "$1" ]; then ok "$1 already gone"; return 0; fi
  if [ "$DRY" = 1 ]; then plan "remove $1"; return 0; fi
  rm -f "$1"; done_ "removed $1"
}

run_sudo() {
  local desc="$1" cmd="$2"
  echo "[sudo] $desc"
  echo "       $cmd"
  if [ "$DRY" = 1 ]; then return 0; fi
  if [ "$NOSUDO" = 1 ]; then echo "       (skipped: --no-sudo; run it yourself)"; return 0; fi
  bash -c "$cmd"
}

[ "$DRY" = 1 ] && echo "(dry run: nothing will be changed)"

# user unit
if [ "$DRY" = 1 ]; then
  plan "systemctl --user disable --now vtt-ydotoold.service"
elif command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now vtt-ydotoold.service 2>/dev/null || true
fi
remove_file "$UNIT"
if [ "$DRY" = 1 ]; then
  plan "systemctl --user daemon-reload"
elif command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload 2>/dev/null || true
fi

# desktop entries, icon
remove_file "$DATA_HOME/applications/vtt.desktop"
remove_file "$CONFIG_HOME/autostart/vtt.desktop"
remove_file "$DATA_HOME/icons/hicolor/scalable/apps/vtt.svg"

# udev rule and module-load file
if [ -e "$RULE" ]; then
  run_sudo "remove udev rule" "sudo rm -f '$RULE' && sudo udevadm control --reload-rules"
else
  ok "$RULE already gone"
  [ "$DRY" = 1 ] && echo "       would otherwise run: sudo rm -f '$RULE'"
fi
if [ -e "$MODLOAD" ]; then
  run_sudo "remove uinput boot-load file" "sudo rm -f '$MODLOAD'"
else
  ok "$MODLOAD already gone"
fi

# config and state
if [ "$PURGE" = 1 ]; then
  for d in "$CONFIG_HOME/vtt" "$STATE_HOME/vtt"; do
    if [ ! -e "$d" ]; then ok "$d already gone"
    elif [ "$DRY" = 1 ]; then plan "remove $d"
    else rm -rf "$d"; done_ "removed $d"; fi
  done
else
  echo "[keep] $CONFIG_HOME/vtt and $STATE_HOME/vtt left in place (use --purge to delete)"
fi

echo
echo "Not done automatically:"
echo "  leave the input group:  sudo gpasswd -d $USER_NAME input"
echo "  remove the packages:    sudo apt-get remove ydotool wl-clipboard libportaudio2"
echo "  delete the repo's .venv and the repo folder yourself if you want them gone."
