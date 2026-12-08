#!/usr/bin/env python3
"""KEEP RuView nodes: add an ESP32 sensing node to Home Assistant in one step.

    add      plug a node in by USB, pick its room, and it is flashed, configured,
             found in Home Assistant and filed under that room
    assign   put an already-running node in a room (or move it)
    list     every RuView node Home Assistant knows, with room, state and signal
    monitor  show a node's serial log, with plain-English findings

Works on Windows, Linux and macOS with Python 3.10+. Use Add-RuViewNode.ps1 (Windows)
or add-ruview-node.sh, which set up the Python packages first.

Naming contract with the KEEP Hearth dashboard (keep_rooms.yaml):
    device      "RuView <Room> node <N>", in area <room>
    entities    <domain>.ruview_<area_id>_node<N>_<key>, e.g. binary_sensor.ruview_lounge_node3_presence
    room        binary_sensor.ruview_<area_id>_presence is built by keep_rooms.yaml from all nodes
                in that area, so a room can have any number of nodes.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import getpass
import hashlib
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

TOOL_VERSION = "1.0.0"
RELEASES = "https://github.com/ruvnet/RuView/releases/download"
UDP_PORT = 5005
NODE_ID_MAX = 255  # the firmware stores node_id as u8
RUVIEW_MODEL = "RuView WiFi Sensing"
IDENT_RE = re.compile(r"^wifi_densepose_(?P<client>.+)-node(?P<node>\d+)$")
# Analytics written for elder care. They raise "problem" alerts on ordinary family
# behaviour, so a new node gets them disabled. --all-entities keeps them.
NOISY_KEYS = ("elderly_inactivity_anomaly", "possible_distress", "no_movement", "fall_risk_elevated")
FLASH_PARTS = (("bootloader", 0x0), ("partitions", 0x8000), ("otadata", 0xF000), ("app", 0x20000))


# ----------------------------------------------------------------- firmware catalogue
@dataclass(frozen=True)
class Bundle:
    version: str
    asset: str
    sha256: str  # of the downloaded asset, checked against the release's own SHA256SUMS.txt on 2026-12-07
    chip: str  # esptool chip name
    flash_mb: int  # flash layout the bundle is built for
    files: dict = field(default_factory=dict)  # role -> file name inside the bundle


_STD = {"bootloader": "bootloader.bin", "partitions": "partition-table.bin",
        "otadata": "ota_data_initial.bin", "app": "esp32-csi-node.bin"}
CATALOGUE = {
    # 0.8.8: the stable release with measured S3 and C6 transport runs.
    "0.8.8": [
        Bundle("0.8.8", "esp32-csi-node-v0.8.8-s3-4mb-flash-bundle.zip",
               "3862ece2fa83c0ec4bb62b718c85d4f613e0221667577b3daf164e46a39d1c8b", "esp32s3", 4, _STD),
        Bundle("0.8.8", "esp32-csi-node-v0.8.8-s3-8mb-flash-bundle.zip",
               "132d3d4fe3f23625eccbf6b4c2f404b31cb94f754bb2638d98cf2d0f65f8de46", "esp32s3", 8, _STD),
        Bundle("0.8.8", "esp32-csi-node-v0.8.8-c6-4mb-flash-bundle.zip",
               "cbcaa1564d9fe71f0eda1d6a1fad0e63fe5cb54a8cc5cf97b24f82af786d55d5", "esp32c6", 4, _STD),
    ],
    # 0.8.16: prerelease (CI-built, not physically qualified upstream).
    "0.8.16": [
        Bundle("0.8.16", "esp32-csi-node-firmware-4mb.tar.gz",
               "d9305ff9c9e9d0d736eb06c166c82e73a0aeef5c2377c63daff74426f9ceb53c", "esp32s3", 4,
               {**_STD, "partitions": "partition-table-4mb.bin", "app": "esp32-csi-node-4mb.bin"}),
        Bundle("0.8.16", "esp32-csi-node-firmware-8mb.tar.gz",
               "75b4d274a90bb9a25f995b6a4a5bdae479116ad52886a696f9f904c2521afccc", "esp32s3", 8, _STD),
        Bundle("0.8.16", "esp32-csi-node-firmware-c6-4mb.tar.gz",
               "7b8bf7040767bfcb7b7c9a73e32b4584620eae5210d0355885b7074e4f74b7a6", "esp32c6", 4,
               {**_STD, "partitions": "partition-table-c6.bin", "app": "esp32-csi-node-c6.bin"}),
    ],
}
DEFAULT_FIRMWARE = "0.8.8"
UNSUPPORTED_CHIPS = {
    "ESP32": "the original ESP32",
    "ESP32-S2": "ESP32-S2",
    "ESP32-C2": "ESP32-C2",
    "ESP32-C3": "ESP32-C3",
    "ESP32-C5": "ESP32-C5 (upstream support is still a candidate)",
    "ESP32-H2": "ESP32-H2 (no WiFi)",
    "ESP32-P4": "ESP32-P4 (no WiFi radio)",
}


class ToolError(Exception):
    """A problem the user can act on. The message says what to do."""


def say(msg: str = "") -> None:
    print(msg, flush=True)


def step(msg: str) -> None:
    say(f"\n== {msg}")


def ok(msg: str) -> None:
    say(f"   OK  {msg}")


def warn(msg: str) -> None:
    say(f"   !!  {msg}")


# ----------------------------------------------------------------- pure helpers (unit tested)
def chip_key(chip_description: str) -> str:
    """'ESP32-S3 (QFN56) (revision v0.2)' -> 'ESP32-S3'."""
    return chip_description.split("(")[0].strip().upper()


def esptool_chip(chip: str) -> str:
    return chip_key(chip).replace("-", "").lower()


def pick_bundle(chip: str, flash_mb: int | None, version: str) -> Bundle:
    key = chip_key(chip)
    if key not in ("ESP32-S3", "ESP32-C6"):
        what = UNSUPPORTED_CHIPS.get(key, "the original ESP32" if re.match(r"ESP32-(D0|D2|PICO|U4|S0)", key) else key)
        raise ToolError(
            f"This board is {what}. RuView firmware runs on ESP32-S3 (best) or ESP32-C6 only. "
            f"Use an S3 board such as an ESP32-S3-DevKitC-1 or XIAO ESP32-S3.")
    if version not in CATALOGUE:
        raise ToolError(f"Unknown firmware {version}. Choose one of: {', '.join(CATALOGUE)}.")
    want = esptool_chip(key)
    options = [b for b in CATALOGUE[version] if b.chip == want]
    if not options:
        raise ToolError(f"No RuView {version} firmware for {key}.")
    if want == "esp32c6":
        if flash_mb is not None and flash_mb < 4:
            raise ToolError(f"This C6 has {flash_mb} MB of flash; RuView needs 4 MB.")
        return options[0]
    if flash_mb is None:
        raise ToolError("Couldn't read this board's flash size, so the right firmware can't be chosen.")
    if flash_mb >= 8:
        return next(b for b in options if b.flash_mb == 8)
    if flash_mb == 4:
        return next(b for b in options if b.flash_mb == 4)
    raise ToolError(f"This S3 has {flash_mb} MB of flash; RuView needs 4 MB or more.")


def flash_mb_from_size(size: str | None) -> int | None:
    """esptool's '8MB' / '16MB' / '4MB' -> 8 / 16 / 4."""
    if not size:
        return None
    m = re.match(r"^(\d+)\s*MB$", size.strip(), re.I)
    return int(m.group(1)) if m else None


