# MAZLABZ RuView app repository

In Home Assistant go to Settings > Apps > App store > ⋮ > Repositories, add

```
https://github.com/thotsl4yer69/RuView#ha-app
```

then install **RuView**. The `#ha-app` suffix selects this branch; the app is built on the HA host from `ruview/Dockerfile`.

Adding a sensing node: plug an ESP32-S3 into the Home Assistant machine, open **RuView** in the sidebar, pick the room. See `ruview/DOCS.md`.

## Test

```bash
docker build -t ruview-ha:test ruview
python3 tests/test_app.py ruview-ha:test   # Supervisor emulation + headless Chrome, 29 checks
# Add a node page, end to end (real HA, Mosquitto, emulated ESP32-S3 in QEMU), 16 checks:
python3 tests/test_node_manager.py <KEEP pack>/phase4-presence/ruview-nodes <ESP32-S3 efuse image> <screenshot dir>
```
