"""End-to-end test of the "Add a node" page in the RuView app image.

Real: the app image's node manager and sensing-server, Home Assistant 2026.12 with MQTT
discovery and the KEEP rooms package, Mosquitto, esptool flashing an emulated ESP32-S3
(Espressif QEMU) with the firmware baked into the image, and the page itself driven in Chrome.
SYNTHETIC: the node's WiFi traffic (QEMU has no WiFi), generated in RuView's wire format for the
node number the page assigned.

Needs: HA on 127.0.0.1:8123 (jack / testpass123), Mosquitto on 127.0.0.1:1883, images
ruview-ha:nodes and espressif/idf:v5.4, Playwright + Chrome, and the KEEP pack's
phase4-presence/ruview-nodes/tests (QEMU helper, synthetic node, HA login helper).
Run:  python test_node_manager.py <KEEP ruview-nodes dir> <default S3 efuse image> <screenshot dir>
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

KEEP = Path(sys.argv[1]).resolve()
EFUSE = Path(sys.argv[2]).resolve()
SHOTS = Path(sys.argv[3]).resolve()
sys.path.insert(0, str(KEEP / "tests"))
import e2e_ha  # noqa: E402  (HA login helper and the synthetic node)

IMAGE = "ruview-ha:nodes"
PAGE = "http://127.0.0.1:8098/"
QEMU_PORT = 5585
results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail != "" else ""), flush=True)


class Supervisor(BaseHTTPRequestHandler):
    """Just /network/info: the HA box's LAN address is what nodes are told to send to."""

    def do_GET(self):
        ok = self.path == "/network/info" and self.headers.get("Authorization") == "Bearer " + os.environ["T"]
        body = {"result": "ok", "data": {"interfaces": [
            {"interface": "end0", "primary": True, "ipv4": {"address": ["127.0.0.1/8"]}}]}} if ok else {"result": "error"}
        self.send_response(200 if ok else 401)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *a):
        pass


def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.read().decode()


