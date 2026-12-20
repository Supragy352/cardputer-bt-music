# BT Music for CardputerZero

Send songs from your phone to the M5Stack CardputerZero over Bluetooth. No phone app needed: Android's **Share > Bluetooth** uses the standard Object Push Profile, and this app receives it with BlueZ + `obexd`.

```
 BT Music  [visible] cardputerzero
Receiving Song One.mp3
[############.................]  42% 180K/s
 Song One.mp3                           4.1M
 Another Song.m4a                       6.3M

     4 Up    5 Dn   6 Play   7 Vis  8 Quit
```

## What it does

- Turns Bluetooth on, makes the Cardputer visible and pairable while the app is open (restores your previous visibility on exit).
- Shows the pairing code on screen; you press **Y** to pair. Paired phones are trusted, so later sends go straight through.
- Files from paired phones are accepted automatically; anything from an unknown device asks first.
- Live progress bar and speed, then the file appears in the list. Files land in `~/Music/Bluetooth` (override with `BTMUSIC_DIR`).
- Plays the selected file if a player is installed (`mpv` plays everything, `mpg123` plays MP3).

## Keys

| Key | Action |
| --- | --- |
| `4` / `F` / Up | Move up |
| `5` / `X` / Down | Move down |
| `6` / Enter | Play / stop the selected file |
| `7` | Visible on / off (paired phones still work when hidden) |
| `8` / `Q` / Esc | Quit |
| Backspace | Delete the selected file (asks first) |
| `Y` / `N` | Answer a pairing or receive prompt |

## Install on the Cardputer

The app is a single Python script that runs in the launcher's built-in terminal, packaged like other APPLaunch apps (`/usr/share/APPLaunch/...`). Every push to `main` builds the `.deb`, and a new `VERSION` gets published as a GitHub release.

**One command (install or update)**, on the Cardputer over SSH. The repo is private, so it needs a GitHub token with read access to it (a fine-grained token with *Contents: read* on this repo is enough):

```bash
export GH_TOKEN=<your token>
curl -fsSL -H "Authorization: Bearer $GH_TOKEN" https://raw.githubusercontent.com/Supragy352/cardputer-bt-music/main/install.sh | bash
```

If `gh` is installed and logged in on the device, `install.sh` uses that instead and you can skip the token. If the repo is ever made public, drop the token and the header.

**Or build on the device:**

```bash
git clone https://github.com/Supragy352/cardputer-bt-music.git
cd cardputer-bt-music && ./build-deb.sh && sudo apt install ./dist/btmusic_*_arm64.deb
```

`apt` pulls in `bluez-obexd`, `python3-dbus`, `python3-gi` and `mpg123` if they're missing. For M4A/FLAC playback also `sudo apt install mpv`. **BT Music** then shows up in the launcher within a few seconds.

**Shipping an update:** bump `VERSION`, push to `main`, and CI publishes `v<VERSION>`. Run the one-line command again on the device.

## Send a song from the phone (Nothing Phone / Android)

1. Open **BT Music** on the Cardputer. The top line shows the name it's visible as.
2. On the phone: open the song in Files (or any music app) > **Share** > **Bluetooth**.
3. First time only: tap **Pair new device** (or scan), pick the Cardputer's name. Both screens show the same 6-digit code; tap **Pair** on the phone and press **Y** on the Cardputer.
4. The file transfers with a progress bar and appears in the list. Press **6** to play it.

Later sends: Share > Bluetooth > pick the Cardputer. Nothing to confirm.

## Troubleshooting

- **"obexd not running" / "Install bluez-obexd"**: `sudo apt install bluez-obexd`, then reopen the app.
- **Phone says "file not sent" right after pairing**: the phone cached the Cardputer's services from an older pairing. Forget the Cardputer on the phone, then pair again from the share sheet.
- **"Another receiver is active"**: another app has registered an OBEX agent; close it.
- **Bluetooth error at the top**: check `bluetoothctl show` works as your user.

## Development

- `src/btmusic.py`: the whole app (BlueZ `Agent1` for pairing on the system bus, `obex.Agent1` for incoming pushes on the session bus, ANSI UI sized for the 45x10 built-in terminal).
- `tests/run_mock_test.py`: runs the app against a fake BlueZ + obexd (`tests/mock_bluez.py`) on private D-Bus buses inside a 45x10 pty, and prints screen snapshots. Needs `dbus-daemon`, `python3-dbus`, `python3-gi`, `pyte`.
- `build-deb.sh`: builds the `.deb`. `install.sh`: installs the latest release on the device. CI (`.github/workflows/release.yml`) builds on every push and releases each new `VERSION`.
