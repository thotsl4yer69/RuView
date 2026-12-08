"""Supervisor-emulating test for the RuView Home Assistant app.

Builds nothing: tests an already built image (default ruview-ha:test) inside a Docker
network laid out like Home Assistant's: the Supervisor (and its ingress proxy) on
172.30.32.2, Mosquitto as core-mosquitto, the app as an ordinary add-on container.
Then drives the panel through the emulated ingress path in headless Chrome.

Run:  python tests/test_app.py [image]
Needs Docker, eclipse-mosquitto:2 and nginx:alpine (pulled if missing), Playwright + Chrome.
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

IMAGE = sys.argv[1] if len(sys.argv) > 1 else "ruview-ha:test"
NET, NET2 = "hassio-rvtest", "hassio-rvtest-nomqtt"
TOKEN = "TESTTOKEN_abc-123"
BASE = f"/api/hassio_ingress/{TOKEN}"
HOST_PORT = 18099
results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def sh(*args, check_rc=True, timeout=120):
    p = subprocess.run(list(args), capture_output=True, text=True, timeout=timeout)
    if check_rc and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} failed: {p.stderr.strip()[:400]}")
    return p.stdout


def cleanup():
    for c in ("rv-app", "rv-app-nomqtt", "rv-sup", "rv-sup2", "rv-mosq"):
        sh("docker", "rm", "-f", c, check_rc=False)
    for n in (NET, NET2):
        sh("docker", "network", "rm", n, check_rc=False)


def http(path, headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{HOST_PORT}{path}", headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def in_net(cmd, ip="172.30.32.50", net=NET, image="eclipse-mosquitto:2", timeout=40):
    return subprocess.run(["docker", "run", "--rm", "--network", net, "--ip", ip, image, "sh", "-c", cmd],
                          capture_output=True, text=True, timeout=timeout)


def setup(work):
    sh("docker", "network", "create", "--subnet", "172.30.32.0/23", "--gateway", "172.30.32.1", NET)
    sh("docker", "network", "create", "--subnet", "172.30.40.0/23", "--gateway", "172.30.40.1", NET2)
    mosq = os.path.join(work, "mosq")
    os.makedirs(mosq, mode=0o755)
    os.chmod(mosq, 0o777)
    open(os.path.join(mosq, "mosquitto.conf"), "w").write(
        "listener 1883\nallow_anonymous false\npassword_file /mosquitto/config/passwd\n")
    sh("docker", "run", "--rm", "-v", f"{mosq}:/mosquitto/config", "eclipse-mosquitto:2", "sh", "-c",
       "touch /mosquitto/config/passwd && chmod 0700 /mosquitto/config/passwd && "
       "mosquitto_passwd -b /mosquitto/config/passwd addons secretpw && chown mosquitto:mosquitto /mosquitto/config/passwd")
    sh("docker", "run", "-d", "--name", "rv-mosq", "--network", NET, "--ip", "172.30.32.10",
       "--network-alias", "core-mosquitto", "-v", f"{mosq}:/mosquitto/config", "eclipse-mosquitto:2")

    opts1 = {"source": "simulated", "udp_allow": ["172.30.32.0/23"], "privacy_mode": True,
             "mqtt_client_id": "", "node_positions": "", "log_level": "info"}
    opts2 = {"source": "simulated", "udp_allow": [], "privacy_mode": True, "log_level": "info"}
    sup = os.path.join(work, "sup")
    os.makedirs(sup)
    mqtt = json.dumps({"result": "ok", "data": {"host": "core-mosquitto", "port": 1883, "ssl": False,
                                                 "protocol": "3.1.1", "username": "addons", "password": "secretpw"}})
    open(os.path.join(sup, "default.conf"), "w").write(f"""