async def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    ha = await e2e_ha.HA().open()
    await e2e_ha.ensure_mqtt(ha)
    entry = (await ha.call("config_entries/get", domain="mqtt"))["result"][0]["entry_id"]
    for d in (await ha.call("config/device_registry/list"))["result"]:
        if d.get("model") == "RuView WiFi Sensing":
            await ha.call("config/device_registry/remove_config_entry", device_id=d["id"], config_entry_id=entry)
    token = (await ha.call("auth/long_lived_access_token", client_name=f"keep-node-manager-test-{int(time.time())}", lifespan=1))["result"]
    os.environ["T"] = token
    sup = HTTPServer(("127.0.0.1", 18200), Supervisor)
    Thread(target=sup.serve_forever, daemon=True).start()

    data = Path(tempfile.mkdtemp(prefix="keep-nm-"))
    opts = {"wifi_ssid": "", "wifi_password": "", "firmware": "0.8.8", "node_target_ip": "", "all_entities": False}
    (data / "options.json").write_text(json.dumps(opts))
    qemu = data / "qemu"
    qemu.mkdir()
    (qemu / "efuse.bin").write_bytes(EFUSE.read_bytes())

    e2e_ha.start_ruview()  # sensing-server on :18141 with a fresh MQTT client id
    subprocess.run(["docker", "rm", "-f", "keep-nm"], capture_output=True)
    subprocess.run(["docker", "run", "-d", "--name", "keep-nm", "--network", "host", "-v", f"{data}:/data",
                    "-e", f"KEEP_HA_TOKEN={token}", "-e", "KEEP_HA_WS_URL=ws://127.0.0.1:8123/api/websocket",
                    "-e", "KEEP_SUPERVISOR_URL=http://127.0.0.1:18200", "-e", "KEEP_SENSING_URL=http://127.0.0.1:18141",
                    "-e", f"KEEP_EXTRA_PORTS=socket://127.0.0.1:{QEMU_PORT}", "-e", "KEEP_FIRMWARE_DIR=/usr/share/keep/firmware",
                    "-e", "XDG_CACHE_HOME=/tmp/keep-cache", "-e", "KEEP_OPTIONS=/data/options.json",
                    "-e", "KEEP_NODES_STATE=/data/keep-nodes.json", "--entrypoint", "/opt/keep/bin/python", IMAGE,
                    "/usr/share/keep/nodes/node_manager.py"], check=True, capture_output=True)
    for _ in range(30):
        try:
            get(PAGE)
            break
        except OSError:
            time.sleep(1)

    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", args=["--no-sandbox"])
        page = await browser.new_page(viewport={"width": 430, "height": 900}, device_scale_factor=2)
        errors = []
        bad = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
        # The Hearth fonts come from HA's /local/keep, which this bare test server doesn't have.
        page.on("response", lambda r: bad.append(r.url) if r.status >= 400 and not r.url.endswith("/local/keep/keep-fonts.css") else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.goto(PAGE)

        # 1. Nothing plugged in, no WiFi yet: the page says what to do.
        await page.wait_for_selector("text=Plug an ESP32-S3 into the Home Assistant box", timeout=20000)
        check("no board: page asks to plug one into the HA box", True)
        check("no WiFi set: page says where to enter it", await page.locator("text=First, the WiFi").count() == 1)
        await page.screenshot(path=str(SHOTS / "nodes-empty-phone.png"), full_page=True)

        # 2. Board plugged in (emulated S3 in download mode) and WiFi saved in the app's options.
        subprocess.run(["bash", str(KEEP / "tests" / "qemu-esp32s3.sh"), "download", str(qemu), str(QEMU_PORT)], check=True)
        opts.update(wifi_ssid="KEEPTEST", wifi_password="correct horse battery")
        (data / "options.json").write_text(json.dumps(opts))
        await page.wait_for_selector("text=ESP32-S3 · 8 MB", timeout=60000)
        check("board detected: ESP32-S3 · 8 MB, ready", "Ready" in await page.inner_text("#addBody"))
        check("WiFi callout gone once saved", await page.locator("text=First, the WiFi").count() == 0)
        await page.click(".rooms button:has-text('Lounge')")
        await page.wait_for_selector("#go:has-text('Add to Lounge'):not([disabled])")
        await page.screenshot(path=str(SHOTS / "nodes-ready-phone.png"), full_page=True)
        await page.click("#go")

        # 3. Progress; stand in for the node's WiFi traffic once it's flashed.
        sender = None
        deadline = time.monotonic() + 420
        node = None
        while time.monotonic() < deadline:
            st = json.loads(get(PAGE + "api/state")[1])
            job = st.get("job") or {}
            node = job.get("node") or node
            texts = " | ".join(s["text"] for s in job.get("steps", []))
            if "Waiting for Home Assistant" in texts and sender is None:
                await page.screenshot(path=str(SHOTS / "nodes-progress-phone.png"), full_page=True)
                sender = e2e_ha.Node(node)
                sender.start()
            if job.get("done"):
                break
            await asyncio.sleep(1)
        check("add finished OK", job.get("ok"), texts)
        check("every step ends ticked (no spinner left)", all(s["state"] in ("ok", "warn") for s in job.get("steps", [])),
              [s["state"] for s in job.get("steps", [])])
        check("flashed with firmware baked into the image (no download)", "Installing RuView firmware 0.8.8" in texts)
        check("node number assigned", node == 1, node)
        await page.wait_for_selector("text=Add another node")
        check("page shows Done and 'Add another node'", "Done. Unplug it and put it in the lounge." in await page.inner_text("#addBody"))
        await page.screenshot(path=str(SHOTS / "nodes-done-phone.png"), full_page=True)

        # 4. The board really holds what the page wrote: boot it and read its log.
        subprocess.run(["bash", str(KEEP / "tests" / "qemu-esp32s3.sh"), "boot", str(qemu), str(QEMU_PORT + 1)], check=True)
        sys.path.insert(0, str(KEEP))
        import keep_ruview_nodes as k
        rep = await asyncio.to_thread(k.monitor, f"socket://127.0.0.1:{QEMU_PORT + 1}", 30, False, False)
        subprocess.run(["bash", str(KEEP / "tests" / "qemu-esp32s3.sh"), "stop"])
        check("flashed board boots RuView 0.8.8 as node 1, sending to HA's address from the Supervisor",
              rep.version == "0.8.8" and rep.node_id == 1 and rep.target_ip == "127.0.0.1" and rep.target_port == 5005,
              (rep.version, rep.node_id, rep.target_ip, rep.target_port))

        # 5. Home Assistant.
        devs = (await ha.call("config/device_registry/list"))["result"]
        dev = next((d for d in devs if any(i[1].endswith("-node1") for i in d["identifiers"] if i[0] == "mqtt")), None)
        check("HA device in Lounge, named RuView Lounge node 1",
              dev and dev["area_id"] == "lounge" and dev["name_by_user"] == "RuView Lounge node 1", dev and (dev["area_id"], dev["name_by_user"]))
        room = await ha.wait_state("binary_sensor.ruview_lounge_presence", lambda s: s and s["state"] == "on", 90)
        check("Lounge room sensor on", room and room["state"] == "on", room and room["state"])

        # 6. Your nodes list, then move it to the Kitchen from the page.
        await page.click("text=Add another node")
        await page.wait_for_selector("#nodes .row .name:has-text('Lounge')", timeout=20000)
        row = await page.inner_text("#nodes .row")
        check("node list: Lounge, node 1, live", "Node 1" in row and "Offline" not in row, row.replace("\n", " "))
        await page.screenshot(path=str(SHOTS / "nodes-list-phone.png"), full_page=True)
        await page.select_option("#nodes select[data-n='1']", "kitchen")
        await page.wait_for_selector("#nodes .row .name:has-text('Kitchen')", timeout=20000)
        ents = {e["entity_id"] for e in (await ha.call("config/entity_registry/list"))["result"]}
        check("moved to Kitchen from the page (entities follow)", "binary_sensor.ruview_kitchen_node1_presence" in ents)

        # 7. Node stops: the list says Offline.
        sender.stop.set()
        await page.wait_for_selector("#nodes .row:has-text('Offline')", timeout=60000)
        check("node list shows Offline when the node stops sending", True)

        desk = await browser.new_page(viewport={"width": 1280, "height": 800})
        await desk.goto(PAGE)
        await desk.wait_for_selector("#nodes .row")
        await desk.screenshot(path=str(SHOTS / "nodes-desktop.png"), full_page=True)
        dark = await browser.new_page(viewport={"width": 430, "height": 900}, device_scale_factor=2, color_scheme="dark")
        await dark.goto(PAGE)
        await dark.wait_for_selector("#nodes .row")
        await dark.screenshot(path=str(SHOTS / "nodes-dark-phone.png"), full_page=True)
        check("no console errors or failed requests (other than the Hearth fonts)", not errors and not bad, (errors[:3], bad[:3]))
        await browser.close()

    await ha.close()
    subprocess.run(["docker", "rm", "-f", "keep-nm", "keep-e2e-ruview"], capture_output=True)
    sup.shutdown()
    print(f"\n{sum(results)}/{len(results)} passed", flush=True)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
