# Signage Player

A small Android app that turns a screen into a signage player:

- starts by itself at boot and runs as the screen's home app;
- loops every video and image in its content folder (one video loops without a gap);
- shows images as a slideshow, and can mix images and videos;
- picks up new content by itself within a few seconds, with no reboot;
- writes what it is playing to `status.json`, so the PC app can confirm it;
- comes back by itself if it crashes or Android kills it.

It runs on Android 5 and newer and was built for Android 9 screens. It has no outside libraries.

## Folders on the screen

| What | Where |
|---|---|
| Content (videos/images) | `/sdcard/Android/data/com.signage.player/files/content/` |
| Settings | `/sdcard/Android/data/com.signage.player/files/config.properties` |
| Status | `/sdcard/Android/data/com.signage.player/files/status.json` |

Files are played in name order. Files ending in `.tmp` or `.part`, and hidden files, are ignored. Upload to a temporary name and rename it when complete, so the player never picks up half a file.

## Settings (`config.properties`, all optional)

```
rotation=0            # 0, 90, 180 or 270 (clockwise), for screens mounted in portrait
image_seconds=10      # how long each image shows
order=name            # name | newest | oldest
play=all              # all = loop every file, latest = only the newest file
scale=fit             # fit (black bars) | fill (crop) | stretch
volume=100            # 0-100
show_idle_info=true   # with no content, show model, IP and version
```

Changes are picked up within a few seconds. To reload at once:
`adb shell am broadcast -a com.signage.player.RELOAD -p com.signage.player`

## On the screen

- **Back** does nothing, so the player can't be closed by accident.
- **Back 5 times within 3 seconds** opens Android Settings, for maintenance. After 10 minutes the player takes the screen back.

## Building

```
python build.py
```

This needs a JDK 17+ and the Android SDK. It runs the logic tests, then writes `build/SignagePlayer.apk`.

The version number is in `version.txt`. Raise it for every release so screens accept the update.

**Back up `signing/`.** It holds the key the APK is signed with. An installed player can only be updated by an APK signed with the same key. If the key is lost, every screen needs an uninstall and a fresh install.

## Testing

`python emulator_test.py --media <folder>` runs the whole scenario on an Android emulator: install, push, replace, two videos, slideshow, broken files, rotation, crash, reboot. It refuses to run on a real screen.
