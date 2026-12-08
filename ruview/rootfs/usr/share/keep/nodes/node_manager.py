"""KEEP node manager: the "Add a node" page inside the RuView app.

Plug an ESP32-S3 or C6 into the Home Assistant machine, open RuView in Home Assistant, pick the
room, press Add. This flashes the firmware baked into the app image, writes the node's WiFi and
target settings, watches it start, waits for Home Assistant to discover it and files it in the room.
The same page lists every node with its room and whether it's live, and moves nodes between rooms.

Runs on 127.0.0.1:8098 behind the app's nginx (ingress only). Talks to Home Assistant through the
Supervisor's core websocket proxy with the app's SUPERVISOR_TOKEN.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parent))
import keep_ruview_nodes as k  # noqa: E402

HERE = Path(__file__).resolve().parent
OPTIONS = Path(os.environ.get("KEEP_OPTIONS", "/data/options.json"))
STATE = Path(os.environ.get("KEEP_NODES_STATE", "/data/keep-nodes.json"))
FIRMWARE = Path(os.environ.get("KEEP_FIRMWARE_DIR", "/usr/share/keep/firmware"))
TOKEN = os.environ.get("KEEP_HA_TOKEN") or os.environ.get("SUPERVISOR_TOKEN", "")
HA_WS = os.environ.get("KEEP_HA_WS_URL", "ws://supervisor/core/websocket")
SUPERVISOR = os.environ.get("KEEP_SUPERVISOR_URL", "http://supervisor")
SENSING = os.environ.get("KEEP_SENSING_URL", "http://127.0.0.1:3000")
EXTRA_PORTS = [p for p in os.environ.get("KEEP_EXTRA_PORTS", "").split(",") if p]  # tests: socket://...
LIVE_MS = 15000


def options() -> dict:
    try:
        return json.loads(OPTIONS.read_text())
    except (OSError, ValueError):
        return {}


def remembered() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"nodes": {}}


def remember(node: int, **info) -> None:
    data = remembered()
    data.setdefault("nodes", {})[str(node)] = {**data.get("nodes", {}).get(str(node), {}), **info}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, STATE)


def ports() -> list[dict]:
    from serial.tools import list_ports
    known = {0x303A: "ESP32 USB", 0x10C4: "CP210x USB-serial", 0x1A86: "CH34x USB-serial", 0x0403: "FTDI USB-serial"}
    out = [{"port": p.device, "kind": known[p.vid]} for p in list_ports.comports() if p.vid in known]
    for p in EXTRA_PORTS:  # emulated boards in the test rig: "plugged in" while their socket answers
        busy = JOB["job"] is not None and not JOB["job"].done and JOB["job"].port == p
        if busy or BOARDS.get(p, {}).get("state") == "checking" or _socket_open(p):
            out.append({"port": p, "kind": "test board"})
    return out


def _socket_open(url: str) -> bool:
    import socket
    host, port = url.removeprefix("socket://").rsplit(":", 1)
    try:
        with socket.create_connection((host, int(port)), timeout=0.5):
            return True
    except OSError:
        return False


def before_after(port: str) -> tuple[str, str]:
    # A socket port is an emulated board in the test rig; it has no reset lines.
    return ("no-reset", "no-reset") if port.startswith("socket://") else ("default-reset", "hard-reset")


async def target_ip() -> str:
    """Home Assistant's LAN address, which is where the nodes send their frames."""
    if options().get("node_target_ip"):
        return options()["node_target_ip"]
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
        async with s.get(f"{SUPERVISOR}/network/info", headers={"Authorization": f"Bearer {TOKEN}"}) as r:
            info = (await r.json()).get("data", {})
    for iface in info.get("interfaces", []):
        if iface.get("primary") and iface.get("ipv4", {}).get("address"):
            return iface["ipv4"]["address"][0].split("/")[0]
    raise k.ToolError("Couldn't work out Home Assistant's LAN address. Set node_target_ip in the app's Configuration.")


async def live_nodes() -> dict[int, dict]:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as s:
            async with s.get(f"{SENSING}/api/v1/nodes") as r:
                body = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return {}
    items = body.get("nodes", body) if isinstance(body, dict) else body
    out = {}
    for n in items or []:
        if isinstance(n, dict) and "node_id" in n and (n.get("last_seen_ms") or 0) < LIVE_MS:
            out[int(n["node_id"])] = n
    return out


def ha() -> k.HomeAssistant:
    return k.HomeAssistant("http://supervisor/core", TOKEN, ws_url=HA_WS)


