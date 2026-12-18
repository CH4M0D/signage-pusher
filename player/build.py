"""Build the Signage Player APK with the Android SDK tools directly (no Gradle needed).

    python build.py            # run the logic tests, then build build/SignagePlayer.apk
    python build.py --no-test  # skip the tests

Needs: a JDK 17+ (javac, keytool) and an Android SDK with build-tools and a platform.
The SDK is found via ANDROID_HOME / ANDROID_SDK_ROOT or the default Windows location.

The signing key is created once in signing/. KEEP IT: an installed player can only
be updated by an APK signed with the same key.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
SIGNING = HERE / "signing"
PACKAGE = "com.signage.player"
MIN_SDK = 21
TARGET_SDK = 28   # the screens run Android 9


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def run(cmd: list, **kw) -> None:
    printable = " ".join("pass:***" if str(c).startswith("pass:") else str(c) for c in cmd)
    printable = re.sub(r"(-(?:store|key)pass) \S+", r"\1 ***", printable)
    print(f"$ {printable[:200]}")
    res = subprocess.run([str(c) for c in cmd], **kw)
    if res.returncode != 0:
        die(f"command failed ({res.returncode}): {cmd[0]}")


def version_key(name: str) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", name))


def find_sdk() -> Path:
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(var) and Path(os.environ[var]).is_dir():
            return Path(os.environ[var])
    default = Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk"
    if default.is_dir():
        return default
    die("Android SDK not found. Set ANDROID_HOME.")


def find_build_tools(sdk: Path) -> Path:
    versions = sorted((p for p in (sdk / "build-tools").iterdir() if p.is_dir()), key=lambda p: version_key(p.name))
    if not versions:
        die("No build-tools in the SDK.")
    return versions[-1]


def find_android_jar(sdk: Path) -> Path:
    plats = []
    for p in (sdk / "platforms").iterdir():
        m = re.match(r"android-(\d+)", p.name)
        if m and (p / "android.jar").is_file():
            plats.append((int(m.group(1)), p / "android.jar"))
    if not plats:
        die("No SDK platform with android.jar.")
    # Compile against a recent platform; the app itself only uses APIs available on MIN_SDK.
    plats.sort()
    for level, jar in plats:
        if level >= 33:
            return jar
    return plats[-1][1]


def tool(bt: Path, name: str) -> Path:
    for candidate in (bt / f"{name}.exe", bt / f"{name}.bat", bt / name):
        if candidate.is_file():
            return candidate
    die(f"{name} not found in {bt}")


def jdk_tool(name: str) -> str:
    exe = shutil.which(name)
    if exe:
        return exe
    home = os.environ.get("JAVA_HOME")
    if home:
        cand = Path(home) / "bin" / (name + (".exe" if os.name == "nt" else ""))
        if cand.is_file():
            return str(cand)
    die(f"{name} not found. Install a JDK 17+.")


def read_version() -> tuple[str, int]:
    text = (HERE / "version.txt").read_text(encoding="utf-8").strip()
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", text)
    if not m:
        die("version.txt must look like 1.2.3")
    major, minor, patch = (int(x) for x in m.groups())
    return text, major * 10000 + minor * 100 + patch


def ensure_keystore() -> tuple[Path, str]:
    SIGNING.mkdir(exist_ok=True)
    ks = SIGNING / "player.keystore"
    pw_file = SIGNING / "keystore-password.txt"
    if ks.is_file() and pw_file.is_file():
        return ks, pw_file.read_text(encoding="utf-8").strip()
    if ks.is_file():
        die(f"{ks} exists but {pw_file} is missing.")
    password = secrets.token_urlsafe(18)
    run([jdk_tool("keytool"), "-genkeypair", "-keystore", ks, "-storepass", password, "-keypass", password,
         "-alias", "player", "-keyalg", "RSA", "-keysize", "2048", "-validity", "36500",
         "-dname", "CN=Signage Player"], stdout=subprocess.DEVNULL)
    pw_file.write_text(password + "\n", encoding="utf-8")
    print(f"Created signing key {ks}. Back up the signing/ folder: updates need the same key.")
    return ks, password


def run_tests() -> None:
    out = BUILD / "test-classes"
    out.mkdir(parents=True, exist_ok=True)
    sources = sorted((HERE / "src" / "com" / "signage" / "player" / "core").glob("*.java"))
    sources += sorted((HERE / "test").rglob("*.java"))
    run([jdk_tool("javac"), "--release", "8", "-encoding", "UTF-8", "-nowarn", "-d", out, *sources])
    run([jdk_tool("java"), "-cp", out, "com.signage.player.core.CoreTests"])


def build() -> Path:
    sdk = find_sdk()
    bt = find_build_tools(sdk)
    android_jar = find_android_jar(sdk)
    version_name, version_code = read_version()
    print(f"SDK {sdk}\nbuild-tools {bt.name}, platform {android_jar.parent.name}, version {version_name} ({version_code})")

    for sub in ("gen", "classes", "dex", "res"):
        shutil.rmtree(BUILD / sub, ignore_errors=True)
        (BUILD / sub).mkdir(parents=True)

    # 1. resources
    run([tool(bt, "aapt2"), "compile", "--dir", HERE / "res", "-o", BUILD / "res" / "compiled.zip"])
    unsigned = BUILD / "unsigned.apk"
    run([tool(bt, "aapt2"), "link", "-o", unsigned, "-I", android_jar,
         "--manifest", HERE / "AndroidManifest.xml", "--java", BUILD / "gen",
         "--min-sdk-version", MIN_SDK, "--target-sdk-version", TARGET_SDK,
         "--version-code", version_code, "--version-name", version_name,
         BUILD / "res" / "compiled.zip"])

    # 2. generated version constants
    gen_pkg = BUILD / "gen" / "com" / "signage" / "player"
    gen_pkg.mkdir(parents=True, exist_ok=True)
    (gen_pkg / "BuildInfo.java").write_text(
        "package com.signage.player;\n\n/** Generated by build.py. */\npublic final class BuildInfo {\n"
        f"    public static final String VERSION_NAME = \"{version_name}\";\n"
        f"    public static final int VERSION_CODE = {version_code};\n"
        "    private BuildInfo() {}\n}\n", encoding="utf-8")

    # 3. compile Java (Java 8 language; desugared by d8 for old Android)
    sources = sorted((HERE / "src").rglob("*.java")) + sorted((BUILD / "gen").rglob("*.java"))
    run([jdk_tool("javac"), "--release", "8", "-encoding", "UTF-8", "-nowarn", "-Xlint:-options",
         "-cp", android_jar, "-d", BUILD / "classes", *sources])

    # 4. dex
    classes = sorted((BUILD / "classes").rglob("*.class"))
    run([tool(bt, "d8"), "--release", "--min-api", MIN_SDK, "--lib", android_jar,
         "--output", BUILD / "dex", *classes])

    # 5. package, align, sign
    with zipfile.ZipFile(unsigned, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(BUILD / "dex" / "classes.dex", "classes.dex")
    aligned = BUILD / "aligned.apk"
    run([tool(bt, "zipalign"), "-p", "-f", "4", unsigned, aligned])
    ks, password = ensure_keystore()
    final = BUILD / "SignagePlayer.apk"
    run([tool(bt, "apksigner"), "sign", "--ks", ks, "--ks-pass", f"pass:{password}",
         "--ks-key-alias", "player", "--out", final, aligned])
    run([tool(bt, "apksigner"), "verify", final])
    for tmp in (unsigned, aligned):
        tmp.unlink(missing_ok=True)
    print(f"\nBuilt {final} ({final.stat().st_size // 1024} KB), version {version_name}")
    return final


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-test", action="store_true")
    args = ap.parse_args()
    BUILD.mkdir(exist_ok=True)
    if not args.no_test:
        run_tests()
    build()


if __name__ == "__main__":
    main()
