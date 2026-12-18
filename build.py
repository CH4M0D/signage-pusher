"""Build the Windows app: dist/SignagePusher/SignagePusher.exe plus everything it needs.

    .venv\\Scripts\\python build.py

Steps: run the tests, build the player APK, package the PC app with PyInstaller, then
copy in the player APK, adb (platform-tools) and scrcpy (live view) when they're found
on this PC, so the folder works on a PC with nothing else installed.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "SignagePusher"
PY = sys.executable


def run(cmd, **kw):
    print("$", " ".join(str(c) for c in cmd))
    if subprocess.run([str(c) for c in cmd], **kw).returncode != 0:
        sys.exit(f"Build step failed: {cmd[:3]}")


def find_dir(patterns: list[str], must_contain: str) -> Path | None:
    for pat in patterns:
        for d in sorted(glob.glob(os.path.expandvars(pat)), reverse=True):
            if (Path(d) / must_contain).is_file():
                return Path(d)
    return None


def main() -> None:
    skip_tests = "--no-test" in sys.argv
    if not skip_tests:
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        run([PY, "-m", "pytest", "signage_pusher/tests", "-q"], cwd=ROOT, env=env)

    run([PY, "build.py"] + (["--no-test"] if skip_tests else []), cwd=ROOT / "player")
    apk = ROOT / "player" / "build" / "SignagePlayer.apk"

    shutil.rmtree(ROOT / "dist", ignore_errors=True)
    shutil.rmtree(ROOT / "build_pyinstaller", ignore_errors=True)
    (ROOT / "build_pyinstaller").mkdir()
    ico = ROOT / "build_pyinstaller" / "SignagePusher.ico"
    art = ROOT / "build_pyinstaller"
    run([PY, "-c", "import sys; from PySide6.QtGui import QGuiApplication; app = QGuiApplication([]); "
         "from signage_pusher.ui.icons import save_app_ico, save_wizard_images; "
         "sys.exit(0 if save_app_ico(sys.argv[1]) and save_wizard_images(sys.argv[2], sys.argv[3]) else 1)",
         str(ico), str(art / "wizard-small.bmp"), str(art / "wizard-large.bmp")],
        cwd=ROOT, env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
    run([PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "SignagePusher",
         "--icon", ico,
         "--workpath", ROOT / "build_pyinstaller", "--specpath", ROOT / "build_pyinstaller",
         "--distpath", ROOT / "dist",
         "--exclude-module", "PySide6.QtWebEngineCore", "--exclude-module", "PySide6.QtWebEngineWidgets",
         "--exclude-module", "PySide6.QtPdf", "--exclude-module", "pytest",
         ROOT / "signage_pusher" / "__main__.py"], cwd=ROOT)

    shutil.copy2(apk, DIST / "SignagePlayer.apk")
    print("Added SignagePlayer.apk")

    pt = find_dir([r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Google.PlatformTools*\platform-tools",
                   r"%LOCALAPPDATA%\Android\Sdk\platform-tools"], "adb.exe")
    if pt:
        dst = DIST / "platform-tools"
        dst.mkdir()
        for f in ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll"):
            if (pt / f).is_file():
                shutil.copy2(pt / f, dst / f)
        print(f"Added adb from {pt}")
    else:
        print("adb not found: the app will use adb from PATH")

    sc = find_dir([r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Genymobile.scrcpy*\scrcpy-win64-*"], "scrcpy.exe")
    if sc:
        shutil.copytree(sc, DIST / "scrcpy", ignore=shutil.ignore_patterns("*.bat", "*.vbs"))
        print(f"Added scrcpy from {sc}")
    else:
        print("scrcpy not found: Live view needs it installed")

    shutil.copy2(ROOT / "README.md", DIST / "README.md")
    size = sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file())
    print(f"\nBuilt {DIST} ({size / 1024 / 1024:.0f} MB). Copy the whole folder; run SignagePusher.exe.")

    if "--no-installer" not in sys.argv:
        build_installer()


def find_iscc() -> Path | None:
    for c in (r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe", r"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe",
              r"%ProgramFiles%\Inno Setup 6\ISCC.exe"):
        p = Path(os.path.expandvars(c))
        if p.is_file():
            return p
    w = shutil.which("ISCC")
    return Path(w) if w else None


def build_installer() -> None:
    iscc = find_iscc()
    if not iscc:
        print("Inno Setup not found: no installer built (winget install JRSoftware.InnoSetup).")
        return
    missing = [n for n in ("platform-tools/adb.exe", "scrcpy/scrcpy.exe", "SignagePlayer.apk")
               if not (DIST / n).is_file()]
    if missing:
        sys.exit("Installer not built: the app folder lacks " + ", ".join(missing)
                 + ". Install them (winget install Google.PlatformTools, winget install Genymobile.scrcpy) and build again.")
    sys.path.insert(0, str(ROOT))
    from signage_pusher import __version__
    run([iscc, "/Q", f"/DAppVersion={__version__}", ROOT / "installer" / "SignagePusher.iss"], cwd=ROOT)
    out = ROOT / "dist" / f"SignagePusher-Setup-{__version__}.exe"
    print(f"Built installer {out} ({out.stat().st_size / 1024 / 1024:.0f} MB)")


if __name__ == "__main__":
    main()