class Job:
    """One add-node run. The page polls /api/job for its steps."""

    def __init__(self, port: str, area: dict):
        self.port, self.area = port, area
        self.steps: list[dict] = []
        self.percent = None
        self.done = False
        self.ok = False
        self.node = None
        self.started = time.time()

    def _close_running(self, state: str) -> None:
        for s in self.steps:
            if s["state"] == "run":
                s["state"] = state

    def step(self, text: str, state: str = "run") -> None:
        self._close_running("ok")
        self.steps.append({"text": text, "state": state})

    def note(self, text: str, good: bool) -> None:
        self.steps.append({"text": text, "state": "ok" if good else "warn"})

    def fail(self, text: str) -> None:
        self._close_running("fail")
        self.steps.append({"text": text, "state": "fail"})
        self.done = True

    def view(self) -> dict:
        return {"steps": self.steps, "percent": self.percent, "done": self.done, "ok": self.ok,
                "node": self.node, "room": self.area["name"]}


def flash(job: Job, board: k.Board, files: list[tuple[int, Path]]) -> None:
    """esptool write-flash; progress is the share of bytes in the parts written so far."""
    before, after = before_after(board.port)
    cmd = [sys.executable, "-m", "esptool", "--chip", k.esptool_chip(board.chip), "--port", board.port,
           "--baud", "460800", "--before", before, "--after", after, "write-flash"]
    for addr, path in files:
        cmd += [hex(addr), str(path)]
    total = sum(p.stat().st_size for _, p in files) or 1
    written = 0
    job.percent = 0
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    tail: list[str] = []
    for line in iter(proc.stdout.readline, ""):
        tail = (tail + [line.strip()])[-6:]
        if m := re.search(r"^Wrote (\d+) bytes", line.strip()):
            written += int(m.group(1))
            job.percent = min(99, int(100 * written / total))
    if proc.wait() != 0:
        raise k.ToolError("Flashing failed (" + " | ".join(t for t in tail if t)[-160:]
                          + "). Unplug the board, plug it back in and press Add again.")
    job.percent = 100


async def run_add(job: Job) -> None:
    opts = options()
    try:
        ssid, password = opts.get("wifi_ssid") or "", opts.get("wifi_password") or ""
        if not ssid or not password:
            raise k.ToolError("Set your WiFi name and password in the RuView app's Configuration tab first.")
        job.step("Reading the board")
        board = await asyncio.to_thread(k.detect_board, job.port, before_after(job.port)[0])
        bundle = k.pick_bundle(board.chip, board.flash_mb, opts.get("firmware") or k.DEFAULT_FIRMWARE)
        job.note(f"{k.chip_key(board.chip)} with {board.flash_mb} MB flash", True)

        async with ha() as h:
            known = await h.nodes()
            used = {x["node"] for x in known} | {int(n) for n in remembered().get("nodes", {})}
            same = next((int(n) for n, i in remembered().get("nodes", {}).items() if i.get("mac") == board.mac), None)
            node = same if same is not None else k.next_node_id(used)
            job.node = node
            ip = await target_ip()
            job.note(f"It will be node {node}, sending to {ip}" + (" (same number as before)" if same else ""), True)

            job.step(f"Installing RuView firmware {bundle.version}")
            fw = await asyncio.to_thread(k.fetch_bundle, bundle, FIRMWARE / bundle.asset)
            nvs_offset, nvs_size = k.parse_partition_table((fw / bundle.files["partitions"]).read_bytes())["nvs"]
            with tempfile.TemporaryDirectory(prefix="keep-nvs-") as tmp:
                nvs = await asyncio.to_thread(k.build_nvs, k.nvs_csv(ssid, password, ip, node), nvs_size, Path(tmp))
                files = sorted([(a, fw / bundle.files[r]) for r, a in k.FLASH_PARTS] + [(nvs_offset, nvs)])
                await asyncio.to_thread(flash, job, board, files)
            remember(node, mac=board.mac, chip=k.chip_key(board.chip), firmware=bundle.version,
                     room=job.area["area_id"], added=datetime.now(timezone.utc).isoformat(timespec="seconds"))

            if not job.port.startswith("socket://"):
                job.step("Starting up")
                rep = await asyncio.to_thread(k.monitor, job.port, 45, False)
                for good, text in rep.findings():
                    job.note(text[0].upper() + text[1:], good)
                if rep.wifi_reasons and not rep.ip:
                    raise k.ToolError("The node couldn't join WiFi. Check the WiFi name and password in the "
                                      "app's Configuration (2.4 GHz network), then press Add again.")

            job.step("Waiting for Home Assistant to find it")
            found = await k.wait_for_node(h, node, 180)
            if not found:
                raise k.ToolError(f"Home Assistant didn't see node {node} within 3 minutes. Is Mosquitto running? "
                                  f"Is the node's address inside Allowed node addresses?")
            for name in await h.retire_duplicates(found):
                job.note(f"Removed '{name}', left over from an earlier install", True)
            moved = await h.file_node(found, job.area, bool(opts.get("all_entities")))
            job.note(f"Filed in {job.area['name']} as RuView {job.area['name']} node {node} ({len(moved)} entities)", True)
        job.step(f"Done. Unplug it and put it in the {job.area['name'].lower()}.", "ok")
        BOARDS[job.port] = {"state": "added", "node": node, "room": job.area["name"]}  # don't offer it again
        job.ok = True
        job.done = True
    except k.ToolError as exc:
        job.fail(str(exc))
    except Exception as exc:  # anything unexpected still ends the job with a message on the page
        job.fail(f"Something went wrong: {exc}")


