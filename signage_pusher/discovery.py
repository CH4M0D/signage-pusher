"""Finding a screen again after its IP address changed.

Every screen is remembered by its Android ID (``settings get secure android_id``),
which survives reboots and IP changes, with its MAC addresses as a fallback.
When a screen is not at its saved address, the local /24 network around that
address is scanned for open adb ports, and each device found is asked for its
ID until the right one answers. Nothing on any device is changed: the only
commands sent are ``adb connect``, two read-only ``shell`` reads and
``adb disconnect``.
"""

from __future__ import annotations

import re
import socket
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import device_ops as ops

IDENTITY_CMD = ("settings get secure android_id; "
                "cat /sys/class/net/wlan0/address /sys/class/net/eth0/address 2>/dev/null")

_HEX_ID = re.compile(r"^[0-9a-f]{6,32}$")
_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
_IPV4 = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")

Probe = Callable[[str, int], bool]
Log = Callable[[str], None]


@dataclass
class Identity:
    android_id: str = ""
    macs: list = field(default_factory=list)

    @property
    def known(self) -> bool:
        return bool(self.android_id or self.macs)

    def matches(self, android_id: str, macs: list) -> bool:
        """Same device? The Android ID decides when both sides have one, else a shared MAC."""
        if self.android_id and android_id:
            return self.android_id == android_id
        return bool(set(self.macs) & set(macs))


def parse_identity(output: str) -> Identity:
    ident = Identity()
    for line in output.splitlines():
        v = line.strip().lower()
        if _MAC.match(v):
            if v != "00:00:00:00:00:00" and v not in ident.macs:
                ident.macs.append(v)
        elif not ident.android_id and _HEX_ID.match(v):
            ident.android_id = v
    return ident


def read_identity(adb, serial: str) -> Identity:
    return parse_identity(adb.shell(serial, IDENTITY_CMD, timeout=10).stdout)


def split_address(address: str) -> tuple[str, int]:
    serial = ops.serial_for(address)
    host, _, port = serial.rpartition(":")
    return host, int(port) if port.isdigit() else ops.DEFAULT_ADB_PORT


def subnet_hosts(host: str) -> list[str]:
    """All addresses of the /24 network around ``host``, nearest first."""
    m = _IPV4.match(host)
    if not m:
        return []
    a, b, c, d = (int(x) for x in m.groups())
    if max(a, b, c, d) > 255:
        return []
    return [f"{a}.{b}.{c}.{n}" for n in sorted(range(1, 255), key=lambda n: (abs(n - d), n))]


def tcp_open(host: str, port: int, timeout: float = 0.7) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def scan(hosts: list[str], port: int, probe: Probe = tcp_open, workers: int = 64) -> list[str]:
    """Hosts with ``port`` open, in the order given."""
    if not hosts:
        return []
    with ThreadPoolExecutor(max_workers=min(workers, len(hosts))) as pool:
        results = list(pool.map(lambda h: probe(h, port), hosts))
    return [h for h, ok in zip(hosts, results) if ok]


@dataclass
class FindResult:
    status: str                 # "same" | "moved" | "not_found" | "no_id" | "not_network"
    address: str = ""           # where the screen is now (same or new)
    message: str = ""
    identity: Optional[Identity] = None
    others: list = field(default_factory=list)   # other adb devices seen while scanning


def _connect(adb, serial: str, log: Log) -> bool:
    res = adb.connect(serial, timeout=8)
    ok, _ = ops.parse_connect(res.output)
    if ok:
        ok = adb.get_state(serial, timeout=8).stdout.strip() == "device"
    log(f"$ adb connect {serial}  →  {'ok' if ok else res.output.strip() or 'failed'}")
    return ok


def find_screen(adb, address: str, saved: Identity, log: Log = lambda _: None,
                probe: Probe = tcp_open, keep: Callable[[str], bool] = lambda _: False) -> FindResult:
    """Locate the screen identified by ``saved``, starting at ``address``.

    ``keep(serial)`` says whether a non-matching device found while scanning
    should stay connected (because another screen in the list uses it).
    """
    if not ops.is_network_address(address):
        return FindResult("not_network", address, "Not a network address; nothing to look for.")
    host, port = split_address(address)
    serial = f"{host}:{port}"

    log(f"Checking {serial}")
    if _connect(adb, serial, log):
        ident = read_identity(adb, serial)
        log(f"  ID {ident.android_id or '?'}  MAC {', '.join(ident.macs) or '?'}")
        if not saved.known:
            return FindResult("same", address, "Reached the screen; its ID is now saved.", ident)
        if saved.matches(ident.android_id, ident.macs):
            return FindResult("same", address, "Same IP, no change.", ident)
        log("  A different device answers at this address.")
        if not keep(serial):
            adb.disconnect(serial)
    elif not saved.known:
        return FindResult("no_id", address,
                          "Offline, and its ID was never saved, so it can't be recognised elsewhere. "
                          "Find its new IP on the screen and set it with Edit.")

    hosts = [h for h in subnet_hosts(host) if h != host]
    if not hosts:
        return FindResult("not_found", address, f"{host} is not an IPv4 address; can't search around it.")
    net = host.rsplit(".", 1)[0] + ".x"
    log(f"Searching {net} for adb devices on port {port}…")
    open_hosts = scan(hosts, port, probe)
    log(f"  {len(open_hosts)} found: {', '.join(open_hosts) or 'none'}")

    if not saved.known:
        return FindResult("no_id", address,
                          "A different device is at this address, and this screen's ID was never saved. "
                          f"adb devices on {net}: {', '.join(open_hosts) or 'none'}.", others=open_hosts)

    others = []
    for h in open_hosts:
        cand = f"{h}:{port}"
        if not _connect(adb, cand, log):
            continue
        ident = read_identity(adb, cand)
        if saved.matches(ident.android_id, ident.macs):
            new_address = h if ":" not in address else cand
            return FindResult("moved", new_address, f"Found at {new_address} (was {address}).", ident, others)
        others.append(h)
        if not keep(cand):
            adb.disconnect(cand)
    return FindResult("not_found", address,
                      f"Not found on {net}. Checked {len(open_hosts)} adb device(s). The screen may be off, "
                      f"or on a different network now.", others=others)
