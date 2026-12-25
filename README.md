# VTT

Push-to-talk speech-to-text for KDE Plasma on Wayland. Hold a key, speak, release, and the text is typed into whatever field has focus. Transcription runs locally with faster-whisper on the CPU; nothing leaves the machine.

## Requirements

- Kubuntu 26.04 (KDE Plasma, Wayland), Python 3.14
- A working microphone through PipeWire
- Packages `ydotool`, `wl-clipboard`, `libportaudio2`, and `python3-venv`, `python3-dev`, `build-essential` (evdev is built from source on Python 3.14); the installer adds them
- Disk space for the model you choose (large-v3-turbo is about 1.6 GB)

## Install

Run it as your normal user, without sudo (it refuses to run as root and calls `sudo` itself where needed):

```
./scripts/install.sh
```

Reboot once (or log out, wait 15 seconds, and log back in) so the new input group applies to your session and to the ydotoold service. The installer is safe to re-run. `--dry-run` prints every step and the exact `sudo` commands without changing anything; `--no-sudo` skips the `sudo` steps and prints them for you to run.

It installs the apt packages, a udev rule for `/dev/uinput`, adds you to the `input` group, sets up a user service `vtt-ydotoold`, creates the venv, and adds a menu entry and a tray autostart entry.

## First run

Start VTT from the application menu. Open Settings, pick a model and press Download. The default, `small`, is light and fast; large-v3-turbo (about 1.6 GB) is more accurate but needs more disk and CPU. Models are cached locally and used offline afterwards.

## Usage

Hold Right Ctrl, speak, release. The text is typed at the cursor with a trailing space. Holds shorter than 250 ms are ignored. A recording stops and is transcribed at the length cap (5 minutes by default); the text is typed once you release the key.

Tray icon states: idle, recording (red), transcribing (busy), error. Left-click opens the window. The menu has Open, Pause dictation and Quit.

## Tabs

