# VTT — push-to-talk speech-to-text for KDE Plasma (Wayland)

Status: decided by the owner 2026-12-12 (brainstorming done; decisions final).

## Goal
A standalone tray app for Kubuntu 26.04 (KDE Plasma, Wayland): hold a key, speak, release, and the
spoken text is typed into whatever text field has focus. Fully local (faster-whisper on CPU).
Public repo `deltron347/VTT`. No dependency on other projects.

## Stack
Python 3 (3.14 on the owner's machine) in its own venv at `.venv/`. PySide6 (GUI, QSystemTrayIcon),
faster-whisper (CPU, `compute_type="int8"`), sounddevice (PortAudio over PipeWire), python-evdev
(push-to-talk), ydotool (text injection), wl-copy (clipboard fallback), notify-send (notifications).

## Architecture (one process, single instance)
- **Single instance:** QLocalServer named `vtt-<uid>`. A second launch sends `show` (or nothing
  with `--tray`) to the first and exits.
- **Tray:** starts in the tray at login (autostart entry runs `vtt --tray`). Left-click opens/raises
  the main window. Menu: Open, Pause dictation (checkable), Quit. Icon states: idle, recording (red),
  transcribing (busy), error.
- **Engine thread:** loads the selected model once and keeps it warm; requests go through a queue.
  `language="en"`, `beam_size=5`, `vad_filter=True`, `compute_type="int8"`, `device="cpu"`,
  `local_files_only=True` after the first download. Audio stays in memory (float32 numpy, 16 kHz
  mono); no temp files.
- **Hotkey thread:** evdev on every device that reports `EV_KEY` with letter keys (keyboards).
  Never grabs. Hold PTT = record; release = stop and transcribe. Holds under 250 ms are ignored
  (recording discarded). Recordings are capped at the configured max (default 300 s); at the cap the
  recording stops and is transcribed, and the result is held (not typed) until the key is released.
  Default key `KEY_RIGHTCTRL`. Key repeat events (value 2) are
  ignored. Devices that appear later (hotplug) are picked up on a 3 s rescan.
- **Output:** text is stripped, empty text is dropped, then a trailing space is appended.
  Mode `auto-type`: typographic quotes, dashes and ellipses are mapped to ASCII, then
  `ydotool type --key-delay 4 --key-hold 4 -- <chunk>` per chunk of at most 16 characters (cut
  after a space when possible), with `YDOTOOL_SOCKET` set and a timeout of 10 s + 20 ms per
  character; on failure (non-zero exit, missing binary, timeout) copy the untyped rest with
  `wl-copy` and `notify-send` "VTT: copied to clipboard". Text with other non-ASCII characters
  goes straight to the clipboard. Pressing the PTT key while text is being typed stops typing
  after the current chunk (ydotool is never killed) and copies the untyped rest to the
  clipboard ("Typing interrupted"). Mode `clipboard`: always wl-copy +
  notification.
- **Models:** tiny, base, small, medium, large-v3-turbo, large-v3. Default large-v3-turbo. A model is
  "downloaded" if the HF cache has it (`local_files_only` load or snapshot check succeeds). First use
  downloads with a progress bar in the GUI.
- **Config:** `~/.config/vtt/config.toml`. **State:** `~/.local/state/vtt/` (`vtt.log`,
  `accuracy_history.jsonl`). XDG env vars respected.

## GUI (main window, 4 tabs; thin over tested logic)
1. **Mic:** input device picker (PortAudio input devices, PipeWire/pulse first); live meter (RMS bar,
   peak hold 1.5 s, red "Clipping" when peak ≥ -1 dBFS, "Too quiet" hint when RMS < -50 dBFS over the
   last 2 s); "Record 5 s" then "Play back".
2. **Routing:** output mode radio (auto-type / clipboard only); test text box with a
   "Dictate into this box" check (when checked, the box is focused and results go there via ydotool;
   a status line confirms the box got text); status of ydotool binary, ydotoold socket, /dev/uinput
   access, input-group membership, each with a FIX hint (`scripts/install.sh`, log out/in).
3. **Accuracy:** reference sentence (rotates through 10 built-in sentences: 5 everyday, 5 moto/
   travel); hold PTT or press RECORD/STOP; transcribe with the current model or "Compare all
   downloaded models"; table: model, WER %, seconds, transcript with differing words highlighted;
   each result appended to history; averages per model shown under the table; "Use this model".
4. **Settings:** PTT key (capture-next-key widget), model (+ Download button with progress),
   language (default en), autostart on/off, sounds on/off (short start/stop beeps), max length (s).

## WER
Normalize: lowercase, strip punctuation except apostrophes inside words, collapse whitespace,
split on spaces. WER = word-level Levenshtein (sub+del+ins) / len(ref); empty ref → 0.0 if hyp
empty else 1.0. Word diff via `difflib.SequenceMatcher` over the normalized lists, tags
`equal|replace|delete|insert`.

## Install (`scripts/install.sh`, idempotent; `scripts/uninstall.sh` reverses it)
- Prints then runs `sudo apt-get install -y ydotool wl-clipboard libportaudio2`.
- `/etc/udev/rules.d/80-vtt-uinput.rules`: `KERNEL=="uinput", GROUP="input", MODE="0660",
  OPTIONS+="static_node=uinput"`; reload udev; `sudo usermod -aG input $USER`.
- User unit `~/.config/systemd/user/vtt-ydotoold.service` running
  `ydotoold --socket-path=%t/.ydotool_socket --socket-own=%U:%G`; enabled. App sets
  `YDOTOOL_SOCKET=$XDG_RUNTIME_DIR/.ydotool_socket`.
- venv + `pip install -r requirements.txt`.
- Icon `~/.local/share/icons/hicolor/scalable/apps/vtt.svg`; `~/.local/share/applications/vtt.desktop`;
  `~/.config/autostart/vtt.desktop` (`--tray`).
- Prints: log out and back in once (group membership).

## Privacy (public repo)
`.gitignore` excludes `*.wav *.flac *.ogg *.mp3 *.npy`, `recordings/`, `history*.jsonl`,
`config.toml`, `*.log`, `.venv/`. Nothing in the repo stores the owner's audio or text.

## Tests
`python -m unittest discover -s tests -t .`: WER, config load/save, PTT state machine (fake clock and
events), output fallback (fake runner), engine (fake model), history averages, autostart file writer.
