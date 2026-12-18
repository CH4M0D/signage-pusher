<p align="center">
  <img src="docs/banner.svg" alt="Signage Pusher" width="100%">
</p>

<p align="center">
  <img alt="Windows" src="https://img.shields.io/badge/PC-Windows%2010%2F11-0078D6?logo=windows&logoColor=white">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="PySide6" src="https://img.shields.io/badge/UI-PySide6%20(Qt%206)-41CD52?logo=qt&logoColor=white">
  <img alt="Android" src="https://img.shields.io/badge/Player-Android%205%2B-3DDC84?logo=android&logoColor=white">
  <img alt="Tests" src="https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white">
  <a href="https://github.com/CH4M0D/signage-pusher/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/CH4M0D/signage-pusher?label=download&color=2563eb"></a>
</p>

<p align="center">
  <b>Manage a fleet of Android signage screens from one Windows app.</b><br>
  Each screen gets its own playlist of videos and images, uploads are checksum-verified,<br>
  and the app confirms what is actually playing, then shows you a screenshot.
</p>

---

## Contents

- [Why](#why)
- [Features](#features)
- [Screenshots](#screenshots)
- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Installation](#installation)
- [First-time setup of a screen](#first-time-setup-of-a-screen)
- [Daily use](#daily-use)
- [If a screen's IP address changes](#if-a-screens-ip-address-changes)
- [Signage Player (Android app)](#signage-player-android-app)
- [Building from source](#building-from-source)
- [Project layout](#project-layout)
- [Troubleshooting](#troubleshooting)

## Why

Many low-cost Android signage screens ship with a vendor player that depends on a cloud subscription. When the subscription ends, so does your ability to change what the screen shows.

Signage Pusher replaces that with two small pieces you control:

| Part | Runs on | Does |
|---|---|---|
| **Signage Pusher** | Your Windows PC | Lists your screens, sends each one its content over ADB, verifies it, and shows the result. |
| **Signage Player** | Each screen | Starts at boot as the home app and loops whatever it is given, then reports what it is playing. |

No server and no account are needed. The PC only has to reach each screen over the network (or USB).

## Features

- **Per-screen playlists.** Videos, images, or a mix, played in order and looped forever. A single video loops without a gap.
- **Safe updates.** New files are uploaded beside the current ones and checked with MD5. They are swapped in only when complete, so a failed upload never leaves a screen blank.
- **Smart uploads.** Files already on the screen are reused, so reordering or adding one file only sends what is new.
- **Confirmed playback.** After a push, the app reads the player's status to confirm it plays exactly what you sent, then takes a screenshot.
- **Upload progress** with speed and time left, per screen.
- **Push to many screens at once**, each with its own content, a few in parallel.
- **Player settings per screen:** rotation for portrait mounting, image duration, fit/fill/stretch, volume.
- **Live view and remote control** through [scrcpy](https://github.com/Genymobile/scrcpy): click to tap, drag to swipe, right-click for Back.
- **Finds screens whose IP changed.** Screens are recognised by their Android ID, and **Refresh IPs** searches the local network for them.
- **Wrong-screen protection.** If a different device answers at a saved address, pushing to it is blocked.
- **Self-healing player.** It restarts after a crash, returns after maintenance, and picks up new content without a reboot.
- **Full log** of every ADB command per screen, plus daily log files.
- **Leaves no connections open.** On exit, the app disconnects every screen and stops the ADB server.

## Screenshots

<p align="center">
  <img src="docs/screenshots/main.png" alt="Main window: screens, content, progress and a screenshot of the screen" width="100%">
</p>
<p align="center"><i>Main window: every screen at a glance, its playlist and player settings, push progress, and a screenshot of what it is showing.</i></p>

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/first-run.png" alt="First run"><br><sub><b>First run.</b> Add your first screen by its IP address.</sub></td>
    <td width="50%"><img src="docs/screenshots/settings.png" alt="Settings"><br><sub><b>Settings.</b> Tool paths, parallel updates and live view quality.</sub></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/screenshots/add-screen.png" alt="Add screen" width="420"><br><sub><b>Add screen.</b> A name and an address is all it needs.</sub></td>
  </tr>
</table>

*Demo data: screen names and addresses are examples.*

## How it works

```
 Windows PC                                   Android screen
┌───────────────────────┐   adb (TCP 5555)   ┌──────────────────────────────┐
│ Signage Pusher        │ ─────────────────▶ │ Signage Player (home app)    │
│  1. upload to incoming│                    │  files/incoming/  (staging)  │
│  2. verify MD5        │                    │  files/content/   (playlist) │
│  3. swap into content │                    │  config.properties           │
│  4. send RELOAD       │                    │  status.json  ◀── reports    │
│  5. read status.json  │ ◀───────────────── │                              │
│  6. screenshot        │                    │                              │
└───────────────────────┘                    └──────────────────────────────┘
```

Results are shown per screen:

- **✔** playing, confirmed by the player.
- **⚠** content is on the screen, but the player reported a problem (for example, a video it can't decode).
- **✖** failed. The reason is shown, and the screen keeps showing its previous content.

## Requirements

**PC**
- Windows 10 or 11.
- Network access to the screens (same LAN, VPN, or USB cable).

**Screens**
- Android 5.0 or newer. Developed on Android 9 (1920×1080) signage boards.
- **ADB over network enabled** (port 5555). Most signage boards have it on, or it can be turned on in Developer options.

**Building from source** (optional)
- Python 3.11+.
- To build the player APK: JDK 17+ and the Android SDK (build-tools and one platform).

## Installation

### Option A: Windows installer (recommended)

**[⬇ Download the latest installer](https://github.com/CH4M0D/signage-pusher/releases/latest)** (`SignagePusher-Setup-<version>.exe`) and run it.

The installer is not code-signed, so Windows may show *"Windows protected your PC"*. Click **More info → Run anyway**.

It installs everything the app needs:

| Included | Used for |
|---|---|
| Signage Pusher (with Python and Qt built in) | the app itself; no Python needed on the PC |
| Microsoft C++ runtime files | running the app |
| **adb** (Android platform-tools) | talking to the screens |
| **scrcpy** | live view and remote control |
| **SignagePlayer.apk** | installing the player on screens |
| **FFmpeg** (optional checkbox, downloaded with winget) | checking video formats when you add files |

The installer:
- installs for your user account without admin rights by default; you can choose "all users" instead;
- adds a Start menu shortcut, and a desktop shortcut if you tick it;
- installs over an older version, keeping your screen list and settings;
- is removed through **Settings → Apps** in Windows, which asks whether to also delete your screen list and settings.

To build the installer yourself, see [Building from source](#building-from-source).

### Option B: portable folder

Build with `build.bat` (below) and copy `dist\SignagePusher\` to any Windows PC. Keep the whole folder together and run `SignagePusher.exe`. It contains adb, scrcpy and `SignagePlayer.apk`.

### Option C: run from source

```bat
git clone https://github.com/CH4M0D/signage-pusher.git
cd signage-pusher
python -m venv .venv
.venv\Scripts\pip install -r signage_pusher\requirements.txt
.venv\Scripts\python -m signage_pusher
```

adb must be on `PATH`, or set its path in **Settings**. To set up screens, build the player first (`python player\build.py`) or point **Settings → Player app (APK)** to a `SignagePlayer.apk`.

## First-time setup of a screen

1. **Add screen.** Give it a name and its address, for example `192.168.1.20`. Port 5555 is used when none is given. A USB serial also works.
2. Select the screen and click **Set up screen…**. This only needs doing once per screen. It:
   - installs the Signage Player;
   - makes it the screen's home app, so it starts at boot;
   - disables the vendor player apps listed in **Settings → Apps to turn off at setup**. They are disabled, not uninstalled: **Restore Xiaoda…** turns them back on.
3. Check the screen, or click **Screenshot**. With no content yet, the player shows the screen's model, IP address and version.

> **Portrait screens:** if the picture is sideways, change **Rotate picture** and push again; only the settings are sent. Some boards already rotate the display in Android, so try **0°** first.

## Daily use

1. Select a screen.
2. **Add files…** to pick videos and/or images. Use **▲ ▼** or drag to set the order.
3. Adjust the player settings if needed.
4. Click **Push to this screen** and follow the progress bar.

To update several screens, tick them in the first column and click **Push to ticked screens**. Each one gets its own list.

| Button | What it does |
|---|---|
| **Refresh status** | Online/offline, free space, and what each screen is playing now. |
| **Screenshot** | Takes a picture of the screen. Click it to enlarge or save. |
| **Live view** | Opens the screen in a window you can control (scrcpy). |
| **Refresh IPs** | Checks every screen is still at its IP, and finds it if it moved. |

**Best video format:** MP4 (H.264), at most 1920×1080. Files likely to cause trouble are marked ⚠ when added (this needs `ffprobe` on the PC).

## If a screen's IP address changes

Screens usually get their address from the router (DHCP), so it can change. On every status check, the app saves each screen's **Android ID** and MAC addresses. Both are read-only, and nothing on the screen is changed.

**Refresh IPs** then checks each screen:

1. If the same screen still answers at the saved IP, nothing changes.
2. Otherwise it scans that screen's `/24` network (for example `192.168.1.1–254`) for open ADB ports. It finds the device with the matching ID and updates the address.

A summary lists what changed. Limits:
- The screen must stay on the same network.
- The PC must be able to reach that network.
- The screen's ID must have been read at least once.

For fixed addresses, reserve an IP for each screen's MAC address in the router.

## Signage Player (Android app)

A dependency-free Java app (about 30 KB), built with the Android SDK tools directly, without Gradle.

- Starts at boot and runs as the home app.
- Plays videos on a `TextureView`, and images as a slideshow.
- Picks up new content within seconds (file watcher plus rescan), or at once with a broadcast.
- Writes `status.json` (state, current file, playlist, errors, heartbeat).
- A watchdog alarm brings it back if it is killed. Back is disabled; pressing **Back 5 times** within 3 seconds opens Android Settings for maintenance, and the player takes the screen back after 10 minutes.

Files on the screen:

| What | Path |
|---|---|
| Content | `/sdcard/Android/data/com.signage.player/files/content/` |
| Settings | `/sdcard/Android/data/com.signage.player/files/config.properties` |
| Status | `/sdcard/Android/data/com.signage.player/files/status.json` |

```properties
rotation=0            # 0, 90, 180, 270 (clockwise)
image_seconds=10      # how long each image shows
order=name            # name | newest | oldest
play=all              # all = loop every file, latest = only the newest
scale=fit             # fit | fill | stretch
volume=100            # 0-100
show_idle_info=true   # with no content, show model, IP and version
```

Reload at once:

```bash
adb shell am broadcast -a com.signage.player.RELOAD -p com.signage.player
```

See [`player/README.md`](player/README.md) for more.

## Building from source

One command builds everything: the tests, the player APK, the portable app folder and the installer.

```bat
git clone https://github.com/CH4M0D/signage-pusher.git
cd signage-pusher
build.bat
```

Output:

| File | What |
|---|---|
| `dist\SignagePusher-Setup-<version>.exe` | the installer |
| `dist\SignagePusher\` | the portable app folder |
| `player\build\SignagePlayer.apk` | the Android player |

What the build needs:

| Tool | Install with |
|---|---|
| Python 3.11+ | [python.org](https://www.python.org/downloads/) |
| adb and scrcpy (bundled into the app) | `winget install Google.PlatformTools` and `winget install Genymobile.scrcpy` |
| Inno Setup 6 (for the installer) | `winget install JRSoftware.InnoSetup` |
| JDK 17+ and the Android SDK (for the player APK) | [Android Studio](https://developer.android.com/studio), or the command-line tools |

`build.bat --no-installer` skips the installer step. Without Inno Setup, the build still produces the portable folder.

Other useful commands:

```bat
.venv\Scripts\python -m pytest signage_pusher/tests   :: PC app tests (fake ADB, no device needed)
.venv\Scripts\python player\build.py                  :: player APK only
```

The first player build creates a signing key in `player/signing/`. It is **not** committed. **Back it up:** updating an installed player requires the same key.

Emulator tests (`signage_pusher/emulator_e2e.py`, `player/emulator_test.py`) run the whole flow on an Android emulator. They refuse to run against a real screen.

## Project layout

```
signage_pusher/          Windows app (Python, PySide6)
  adb_client.py          adb subprocess wrapper (timeouts, push progress)
  player_pipeline.py     push: stage → verify → swap → reload → confirm
  device_setup.py        install player / restore vendor apps
  discovery.py           find screens after an IP change
  live_view.py           scrcpy integration
  ui/                    main window, dialogs, background jobs
  tests/                 pytest suite with a simulated device (fake_adb.py)
player/                  Android player (Java, no Gradle)
  src/                   app source
  test/                  core logic tests
  build.py               aapt2 / javac / d8 / apksigner build
installer/               Inno Setup script for the Windows installer
build.py, build.bat      build the player, the app folder and the installer
docs/                    banner and screenshots
```

## Troubleshooting

| Problem | Try |
|---|---|
| Screen shows **Offline** | Check the address (Edit). Ping the screen. Make sure ADB over network is on (port 5555). Try **Refresh IPs**. |
| "A different screen is at this IP" | The router gave the address to another device. Click **Refresh IPs**. |
| Picture is sideways | Change **Rotate picture** and push again (0° first). |
| Video does not play (⚠) | Re-encode as MP4 / H.264, at most 1920×1080. |
| Live view doesn't open | Install scrcpy (`winget install Genymobile.scrcpy`) or set its path in **Settings**. |
| Need to see what happened | The **Log** panel, or `%LOCALAPPDATA%\SignagePusher\logs\`. |

Your screen list and settings are stored in `%LOCALAPPDATA%\SignagePusher\`, never in the repository.

---

<p align="center"><sub>Built for real-world signage boards. Use it only on screens you own or manage.</sub></p>