def parse_partition_table(data: bytes) -> dict:
    """ESP-IDF partition table -> {name: (offset, size)}."""
    out = {}
    for i in range(0, len(data) - 31, 32):
        e = data[i:i + 32]
        if e[:2] != b"\xaa\x50":
            break
        offset, size = struct.unpack("<II", e[4:12])
        out[e[12:28].split(b"\0")[0].decode("ascii", "replace")] = (offset, size)
    return out


def nvs_csv(ssid: str, password: str, target_ip: str, node_id: int, target_port: int = UDP_PORT) -> str:
    """The csi_cfg namespace the RuView firmware reads at boot (same keys as provision.py)."""
    if not 1 <= len(ssid.encode()) <= 32:
        raise ToolError("The WiFi name must be 1 to 32 bytes.")
    if not 8 <= len(password.encode()) <= 63:
        raise ToolError("The WiFi password must be 8 to 63 characters (WPA2/WPA3 personal).")
    if not 0 <= node_id <= NODE_ID_MAX:
        raise ToolError(f"Node number must be 0 to {NODE_ID_MAX}.")
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["key", "type", "encoding", "value"])
    w.writerow(["csi_cfg", "namespace", "", ""])
    w.writerow(["ssid", "data", "string", ssid])
    w.writerow(["password", "data", "string", password])
    w.writerow(["target_ip", "data", "string", target_ip])
    w.writerow(["target_port", "data", "u16", str(target_port)])
    w.writerow(["node_id", "data", "u8", str(node_id)])
    return buf.getvalue()


def node_of_identifiers(identifiers) -> tuple[str, int] | None:
    """Device registry identifiers -> (client id, node number) for a RuView node."""
    for ident in identifiers or []:
        if len(ident) == 2 and ident[0] == "mqtt":
            m = IDENT_RE.match(str(ident[1]))
            if m:
                return m.group("client"), int(m.group("node"))
    return None


def entity_key(unique_id: str, node: int) -> str | None:
    """'wifi_densepose_wifi-densepose-39ece56c-node3_presence' -> 'presence'."""
    marker = f"-node{node}_"
    if marker not in unique_id:
        return None
    key = unique_id.rsplit(marker, 1)[1]
    return key if re.fullmatch(r"[a-z0-9_]+", key) else None


def new_entity_id(entity_id: str, area: str, node: int, key: str) -> str:
    return f"{entity_id.split('.', 1)[0]}.ruview_{area}_node{node}_{key}"


def next_node_id(used: set[int]) -> int:
    for n in range(1, NODE_ID_MAX + 1):
        if n not in used:
            return n
    raise ToolError("All 255 node numbers are in use.")


