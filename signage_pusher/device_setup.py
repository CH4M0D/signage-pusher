"""One-time setup of a screen for our player, and the way back to Xiaoda.

Setup:   install/update the player APK → make it the home app → turn off the Xiaoda
         apps → write player settings → start the player → confirm it reports status.
Restore: turn the Xiaoda apps back on → make the Yunbiao launcher home again →
         stop the player (it stays installed, with its content).

Turning an app off (``pm disable-user``) does not uninstall it or delete its data;
``pm enable`` brings it back exactly as it was.
"""

from __future__ import annotations

import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import device_ops as ops
from .adb_client import AdbResult, app_dir, q
from .player_pipeline import (PLAYER_ACTIVITY, PLAYER_CONFIG, PLAYER_CONTENT, PLAYER_PKG, PlayerOptions,
                              parse_status, PLAYER_STATUS)

DEFAULT_XIAODA_PACKAGES = ("com.ideafactory.client", "tv.yunbiao.yblauncher")
XIAODA_HOME = "tv.yunbiao.yblauncher"


def find_player_apk(configured: str = "") -> str:
    """The player APK: configured path, next to the app, or the developer build output."""
    candidates = [Path(configured)] if configured else []
    candidates += [app_dir() / "SignagePlayer.apk", app_dir() / "player" / "build" / "SignagePlayer.apk"]
    for c in candidates:
        if c.is_file():
            return str(c)
    return ""


@dataclass
class SetupResult:
    ok: bool
    message: str
    steps: list[str] = field(default_factory=list)


class _Runner:
    def __init__(self, adb, address: str, log: Callable[[str], None]):
        self.adb = adb
        self.address = address.strip()
        self.serial = ops.serial_for(self.address)
        self.log = log
        self.done: list[str] = []

    def logged(self, desc: str, res: AdbResult) -> AdbResult:
        self.log(f"$ adb {desc}")
        self.log(f"  {res.summary()}")
        return res

    def sh(self, cmd: str, timeout: float = 30.0) -> AdbResult:
        return self.logged(f"-s {self.serial} shell {cmd}", self.adb.shell(self.serial, cmd, timeout=timeout))

    def connect(self) -> None:
        if ops.is_network_address(self.address):
            ok, text = ops.parse_connect(self.logged(f"connect {self.serial}", self.adb.connect(self.serial)).output)
            if not ok:
                raise RuntimeError(f"Can't reach the screen: {text}")
        state = self.logged(f"-s {self.serial} get-state", self.adb.get_state(self.serial))
        if state.stdout.strip() != "device":
            raise RuntimeError(f"Screen not ready: {state.output.strip()}")

    def installed(self, pkg: str) -> bool:
        return "package:" in self.sh(f"pm path {q(pkg)}").stdout

    def home_package(self) -> str:
        out = self.sh("cmd package resolve-activity --brief -a android.intent.action.MAIN "
                      "-c android.intent.category.HOME").stdout
        lines = [l.strip() for l in out.splitlines() if "/" in l]
        return lines[-1].split("/")[0] if lines else ""

    def set_home(self, component: str) -> bool:
        self.sh(f"cmd package set-home-activity {q(component)}")
        return self.home_package() == component.split("/")[0]


def setup_screen(adb, address: str, apk_path: str, options: PlayerOptions,
                 xiaoda_packages=DEFAULT_XIAODA_PACKAGES, log: Callable[[str], None] = lambda s: None,
                 sleep: Callable[[float], None] = time.sleep, wait_seconds: float = 30) -> SetupResult:
    r = _Runner(adb, address, log)
    try:
        if not apk_path or not Path(apk_path).is_file():
            return SetupResult(False, "The player app (SignagePlayer.apk) was not found. Set its path in Settings.")
        r.connect()

        res = r.logged(f"-s {r.serial} install -r -g {Path(apk_path).name}", adb.install(r.serial, apk_path))
        if "Success" not in res.output:
            return SetupResult(False, f"Installing the player failed: {res.output.strip()[-300:]}", r.done)
        r.done.append("player installed")

        if not r.set_home(PLAYER_ACTIVITY):
            return SetupResult(False, "The player was installed but could not be made the home app. "
                                      "Xiaoda was left untouched.", r.done)
        r.done.append("player is the home app")

        for pkg in xiaoda_packages:
            if not re.fullmatch(r"[A-Za-z0-9_.]+", pkg) or pkg == PLAYER_PKG:
                continue
            if r.installed(pkg):
                r.sh(f"am force-stop {q(pkg)}")
                out = r.sh(f"pm disable-user --user 0 {q(pkg)}").output
                if "disabled" in out.lower():
                    r.done.append(f"{pkg} turned off")
                else:
                    log(f"Could not turn off {pkg}: {out.strip()}")

        r.sh(f"mkdir -p {q(PLAYER_CONTENT)}")
        _push_config(adb, r, options)
        r.sh(f"am start -n {q(PLAYER_ACTIVITY)}")
        r.done.append("player started")

        deadline = time.monotonic() + wait_seconds
        st = None
        while time.monotonic() < deadline:
            st = parse_status(adb.shell(r.serial, f"cat {q(PLAYER_STATUS)}", timeout=15).stdout)
            if st and st.get("state") in ("idle", "playing"):
                break
            sleep(2)
        if not st:
            return SetupResult(False, "The player was installed but isn't reporting status yet.", r.done)
        return SetupResult(True, f"Screen is set up. Player {st.get('app_version', '?')} is {st.get('state')}.",
                           r.done)
    except RuntimeError as e:
        return SetupResult(False, str(e), r.done)


def _push_config(adb, r: _Runner, options: PlayerOptions) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".properties", delete=False, encoding="utf-8") as f:
        f.write(options.to_properties())
        local = f.name
    try:
        tmp = PLAYER_CONFIG + ".tmp"
        if r.logged(f"-s {r.serial} push config.properties", adb.push(r.serial, local, tmp, timeout=60)).ok:
            r.sh(f"mv {q(tmp)} {q(PLAYER_CONFIG)}")
    finally:
        Path(local).unlink(missing_ok=True)


def restore_xiaoda(adb, address: str, xiaoda_packages=DEFAULT_XIAODA_PACKAGES,
                   log: Callable[[str], None] = lambda s: None) -> SetupResult:
    r = _Runner(adb, address, log)
    try:
        r.connect()
        for pkg in xiaoda_packages:
            if re.fullmatch(r"[A-Za-z0-9_.]+", pkg) and r.installed(pkg):
                r.sh(f"pm enable {q(pkg)}")
                r.done.append(f"{pkg} turned on")
        if r.installed(XIAODA_HOME):
            # Let Android resolve the launcher's own home activity.
            out = r.sh(f"cmd package resolve-activity --brief -a android.intent.action.MAIN "
                       f"-c android.intent.category.HOME -p {XIAODA_HOME}").stdout
            comp = next((l.strip() for l in out.splitlines() if l.strip().startswith(XIAODA_HOME + "/")), "")
            if comp and r.set_home(comp):
                r.done.append("Yunbiao launcher is home again")
        r.sh(f"am force-stop {PLAYER_PKG}")
        r.sh("am start -a android.intent.action.MAIN -c android.intent.category.HOME")
        return SetupResult(True, "Xiaoda is back. The player is stopped but still installed.", r.done)
    except RuntimeError as e:
        return SetupResult(False, str(e), r.done)


def player_status(adb, address: str) -> Optional[dict]:
    serial = ops.serial_for(address)
    return parse_status(adb.shell(serial, f"cat {q(PLAYER_STATUS)}", timeout=15).stdout)