# ------------------------------------------------------------------ web
routes = web.RouteTableDef()
JOB: dict = {"job": None}
BOARDS: dict = {}  # port -> {"chip":..., "flash_mb":..., "error":...}


async def detect_in_background(port: str) -> None:
    if port in BOARDS:
        return
    BOARDS[port] = {"state": "checking"}
    try:
        b = await asyncio.to_thread(k.detect_board, port, before_after(port)[0])
        try:
            bun = k.pick_bundle(b.chip, b.flash_mb, options().get("firmware") or k.DEFAULT_FIRMWARE)
            BOARDS[port] = {"state": "ready", "chip": k.chip_key(b.chip), "flash_mb": b.flash_mb,
                            "mac": b.mac, "firmware": bun.version}
        except k.ToolError as exc:
            BOARDS[port] = {"state": "unsupported", "chip": k.chip_key(b.chip), "message": str(exc)}
    except k.ToolError as exc:
        BOARDS[port] = {"state": "error", "message": str(exc)}


@routes.get("/")
async def index(_):
    return web.FileResponse(HERE / "index.html", headers={"Cache-Control": "no-store"})


@routes.get("/api/state")
async def state(_):
    found = ports()
    for p in list(BOARDS):
        if p not in [f["port"] for f in found]:
            BOARDS.pop(p)  # unplugged
    job = JOB["job"]
    for f in found:
        if (not job or job.done) and f["port"] not in BOARDS:
            asyncio.create_task(detect_in_background(f["port"]))
        f.update(BOARDS.get(f["port"], {"state": "checking"}))
    try:
        async with ha() as h:
            areas = await h.areas()
            nodes = await h.nodes()
            states = await h.states()
    except k.ToolError as exc:
        return web.json_response({"error": str(exc), "boards": found})
    live = await live_nodes()
    area_names = {a["area_id"]: a["name"] for a in areas}
    rows = []
    for x in nodes:
        if not x["current"]:
            continue
        ents = {k.entity_key(e.get("unique_id", ""), x["node"]): e["entity_id"] for e in x["entities"]}
        p = states.get(ents.get("presence", ""), {})
        lv = live.get(x["node"])
        rows.append({"node": x["node"], "area_id": x["device"].get("area_id"),
                     "room": area_names.get(x["device"].get("area_id")),
                     "live": lv is not None, "rssi": lv.get("rssi_dbm") if lv else None,
                     "presence": p.get("state") == "on" if lv else None})
    opts = options()
    return web.json_response({
        "boards": found,
        "areas": [{"area_id": a["area_id"], "name": a["name"]} for a in areas],
        "nodes": rows,
        "wifi": bool(opts.get("wifi_ssid") and opts.get("wifi_password")),
        "ssid": opts.get("wifi_ssid") or "",
        "job": job.view() if job else None,
    })


@routes.post("/api/add")
async def add(request):
    body = await request.json()
    if JOB["job"] and not JOB["job"].done:
        return web.json_response({"error": "A node is already being added."}, status=409)
    port = body.get("port")
    if port not in [f["port"] for f in ports()]:
        return web.json_response({"error": "That board isn't plugged in any more."}, status=400)
    async with ha() as h:
        area = next((a for a in await h.areas() if a["area_id"] == body.get("area_id")), None)
    if not area:
        return web.json_response({"error": "Pick a room."}, status=400)
    BOARDS.pop(port, None)
    job = Job(port, area)
    JOB["job"] = job
    asyncio.create_task(run_add(job))
    return web.json_response({"ok": True})


@routes.post("/api/assign")
async def assign(request):
    body = await request.json()
    try:
        async with ha() as h:
            area = next((a for a in await h.areas() if a["area_id"] == body.get("area_id")), None)
            node = await k.wait_for_node(h, int(body.get("node")), 0)
            if not area or not node:
                return web.json_response({"error": "Unknown node or room."}, status=400)
            await h.retire_duplicates(node)
            await h.file_node(node, area, bool(options().get("all_entities")))
        remember(int(body["node"]), room=area["area_id"])
        return web.json_response({"ok": True, "room": area["name"]})
    except k.ToolError as exc:
        return web.json_response({"error": str(exc)}, status=502)


@routes.post("/api/job/clear")
async def clear(_):
    if JOB["job"] and JOB["job"].done:
        JOB["job"] = None
    return web.json_response({"ok": True})


def main() -> None:
    app = web.Application()
    app.add_routes(routes)
    web.run_app(app, host=os.environ.get("KEEP_NODES_HOST", "127.0.0.1"),
                port=int(os.environ.get("KEEP_NODES_PORT", "8098")), print=None, access_log=None)


if __name__ == "__main__":
    main()