def lan_ip_for(url: str) -> str:
    """The IPv4 address nodes send to: Home Assistant's host from its URL."""
    host = urlparse(url).hostname
    if not host:
        raise ToolError(f"'{url}' isn't a valid Home Assistant URL.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            ip = ipaddress.ip_address(socket.gethostbyname(host))
        except OSError:
            raise ToolError(f"Couldn't resolve {host}. Use Home Assistant's IP address in the URL.") from None
    if ip.version != 4 or not ip.is_private:
        raise ToolError(f"{ip} isn't a private IPv4 address; nodes must send to Home Assistant on your LAN.")
    return str(ip)


WIFI_REASONS = {
    2: "the router rejected the login (wrong password?)",
    15: "the WiFi password was refused (4-way handshake timed out)",
    201: "the WiFi network wasn't found (wrong name, or it's 5 GHz only)",
    202: "the WiFi password was refused",
    203: "the router refused the connection",
    204: "the WiFi password was refused (handshake timed out)",
    205: "the connection to the router failed",
    210: "no network with compatible security was found",
    211: "no network with compatible security was found",
}


@dataclass
class BootReport:
    version: str | None = None
    node_id: int | None = None
    target_ip: str | None = None
    target_port: int | None = None
    ip: str | None = None
    wifi_reasons: list = field(default_factory=list)
    yields: list = field(default_factory=list)
    panic: str | None = None

    def feed(self, line: str) -> None:
        if m := re.search(r"App version:\s+(\S+)", line):
            self.version = m.group(1)
        if m := re.search(r"node_id=(\d+)", line):
            self.node_id = int(m.group(1))
        if m := re.search(r"target_ip=(\d+\.\d+\.\d+\.\d+)", line):
            self.target_ip = m.group(1)
        if m := re.search(r"target_port=(\d+)", line):
            self.target_port = int(m.group(1))
        if m := re.search(r"Got IP:\s*(\d+\.\d+\.\d+\.\d+)", line):
            self.ip = m.group(1)
        if m := re.search(r"WiFi disconnected, reason=(\d+)", line):
            self.wifi_reasons.append(int(m.group(1)))
        if m := re.search(r"\byield=(\d+)pps", line):
            self.yields.append(int(m.group(1)))
        if re.search(r"Guru Meditation|abort\(\) was called|Backtrace:", line) and not self.panic:
            self.panic = line.strip()

    def findings(self) -> list[tuple[bool, str]]:
        out = []
        if self.version:
            out.append((True, f"firmware {self.version} is running"))
        if self.node_id is not None:
            out.append((True, f"node number {self.node_id}"))
        if self.target_ip:
            port = f":{self.target_port}" if self.target_port else ""
            out.append((True, f"sending to {self.target_ip}{port}"))
        if self.ip:
            out.append((True, f"joined WiFi as {self.ip}"))
        elif self.wifi_reasons:
            r = self.wifi_reasons[-1]
            out.append((False, f"not on WiFi: {WIFI_REASONS.get(r, f'reason code {r}')}"))
        if self.yields:
            best = max(self.yields[-5:])
            if best == 0:
                out.append((False, "WiFi sensing is producing 0 frames/s. On a bare 8 MB board this means the "
                                   "display build was used; see the README."))
            else:
                out.append((True, f"WiFi sensing at {best} frames/s"))
        if self.panic:
            out.append((False, f"the node crashed: {self.panic[:120]}"))
        return out


# ----------------------------------------------------------------- settings and secrets
def config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "KEEP" / "ruview-nodes"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "keep" / "ruview-nodes"


def cache_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "KEEP" / "ruview-nodes" / "firmware"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "keep" / "ruview-nodes"


def write_private(path: Path, text: str) -> None:
    """Owner-only file. On Windows the user profile's ACL already limits it to this user."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        os.chmod(path.parent, 0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)
    if sys.platform != "win32":
        os.chmod(path, 0o600)


def read_secret(path: Path) -> str | None:
    if not path.is_file():
        return None
    if sys.platform != "win32" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ToolError(f"{path} can be read by other users. Run: chmod 600 '{path}'")
    value = path.read_text(encoding="utf-8").strip()
    return value or None


class Settings:
    def __init__(self, root: Path):
        self.root = root
        self.file = root / "settings.json"
        self.data = json.loads(self.file.read_text(encoding="utf-8")) if self.file.is_file() else {}
        self.data.setdefault("nodes", {})

    def save(self) -> None:
        write_private(self.file, json.dumps(self.data, indent=2, sort_keys=True) + "\n")

    @property
    def token_file(self) -> Path:
        return self.root / "ha-token.txt"

    @property
    def wifi_file(self) -> Path:
        return self.root / "wifi-password.txt"

    def remember_node(self, node: int, **info) -> None:
        self.data["nodes"][str(node)] = {**self.data["nodes"].get(str(node), {}), **info}
        self.save()

    def node_for_mac(self, mac: str) -> int | None:
        for n, info in self.data["nodes"].items():
            if info.get("mac") == mac:
                return int(n)
        return None


def ask(prompt: str, default: str | None = None) -> str:
    if not sys.stdin.isatty():
        if default is not None:
            return default
        raise ToolError(f"'{prompt}' needs an answer; run this in a terminal or pass it as an option.")
    shown = f" [{default}]" if default else ""
    value = input(f"   {prompt}{shown}: ").strip()
    return value or (default or "")


def ask_yes(prompt: str, assume: bool) -> bool:
    if assume:
        return True
    return ask(f"{prompt} (y/n)", "n").lower().startswith("y")


def ask_secret(prompt: str) -> str:
    if not sys.stdin.isatty():
        raise ToolError(f"{prompt} is needed; run this in a terminal once so it can be saved.")
    return getpass.getpass(f"   {prompt}: ").strip()


# ----------------------------------------------------------------- Home Assistant
class HomeAssistant:
    def __init__(self, url: str, token: str, ws_url: str | None = None):
        self.url = url.rstrip("/")
        self.token = token
        self.ws_url = ws_url  # e.g. ws://supervisor/core/websocket from inside an HA app
        self.session = None
        self.ws = None
        self.n = 0

    async def __aenter__(self):
        import aiohttp
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        try:
            await self._connect()
        except BaseException:
            await self.close()
            raise
        return self

    async def _connect(self):
        ws_url = self.ws_url or (self.url.replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/api/websocket")
        try:
            self.ws = await self.session.ws_connect(ws_url, heartbeat=25, max_msg_size=64 * 1024 * 1024)
            await self.ws.receive_json()
            await self.ws.send_json({"type": "auth", "access_token": self.token})
            msg = await self.ws.receive_json()
        except Exception as exc:  # aiohttp raises several types; all mean "can't reach HA"
            raise ToolError(f"Can't reach Home Assistant at {self.url} ({exc}). Is the address right?") from None
        if msg.get("type") != "auth_ok":
            raise ToolError("Home Assistant refused the access token. Make a new long-lived token in your "
                            "HA profile (Security tab) and run with --new-token.")
        self.n = 0

    async def __aexit__(self, *exc):
        await self.close()

    async def close(self):
        if self.ws is not None:
            await self.ws.close()
        if self.session is not None:
            await self.session.close()

    async def call(self, msg_type: str, **payload):
        # Flashing and prompts can keep this connection idle for minutes; reconnect once if HA dropped it.
        for attempt in (1, 2):
            try:
                self.n += 1
                await self.ws.send_json({"id": self.n, "type": msg_type, **payload})
                while True:
                    m = await self.ws.receive_json()
                    if m.get("id") == self.n and m.get("type") == "result":
                        break
                break
            except (ConnectionError, RuntimeError, TypeError, ValueError, asyncio.TimeoutError):
                if attempt == 2:
                    raise ToolError("Lost the connection to Home Assistant. Run the same command again.") from None
                await self._connect()
        if not m.get("success"):
            err = m.get("error", {})
            raise ToolError(f"Home Assistant said no to {msg_type}: {err.get('message', err)}")
        return m.get("result")

    async def areas(self) -> list[dict]:
        return sorted(await self.call("config/area_registry/list"), key=lambda a: a["name"].lower())

    async def nodes(self) -> list[dict]:
        """Every RuView node device: {device, client, node, entities}."""
        devices = await self.call("config/device_registry/list")
        entities = await self.call("config/entity_registry/list")
        by_dev = {}
        for e in entities:
            if e.get("device_id"):
                by_dev.setdefault(e["device_id"], []).append(e)
        out = []
        for d in devices:
            ident = node_of_identifiers(d.get("identifiers"))
            if ident and (d.get("model") in (None, RUVIEW_MODEL)):
                out.append({"device": d, "client": ident[0], "node": ident[1],
                            "entities": by_dev.get(d["id"], [])})
        # The RuView app's MQTT client id is part of every device id. It changes only if the app is
        # reinstalled, which leaves the old devices behind; the newest client is the live one.
        newest = max(out, key=lambda x: x["device"].get("created_at") or 0)["client"] if out else None
        for x in out:
            x["current"] = x["client"] == newest
        return sorted(out, key=lambda x: (x["node"], not x["current"]))

    async def retire_duplicates(self, node: dict) -> list[str]:
        """Remove devices for the same node number left by an earlier RuView app install."""
        gone = []
        for x in await self.nodes():
            if x["node"] == node["node"] and x["client"] != node["client"]:
                for entry in x["device"].get("config_entries") or []:
                    await self.call("config/device_registry/remove_config_entry",
                                    device_id=x["device"]["id"], config_entry_id=entry)
                gone.append(x["device"].get("name_by_user") or x["device"].get("name") or x["device"]["id"])
        return gone

    async def states(self) -> dict:
        return {s["entity_id"]: s for s in await self.call("get_states")}

    async def ruview_app(self) -> dict | None:
        """The RuView app's info from the Supervisor, or None when that API isn't available."""
        try:
            addons = await self.call("supervisor/api", endpoint="/addons", method="get")
        except ToolError:
            return None
        for a in (addons or {}).get("addons", []):
            if "ruview" in a.get("slug", "").lower() or "ruview" in (a.get("name") or "").lower():
                try:
                    return await self.call("supervisor/api", endpoint=f"/addons/{a['slug']}/info", method="get")
                except ToolError:
                    return a
        return {}

    async def file_node(self, node: dict, area: dict, all_entities: bool) -> list[str]:
        """Put a node in a room: device name and area, entity IDs, quiet analytics off."""
        n, area_id = node["node"], area["area_id"]
        # A device this tool hasn't filed yet was just discovered: that's when the noisy entities go off.
        first_time = not (node["device"].get("name_by_user") or "").startswith("RuView ")
        await self.call("config/device_registry/update", device_id=node["device"]["id"],
                        area_id=area_id, name_by_user=f"RuView {area['name']} node {n}")
        moved = []
        for e in node["entities"]:
            key = entity_key(e.get("unique_id", ""), n)
            if not key:
                continue
            change = {}
            target = new_entity_id(e["entity_id"], area_id, n, key)
            if e["entity_id"] != target:
                change["new_entity_id"] = target
            if first_time and key in NOISY_KEYS and not all_entities and not e.get("disabled_by"):
                change["disabled_by"] = "user"
            if change:
                await self.call("config/entity_registry/update", entity_id=e["entity_id"], **change)
            moved.append(target)
        return moved


def make_token(settings: Settings, new: bool) -> str:
    token = None if new else read_secret(settings.token_file)
    if token:
        return token
    say("   Home Assistant needs a long-lived access token: in HA open your profile > Security >")
    say("   Long-lived access tokens > Create token, then paste it here (it won't show).")
    token = ask_secret("Access token")
    if not token:
        raise ToolError("No token entered.")
    write_private(settings.token_file, token + "\n")
    ok(f"token saved for next time ({settings.token_file})")
    return token


async def choose_area(ha: HomeAssistant, wanted: str | None) -> dict:
    areas = await ha.areas()
    if not areas:
        raise ToolError("Home Assistant has no areas yet. Create your rooms under Settings > Areas first.")
    if wanted:
        w = wanted.strip().lower()
        for a in areas:
            if w in (a["area_id"].lower(), a["name"].lower()):
                return a
        raise ToolError(f"No area called '{wanted}'. Areas: {', '.join(a['name'] for a in areas)}.")
    say("   Which room is this node going in?")
    for i, a in enumerate(areas, 1):
        say(f"     {i:2}. {a['name']}")
    while True:
        pick = ask("Room number")
        if pick.isdigit() and 1 <= int(pick) <= len(areas):
            return areas[int(pick) - 1]
        say("   Type one of the numbers above.")


async def wait_for_node(ha: HomeAssistant, node: int, timeout: float) -> dict | None:
    deadline = time.monotonic() + timeout
    while True:
        for x in await ha.nodes():
            if x["node"] == node and x["current"] and x["entities"]:
                return x
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(3)


async def report_live(ha: HomeAssistant, area_id: str, node: int, timeout: float) -> bool:
    presence = f"binary_sensor.ruview_{area_id}_node{node}_presence"
    rssi = f"sensor.ruview_{area_id}_node{node}_rssi"
    deadline = time.monotonic() + timeout
    while True:
        st = await ha.states()
        p = st.get(presence, {}).get("state")
        if p not in (None, "unavailable", "unknown"):
            sig = st.get(rssi, {}).get("state")
            sig_text = f", signal {sig} dBm" if sig not in (None, "unavailable", "unknown") else ""
            ok(f"live in Home Assistant: presence {'detected' if p == 'on' else 'clear'}{sig_text}")
            room_id = f"binary_sensor.ruview_{area_id}_presence"
            room = st.get(room_id)
            for _ in range(10):  # the KEEP refresh automation recalculates rooms 2 s after a registry change
                if not room or room["state"] not in ("unavailable", "unknown"):
                    break
                await asyncio.sleep(2)
                room = (await ha.states()).get(room_id)
            if room and room["state"] not in ("unavailable", "unknown"):
                ok(f"room sensor {room_id} is {room['state']} "
                   f"({room['attributes'].get('nodes_online', '?')} node(s) live)")
            elif room:
                warn(f"{room_id} is still {room['state']}; it counts a node once its readings are under "
                     f"2.5 minutes old, so give it a minute")
            else:
                warn(f"{room_id} doesn't exist: copy the regenerated keep_rooms.yaml from the KEEP Hearth "
                     f"pack into /config/packages and restart Home Assistant")
            return True
        if time.monotonic() >= deadline:
            warn(f"{presence} is still {p or 'missing'}; the node registered but isn't reporting. "
                 f"Check the RuView app log.")
            return False
        await asyncio.sleep(3)


# ----------------------------------------------------------------- firmware
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_bundle(bundle: Bundle, local: Path | None = None) -> Path:
    """Download (or use a local copy of) a firmware bundle, check it, unpack it. Returns the folder."""
    cache = cache_dir() / bundle.version
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / bundle.asset
    if local is not None:
        shutil.copyfile(local, archive)
    if not archive.is_file() or sha256_file(archive) != bundle.sha256:
        url = f"{RELEASES}/v{bundle.version}-esp32/{bundle.asset}"
        say(f"   downloading {bundle.asset}")
        tmp = archive.with_suffix(".part")
        try:
            with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f)
        except OSError as exc:
            raise ToolError(f"Couldn't download the firmware ({exc}). Check this PC's internet, or pass "
                            f"--bundle with the file from {RELEASES}/v{bundle.version}-esp32/") from None
        os.replace(tmp, archive)
    got = sha256_file(archive)
    if got != bundle.sha256:
        archive.unlink(missing_ok=True)
        raise ToolError(f"The firmware download doesn't match its published checksum ({got[:12]}...). "
                        f"Not flashing it.")
    out = cache / re.sub(r"\.(zip|tar\.gz)$", "", bundle.asset)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir()
    if bundle.asset.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for m in z.infolist():
                name = Path(m.filename).name
                if name and not m.is_dir():
                    (out / name).write_bytes(z.read(m))
    else:
        with tarfile.open(archive) as t:
            for m in t.getmembers():
                name = Path(m.name).name
                if name and m.isfile():
                    (out / name).write_bytes(t.extractfile(m).read())
    sums = out / "SHA256SUMS.txt"
    if not sums.is_file():
        raise ToolError(f"{bundle.asset} has no SHA256SUMS.txt; not flashing it.")
    listed = {}
    for line in sums.read_text().splitlines():
        parts = line.split()
        if len(parts) == 2:
            listed[parts[1].lstrip("*").lstrip("./")] = parts[0]
    for role, name in bundle.files.items():
        f = out / name
        if not f.is_file():
            raise ToolError(f"{bundle.asset} is missing {name}; not flashing it.")
        if listed.get(name) != sha256_file(f):
            raise ToolError(f"{name} in {bundle.asset} doesn't match the bundle's checksum list; not flashing it.")
    return out


def build_nvs(csv_text: str, size: int, workdir: Path) -> Path:
    src, out = workdir / "nvs.csv", workdir / "nvs.bin"
    fd = os.open(src, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(csv_text)
    try:
        r = subprocess.run([sys.executable, "-m", "esp_idf_nvs_partition_gen", "generate",
                            str(src), str(out), hex(size)], capture_output=True, text=True, timeout=60)
    finally:
        src.unlink(missing_ok=True)  # it holds the WiFi password
    if r.returncode != 0 or not out.is_file():
        raise ToolError("Couldn't build the node's settings image (esp-idf-nvs-partition-gen): "
                        + (r.stderr or r.stdout).strip()[-300:])
    return out


@dataclass
class Board:
    port: str
    chip: str
    mac: str
    flash_mb: int | None


def detect_board(port: str, before: str) -> Board:
    from esptool.cmds import attach_flash, detect_chip, detect_flash_size, run_stub
    try:
        with detect_chip(port, connect_mode=before) as esp:
            chip = esp.get_chip_description()
            mac = ":".join(f"{b:02x}" for b in esp.read_mac())
            esp = run_stub(esp)
            attach_flash(esp)
            size = detect_flash_size(esp)
            if before != "no-reset":
                esp.hard_reset()
    except Exception as exc:  # esptool raises FatalError/SerialException/OSError
        raise ToolError(f"Couldn't talk to the board on {port} ({exc}). Unplug it, plug it back in, and if it "
                        f"still fails hold BOOT while plugging in.") from None
    return Board(port, chip, mac, flash_mb_from_size(size))


def find_ports() -> list[tuple[str, str]]:
    from serial.tools import list_ports
    espressif = {0x303A: "ESP32 native USB", 0x10C4: "CP210x USB-serial", 0x1A86: "CH34x USB-serial",
                 0x0403: "FTDI USB-serial"}
    out = []
    for p in list_ports.comports():
        if p.vid in espressif:
            out.append((p.device, f"{espressif[p.vid]} {p.description or ''}".strip()))
    return out


def choose_port(port: str | None) -> str:
    if port:
        return port
    ports = find_ports()
    if not ports:
        raise ToolError("No ESP32 found on USB. Plug the node in with a data cable (not a charge-only one). "
                        "CP210x boards on Windows need the Silicon Labs driver.")
    if len(ports) == 1:
        ok(f"found {ports[0][0]} ({ports[0][1]})")
        return ports[0][0]
    say("   More than one board is plugged in:")
    for i, (dev, desc) in enumerate(ports, 1):
        say(f"     {i}. {dev}  {desc}")
    while True:
        pick = ask("Which one")
        if pick.isdigit() and 1 <= int(pick) <= len(ports):
            return ports[int(pick) - 1][0]


def flash(board: Board, files: list[tuple[int, Path]], before: str, after: str) -> None:
    cmd = [sys.executable, "-m", "esptool", "--chip", esptool_chip(board.chip), "--port", board.port,
           "--baud", "460800", "--before", before, "--after", after, "write-flash"]
    for addr, path in files:
        cmd += [hex(addr), str(path)]
    r = subprocess.run(cmd)
    if r.returncode != 0:
        raise ToolError("Flashing failed. Unplug and replug the node, then run this again. If it keeps failing, "
                        "hold BOOT while plugging it in.")


def monitor(port: str, seconds: float, echo: bool, stop_when_live: bool = True) -> BootReport:
    import serial
    rep = BootReport()
    deadline = time.monotonic() + seconds
    ser = None
    buf = b""
    while time.monotonic() < deadline:
        if ser is None:
            try:
                ser = serial.serial_for_url(port, do_not_open=True, baudrate=115200, timeout=0.5)
                ser.dtr = False  # don't hold the chip in reset or boot mode
                ser.rts = False
                ser.open()
            except (serial.SerialException, OSError, ValueError):
                ser = None
                time.sleep(0.5)  # native-USB boards re-enumerate after a reset
                continue
        try:
            chunk = ser.read(4096)
        except (serial.SerialException, OSError):
            ser.close()
            ser = None
            continue
        buf += chunk
        *lines, buf = buf.split(b"\n")
        for raw in lines:
            line = re.sub(r"\x1b\[[0-9;]*m", "", raw.decode("utf-8", "replace")).rstrip()
            rep.feed(line)
            if echo:
                say("   | " + line)
        if stop_when_live and rep.ip and len(rep.yields) >= 3:
            break
        if rep.panic:
            break
    if ser is not None:
        ser.close()
    return rep


def print_findings(rep: BootReport) -> bool:
    good = True
    found = rep.findings()
    if not found:
        warn("nothing useful came over USB (that's normal on some boards; Home Assistant is the real check)")
    for fine, text in found:
        (ok if fine else warn)(text)
        good = good and fine
    return good


# ----------------------------------------------------------------- commands
async def cmd_add(a, settings: Settings) -> int:
    step("Home Assistant")
    ha_url = a.ha_url or settings.data.get("ha_url") or ask("Home Assistant address", "http://192.168.1.143")
    target_ip = lan_ip_for(ha_url)
    token = make_token(settings, a.new_token)
    async with HomeAssistant(ha_url, token) as ha:
        settings.data["ha_url"] = ha_url
        settings.save()
        ok(f"connected to {ha_url}")
        app = await ha.ruview_app()
        if app is None:
            warn("couldn't check the RuView app (no Supervisor API); make sure it's installed and running")
        elif not app:
            raise ToolError("The RuView app isn't installed. In HA: Settings > Apps > App store > Repositories, add "
                            "https://github.com/thotsl4yer69/RuView#ha-app, then install and start RuView.")
        elif app.get("state") != "started":
            raise ToolError("The RuView app is installed but not running. Start it in Settings > Apps > RuView.")
        else:
            ok(f"RuView app {app.get('version', '')} is running".replace("  ", " "))
        known = await ha.nodes()
        area = await choose_area(ha, a.room)
        ok(f"room: {area['name']}")

        step("The node")
        port = await asyncio.to_thread(choose_port, a.port)
        board = await asyncio.to_thread(detect_board, port, a.before)
        ok(f"{chip_key(board.chip)} with {board.flash_mb or '?'} MB flash, MAC {board.mac}")
        bundle = pick_bundle(board.chip, board.flash_mb, a.firmware)

        used = {x["node"] for x in known} | {int(n) for n in settings.data["nodes"]}
        same_board = settings.node_for_mac(board.mac)
        if a.node_id is not None:
            node = a.node_id
        elif same_board is not None:
            node = same_board
            ok(f"this board was node {node} before; keeping that number")
        else:
            node = next_node_id(used)
        if not 1 <= node <= NODE_ID_MAX:
            raise ToolError(f"Node number must be 1 to {NODE_ID_MAX}.")
        if a.node_id is not None and node in {x["node"] for x in known} and node != same_board:
            warn(f"node {node} already exists in Home Assistant; this board will take over that node")
        ok(f"this will be node {node}")

        step("WiFi")
        ssid = a.ssid or settings.data.get("wifi_ssid") or ask("WiFi name (2.4 GHz)")
        password = None if a.new_wifi_password else read_secret(settings.wifi_file)
        if not password:
            password = ask_secret(f"WiFi password for {ssid}")
            if ask_yes("Save the WiFi password on this PC for the next node", a.yes):
                write_private(settings.wifi_file, password + "\n")
                ok("saved")
        settings.data["wifi_ssid"] = ssid
        settings.save()
        csv_text = nvs_csv(ssid, password, target_ip, node)

        step(f"Firmware {bundle.version} for {chip_key(board.chip)} {bundle.flash_mb} MB")
        fw = await asyncio.to_thread(fetch_bundle, bundle, Path(a.bundle) if a.bundle else None)
        ok("download checked against the published checksums")
        table = parse_partition_table((fw / bundle.files["partitions"]).read_bytes())
        if "nvs" not in table:
            raise ToolError("The firmware's partition table has no settings (nvs) partition; not flashing it.")
        nvs_offset, nvs_size = table["nvs"]
        with tempfile.TemporaryDirectory(prefix="keep-ruview-") as tmp:
            nvs_bin = build_nvs(csv_text, nvs_size, Path(tmp))
            files = [(addr, fw / bundle.files[role]) for role, addr in FLASH_PARTS]
            files.insert(2, (nvs_offset, nvs_bin))
            if not a.no_flash:
                if not ask_yes(f"Flash {chip_key(board.chip)} on {port} as node {node} for {area['name']}"
                               f" (this replaces whatever is on it)", a.yes):
                    say("   Stopped. Nothing was written.")
                    return 1
                step("Flashing (about 30 seconds)")
                await asyncio.to_thread(flash, board, sorted(files), a.before, a.after)
            else:
                step("Writing settings only (--no-flash)")
                await asyncio.to_thread(flash, board, [(nvs_offset, nvs_bin)], a.before, a.after)
            ok("written")
        settings.remember_node(node, room=area["area_id"], mac=board.mac, chip=chip_key(board.chip),
                               firmware=bundle.version, flashed=datetime.now(timezone.utc).isoformat(timespec="seconds"))

        if not a.no_monitor:
            step("Starting up (watching the node's log)")
            rep = await asyncio.to_thread(monitor, port, a.monitor_seconds, a.verbose)
            print_findings(rep)
            if rep.ip and app and app.get("options"):
                nets = app["options"].get("udp_allow") or []
                inside = any(ipaddress.ip_address(rep.ip) in ipaddress.ip_network(n, strict=False)
                             for n in nets if _is_net(n))
                if not inside:
                    warn(f"{rep.ip} isn't in the RuView app's Allowed node addresses ({', '.join(nets) or 'none'}); "
                         f"add it in Settings > Apps > RuView > Configuration")

        step("Finding it in Home Assistant")
        found = await wait_for_node(ha, node, a.wait)
        if not found:
            raise ToolError(
                f"Node {node} didn't appear in Home Assistant within {int(a.wait)} s. Check: the node is on "
                f"WiFi (see above), the RuView app is running, Mosquitto is installed, and the node's address is "
                f"in the app's Allowed node addresses. Then run: assign {node} {area['area_id']}")
        for name in await ha.retire_duplicates(found):
            ok(f"removed '{name}', left over from an earlier RuView app install")
        moved = await ha.file_node(found, area, a.all_entities)
        ok(f"filed under {area['name']} as RuView {area['name']} node {node} ({len(moved)} entities)")
        await report_live(ha, area["area_id"], node, 60)
    say(f"\nDone. Node {node} is in {area['name']}. Unplug it and put it where it'll live; it keeps its settings.")
    return 0


def _is_net(text: str) -> bool:
    try:
        ipaddress.ip_network(text, strict=False)
        return True
    except ValueError:
        return False


async def cmd_assign(a, settings: Settings) -> int:
    ha_url = a.ha_url or settings.data.get("ha_url") or ask("Home Assistant address", "http://192.168.1.143")
    token = make_token(settings, a.new_token)
    async with HomeAssistant(ha_url, token) as ha:
        settings.data["ha_url"] = ha_url
        settings.save()
        found = await wait_for_node(ha, a.node, a.wait)
        if not found:
            raise ToolError(f"Home Assistant has no RuView node {a.node}. Run 'list' to see the nodes it has.")
        area = await choose_area(ha, a.room)
        for name in await ha.retire_duplicates(found):
            ok(f"removed '{name}', left over from an earlier RuView app install")
        moved = await ha.file_node(found, area, a.all_entities)
        settings.remember_node(a.node, room=area["area_id"])
        ok(f"node {a.node} is now RuView {area['name']} node {a.node} ({len(moved)} entities)")
        await report_live(ha, area["area_id"], a.node, 30)
    return 0


async def cmd_list(a, settings: Settings) -> int:
    ha_url = a.ha_url or settings.data.get("ha_url") or ask("Home Assistant address", "http://192.168.1.143")
    token = make_token(settings, a.new_token)
    async with HomeAssistant(ha_url, token) as ha:
        nodes, states = await ha.nodes(), await ha.states()
        areas = {x["area_id"]: x["name"] for x in await ha.areas()}
    if not nodes:
        say("Home Assistant has no RuView nodes yet.")
        return 0
    say(f"{'Node':<6}{'Room':<16}{'Presence':<12}{'Signal':<10}Last reading")
    now = datetime.now(timezone.utc)
    seen_all = (states.get("sensor.keep_ruview_data", {}).get("attributes") or {}).get("seen") or {}
    for x in nodes:
        ents = {entity_key(e.get("unique_id", ""), x["node"]): e["entity_id"] for e in x["entities"]}
        p = states.get(ents.get("presence", ""), {})
        r = states.get(ents.get("rssi", ""), {})
        seen = seen_all.get(str(x["node"]))
        age = "no reading yet" if seen_all else "(keep_rooms.yaml not installed)"
        if seen:
            mins = int((now - datetime.fromisoformat(seen + ":00+00:00")).total_seconds() // 60)
            age = "this minute" if mins <= 0 else f"{mins} min ago" + ("  << offline" if mins >= 3 else "")
        room = areas.get(x["device"].get("area_id"), "(no room)")
        if not x["current"]:
            say(f"{x['node']:<6}{room:<16}(left by an earlier app install; 'assign {x['node']} <room>' removes it)")
            continue
        pres = {"on": "detected", "off": "clear"}.get(p.get("state"), p.get("state", "?"))
        sig = f"{r['state']} dBm" if r.get("state") not in (None, "unavailable", "unknown") else "-"
        say(f"{x['node']:<6}{room:<16}{pres:<12}{sig:<10}{age}")
    return 0


def cmd_monitor(a, settings: Settings) -> int:
    port = choose_port(a.port)
    say(f"   watching {port} for {int(a.monitor_seconds)} s (Ctrl+C to stop)")
    rep = monitor(port, a.monitor_seconds, True, stop_when_live=False)
    return 0 if print_findings(rep) else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="keep_ruview_nodes", description=__doc__.split("\n\n")[0])
    p.add_argument("--version", action="version", version=TOOL_VERSION)
    sub = p.add_subparsers(dest="command")

    def ha_opts(sp):
        sp.add_argument("--ha-url", help="Home Assistant address, e.g. http://192.168.1.143")
        sp.add_argument("--new-token", action="store_true", help="ask for a new HA access token")
        sp.add_argument("--wait", type=float, default=180, help="seconds to wait for HA to see the node")
        sp.add_argument("--all-entities", action="store_true",
                        help="keep the elder-care analytics entities enabled")

    add = sub.add_parser("add", help="flash and add a node plugged in by USB")
    ha_opts(add)
    add.add_argument("--room", help="area name or id (otherwise you pick from a list)")
    add.add_argument("--port", help="serial port, e.g. COM5 (otherwise found automatically)")
    add.add_argument("--node-id", type=int, help="node number (otherwise the next free one)")
    add.add_argument("--ssid", help="WiFi name (remembered)")
    add.add_argument("--new-wifi-password", action="store_true", help="ask for the WiFi password again")
    add.add_argument("--firmware", default=DEFAULT_FIRMWARE, choices=sorted(CATALOGUE),
                     help=f"RuView firmware (default {DEFAULT_FIRMWARE}, the stable release)")
    add.add_argument("--bundle", help="use this downloaded firmware bundle file instead of downloading")
    add.add_argument("--no-flash", action="store_true", help="only write settings (node already has RuView firmware)")
    add.add_argument("--no-monitor", action="store_true", help="don't watch the node's log after flashing")
    add.add_argument("--monitor-seconds", type=float, default=45)
    add.add_argument("--verbose", action="store_true", help="show the node's log while watching it")
    add.add_argument("--yes", "-y", action="store_true", help="don't ask before flashing")
    add.add_argument("--before", default="default-reset", help=argparse.SUPPRESS)
    add.add_argument("--after", default="hard-reset", help=argparse.SUPPRESS)

    asg = sub.add_parser("assign", help="put a running node in a room, or move it")
    ha_opts(asg)
    asg.add_argument("node", type=int)
    asg.add_argument("room", nargs="?")

    lst = sub.add_parser("list", help="list the nodes Home Assistant knows")
    lst.add_argument("--ha-url")
    lst.add_argument("--new-token", action="store_true")

    mon = sub.add_parser("monitor", help="watch a node's USB log")
    mon.add_argument("--port")
    mon.add_argument("--monitor-seconds", type=float, default=60)
    return p


COMMANDS = ("add", "assign", "list", "monitor")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in COMMANDS and argv[0] not in ("-h", "--help", "--version")):
        argv = ["add", *argv]  # adding a node is the default
    args = build_parser().parse_args(argv)
    settings = Settings(Path(os.environ.get("KEEP_RUVIEW_CONFIG", "")) if os.environ.get("KEEP_RUVIEW_CONFIG")
                        else config_dir())
    try:
        if args.command == "add":
            return asyncio.run(cmd_add(args, settings))
        if args.command == "assign":
            return asyncio.run(cmd_assign(args, settings))
        if args.command == "list":
            return asyncio.run(cmd_list(args, settings))
        return cmd_monitor(args, settings)
    except ToolError as exc:
        say(f"\n   !!  {exc}")
        return 2
    except KeyboardInterrupt:
        say("\n   Stopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