- Voice: one set of simple controls that shapes your microphone everywhere: mic level, noise suppression, noise gate, 3-band EQ, compression, optional saturation (a safety limiter is always on), with presets. Record 5 seconds once, then change the sliders and compare "Play original" against "Play with settings", with measured background-noise and voice levels. It can apply to recordings, to dictation, and optionally to other apps through a microphone called "VTT Microphone".
- Mic: choose the input device, live level meter with clipping and too-quiet hints, record 5 seconds and play back.
- Record: keep a take as a WAV file (mono, the device's own rate, usually 48 kHz, so it sounds as good as the mic does). Start/Stop, then Play last or Open folder. Files go to `~/Music/VTT Recordings/voice-<date>_<time>.wav`. Uses the input chosen on the Mic tab.
- Routing: auto-type or clipboard-only output, a test box, and status of ydotool, the socket, `/dev/uinput` and the input group with fix hints.
- Accuracy: read a reference sentence, get the word error rate per model, compare all downloaded models, keep a history, and use the best model.
- Settings: push-to-talk key, model and download, language, autostart, sounds, maximum recording length.

## The Voice tab

The chain runs in this order: mic level, rumble cut (75 Hz), noise suppression (RNNoise), noise gate, 3-band EQ (120 Hz shelf, 1 kHz bell, 6 kHz shelf, each +/-12 dB), compression with automatic make-up gain, optional saturation, and a brick-wall limiter at -1 dBFS. Noise cleanup comes before compression because compression would otherwise lift the noise along with the voice.

- VTT never changes the sound card's own gain; "Mic level" is software gain on top of it. "Set level for me" measures your test take and picks a level that aims at a healthy voice without clipping.
- Recordings: Start recording begins a take; Stop saves it automatically with no dialog. Takes are lossless 24-bit WAV at the sound card's own rate (48 kHz, what PipeWire runs at, so nothing is resampled), with the Voice settings applied, plus an untouched `-original.wav`. The folder defaults to `/media/narration` (create it once with `sudo mkdir -p /media/narration && sudo chown $USER: /media/narration`, or pick another with "Change folder…"). If it is missing or not writable the take goes to `~/Music/Narration` and VTT says so, so nothing is lost. The list at the bottom plays, deletes (to the Trash, with an ask before any permanent delete) and browses takes.
- Monitor: a button on the Record and Voice tabs lets you hear your processed voice in the headphones. It is off every time VTT starts, never recorded, and plays only to the default output. Bluetooth headphones add about 0.2 s of delay that VTT cannot remove.
- Dictation uses the chain without noise cleanup or gate by default, because speech recognition usually copes with background noise better than with the artefacts a heavy cleanup leaves. There is a checkbox to include it.
- "VTT Microphone" (off by default): while VTT is running, other apps such as Bitwig or a call can pick it as their microphone and receive the cleaned voice. It is built from a virtual sink and source (`vtt_mic_feed` and `vtt_mic`) that VTT creates and removes itself; VTT never lists them as its own input. Use headphones so the speakers cannot feed back into the microphone.
- Noise suppression needs the RNNoise library, which `scripts/install.sh` installs (via `pip install --no-deps pyrnnoise`). Without it that control is disabled.

## Permissions explained

- The `input` group lets VTT read keyboard events through evdev to see the push-to-talk key, and open `/dev/uinput` for ydotool. VTT never grabs a keyboard: your keys keep working normally everywhere.
- Wayland does not let apps inject keystrokes into other windows. `ydotoold` does it at the kernel level through `/dev/uinput`, so VTT runs its own user service (`vtt-ydotoold`) with its own socket at `$XDG_RUNTIME_DIR/vtt-ydotool.sock`, so it never collides with the `ydotool.service` that Ubuntu's package enables globally (which uses `$XDG_RUNTIME_DIR/.ydotool_socket`). You can mask that one if you do not use it: `systemctl --user mask ydotool.service`.

## Troubleshooting

No audio:
- `pactl list short sources` should list your microphone; check the default source in the PipeWire/KDE sound settings.
- Open the Mic tab, pick the device, and watch the meter while you speak.

ydotool socket:
- `systemctl --user status vtt-ydotoold`
- `ls $XDG_RUNTIME_DIR/vtt-ydotool.sock`
- VTT always uses its own socket and ignores a `YDOTOOL_SOCKET` set for another daemon.
- If the service failed right after install, reboot once (or log out, wait 15 seconds, and log back in), then check again.
- If `systemctl --user status vtt-ydotoold` still shows failed, run `systemctl --user restart vtt-ydotoold`.
- Check with `id` that `input` is listed.
- Check `systemctl --user list-unit-files | grep ydotool` for a competing distro unit (for example `ydotool.service`) that holds `/dev/uinput` or the socket; disable it if it does.

Key not detected or wrong keyboard:
- `id` must list `input`. If not, reboot once (or log out, wait 15 seconds, and log back in).
- Use the key capture in Settings to set the key.
- `ls -l /dev/input/event*` should show group `input` with read access.

Model download or offline:
- Download needs the network once. After that the model loads from the local cache with no network.
- If a download stalls, press Download again; it resumes.

Text goes to the clipboard instead of the field:
- Typing failed (ydotool socket or `/dev/uinput` access), so VTT copied the text and notified you. Paste with Ctrl+V and fix the cause using the Routing tab.
- "Copied to clipboard (text has characters ydotool cannot type)": ydotool types only plain ASCII. Curly quotes, dashes and `…` are converted, but text with accents or other non-ASCII characters is copied instead. Paste it with Ctrl+V.
- "Typing interrupted: the rest was copied to the clipboard": you pressed the push-to-talk key while the previous text was still being typed. VTT types in short chunks and stops after the current one (letters typed under Ctrl would become shortcuts), then copies the part not yet typed; paste it with Ctrl+V.

## Manual check list

- Launch from the application menu.
- Click the tray icon: the window opens.
- Hold Right Ctrl in Kate, dictate, release: text appears.
- Same in a text box in a browser.
- Accuracy tab: compare small against large-v3-turbo.
- Log out and back in: VTT starts in the tray.
- Pause dictation from the tray menu: Right Ctrl does nothing until resumed.

## Privacy

No audio is written to disk unless you use the Record tab or "Save both as WAV" on the Voice tab; dictation audio lives in memory only. Config (`~/.config/vtt/config.toml`), logs and accuracy history (`~/.local/state/vtt/`) stay on your machine, and the repository git-ignores recordings, history, config and logs.

## Uninstall

```
./scripts/uninstall.sh            # add --purge to delete config and history
```

It prints, without running, how to leave the input group (`sudo gpasswd -d $USER input`) and remove the apt packages.

## License

MIT, see `LICENSE`.