map $http_upgrade $connection_upgrade {{ default upgrade; '' close; }}
server {{
    listen 80;
    location = /services/mqtt {{ default_type application/json; return 200 '{mqtt}'; }}
    location = /addons/self/options/config {{ default_type application/json; return 200 '{json.dumps({"result": "ok", "data": opts1})}'; }}
    location / {{ default_type application/json; return 404 '{{"result":"error","message":"nope"}}'; }}
}}
server {{
    listen 8080;
    resolver 127.0.0.11 valid=5s;
    location {BASE}/ {{
        set $app http://rv-app:8099;
        rewrite ^{BASE}/(.*)$ /$1 break;
        proxy_pass $app;
        proxy_http_version 1.1;
        proxy_set_header X-Ingress-Path {BASE};
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_read_timeout 1h;
    }}
}}
""")
    sh("docker", "run", "-d", "--name", "rv-sup", "--network", NET, "--ip", "172.30.32.2", "--network-alias", "supervisor",
       "-p", f"127.0.0.1:{HOST_PORT}:8080", "-v", f"{sup}:/etc/nginx/conf.d:ro", "nginx:alpine")

    data = os.path.join(work, "data")
    os.makedirs(data)
    json.dump(opts1, open(os.path.join(data, "options.json"), "w"))
    sh("docker", "run", "-d", "--name", "rv-app", "--network", NET, "--ip", "172.30.32.20", "--network-alias", "rv-app",
       "-e", "SUPERVISOR_TOKEN=test-token", "-v", f"{data}:/data", IMAGE)

    # second app with a Supervisor that has no MQTT service
    sup2 = os.path.join(work, "sup2")
    os.makedirs(sup2)
    open(os.path.join(sup2, "default.conf"), "w").write(
        "server { listen 80; location = /addons/self/options/config { default_type application/json; return 200 '"
        + json.dumps({"result": "ok", "data": opts2}) + "'; }\n"
        "location / { default_type application/json; return 400 '{\"result\":\"error\",\"message\":\"No mqtt\"}'; } }\n")
    sh("docker", "run", "-d", "--name", "rv-sup2", "--network", NET2, "--ip", "172.30.40.2", "--network-alias", "supervisor",
       "-v", f"{sup2}:/etc/nginx/conf.d:ro", "nginx:alpine")
    data2 = os.path.join(work, "data2")
    os.makedirs(data2)
    json.dump(opts2, open(os.path.join(data2, "options.json"), "w"))
    sh("docker", "run", "-d", "--name", "rv-app-nomqtt", "--network", NET2, "-e", "SUPERVISOR_TOKEN=t",
       "-v", f"{data2}:/data", IMAGE)
    return data


def wait_for(fn, timeout=60, step=1.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


async def browser_checks():
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        page = await b.new_page(viewport={"width": 1280, "height": 900})
        external, bad, ws_urls, frames = set(), [], [], []
        page.on("request", lambda r: external.add(r.url.split("/")[2]) if r.url.startswith("http") and "127.0.0.1" not in r.url else None)
        page.on("response", lambda r: bad.append(f"{r.status} {r.url}") if r.status >= 400 and "127.0.0.1" in r.url else None)

        def on_ws(ws):
            ws_urls.append(ws.url)
            ws.on("framereceived", lambda f: frames.append(1))
        page.on("websocket", on_ws)
        await page.goto(f"http://127.0.0.1:{HOST_PORT}{BASE}/ui/")
        await page.wait_for_timeout(8000)
        await page.screenshot(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "panel.png"))
        base_attr = await page.evaluate("document.querySelector('script[data-base]').getAttribute('data-base')")
        check("browser: shim loaded with the ingress base", base_attr == BASE, base_attr)
        check("browser: no request leaves the machine", not external, ", ".join(sorted(external)))
        check("browser: no failed same-origin requests", not bad, "; ".join(bad[:4]))
        check("browser: live WebSocket goes through ingress", any(BASE + "/ws/" in u for u in ws_urls), ", ".join(ws_urls))
        check("browser: sensing frames arrive", len(frames) > 3, f"{len(frames)} frames")
        await b.close()


def main():
    for img in ("eclipse-mosquitto:2", "nginx:alpine"):
        sh("docker", "pull", "-q", img, timeout=300)
    cleanup()
    work = tempfile.mkdtemp(prefix="rvtest-")
    os.chmod(work, 0o755)
    try:
        data = setup(work)
        up = wait_for(lambda: http(f"{BASE}/")[0] == 200, timeout=90)
        logs = sh("docker", "logs", "rv-app", check_rc=False) + sh("docker", "logs", "rv-app", check_rc=False)
        check("app starts and the panel answers through ingress", up)
        logs = subprocess.run(["docker", "logs", "rv-app"], capture_output=True, text=True).stdout + \
            subprocess.run(["docker", "logs", "rv-app"], capture_output=True, text=True).stderr
        check("MQTT discovery enabled via the Supervisor's broker", "MQTT discovery on via core-mosquitto" in logs)
        check("privacy mode on by default", "Privacy mode ON" in logs)
        check("UDP CSI accepted only from udp_allow", "Accepting CSI frames on 5005/udp from 172.30.32.0/23" in logs)
        check("no MQTT advisory error (loopback relay works)", "MQTT config invalid" not in logs)

        req = urllib.request.Request(f"http://127.0.0.1:{HOST_PORT}{BASE}/")
        opener = urllib.request.build_opener(type("NoRedirect", (urllib.request.HTTPRedirectHandler,), {"redirect_request": lambda *a, **k: None}))
        try:
            opener.open(req, timeout=10)
            loc = None
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location")
        check("panel root redirects relatively into nodes/ (the Add a node page)", loc == "nodes/", loc)
        st_n, nodes_page = http(f"{BASE}/nodes/")
        check("Add a node page served through ingress", st_n == 200 and "Add a node" in nodes_page and "../ui/" in nodes_page)
        st_api = wait_for(lambda: http(f"{BASE}/nodes/api/state")[0] == 200, timeout=30)
        check("node manager API answers through ingress", st_api)
        nm_logs = subprocess.run(["docker", "exec", "rv-app", "ls", "/usr/share/keep/firmware"], capture_output=True, text=True).stdout
        check("all six firmware bundles baked into the image", len(nm_logs.split()) == 6, nm_logs.split())
        status, body = http(f"{BASE}/ui/")
        check("page carries the ingress shim", f'src="{BASE}/keep-ingress-shim.js" data-base="{BASE}"' in body)
        st_js, js = http(f"{BASE}/keep-ingress-shim.js")
        check("shim script served", st_js == 200 and "KeepWS" in js)
        check("CDN images rewritten out of the page", "cloudinary" not in body)
        st_css, css = http(f"{BASE}/ui/style.css")
        check("third-party font rewritten out of the stylesheet", st_css == 200 and "perplexity.ai" not in css)
        status, body = http(f"{BASE}/api/v1/status")
        check("REST API reachable through ingress", status == 200 and body.strip().startswith("{"), f"HTTP {status} {body[:80]}")

        bad = in_net(f"wget -q -O - --header 'X-Ingress-Path: /x\"><script>alert(1)</script>' http://rv-app:8099/ui/ 2>&1 | head -c 200",
                     ip="172.30.32.50", image="nginx:alpine")
        check("panel refuses everything but the Supervisor", "403" in (bad.stdout + bad.stderr), (bad.stdout + bad.stderr)[:80])
        direct = in_net("wget -q -T 3 -O - http://rv-app:3000/ 2>&1 | head -c 120", image="nginx:alpine")
        check("sensing server not exposed on the network", "refused" in (direct.stdout + direct.stderr).lower(),
              (direct.stdout + direct.stderr)[:80])
        # from the Supervisor's own address, with a hostile ingress header
        inj = subprocess.run(["docker", "exec", "rv-sup", "sh", "-c",
                              "wget -q -O - --header 'X-Ingress-Path: /x\"><script>alert(1)</script>' http://rv-app:8099/ui/ | grep -o 'data-base=\"[^\"]*\"'"],
                             capture_output=True, text=True)
        check("hostile ingress header can't inject into the page", inj.stdout.strip() == 'data-base=""', inj.stdout.strip()[:80])

        def disco():
            r = in_net("timeout 12 mosquitto_sub -h core-mosquitto -u addons -P secretpw -t 'homeassistant/#' -v -W 10 2>/dev/null; true",
                       timeout=30)
            return r.stdout
        topics = ""
        wait_for(lambda: bool(topics := disco()) and "presence" in topics or False, timeout=60, step=0.5)
        topics = disco()
        cfg = [ln.split(" ", 1)[0] for ln in topics.splitlines() if ln.strip()]
        check("Home Assistant discovery topics published", any(t.endswith("/config") for t in cfg), f"{len(cfg)} topics")
        check("presence entity announced", any("presence" in t for t in cfg))
        check("privacy: no heart or breathing rate announced", not any("heart_rate" in t or "breathing_rate" in t for t in cfg))

        cid1 = open(os.path.join(data, "ruview", "mqtt_client_id")).read().strip() if os.path.exists(os.path.join(data, "ruview", "mqtt_client_id")) else ""
        check("state persisted under /data", bool(cid1), cid1)
        sh("docker", "restart", "rv-app")
        wait_for(lambda: http(f"{BASE}/")[0] == 200, timeout=90)
        cid2 = open(os.path.join(data, "ruview", "mqtt_client_id")).read().strip()
        check("same identity after a restart (no duplicate HA devices)", cid1 == cid2, f"{cid1} / {cid2}")

        asyncio.run(browser_checks())

        logs2 = subprocess.run(["docker", "logs", "rv-app-nomqtt"], capture_output=True, text=True)
        l2 = logs2.stdout + logs2.stderr
        alive = sh("docker", "inspect", "-f", "{{.State.Running}}", "rv-app-nomqtt").strip() == "true"
        check("without Mosquitto the app still runs and says why", alive and "No MQTT broker found" in l2)
        check("empty udp_allow keeps UDP closed and warns", "udp_allow is empty" in l2)
    finally:
        cleanup()
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
