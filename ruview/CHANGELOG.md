# Changelog

## 0.9.6-2
- **Add a node** page, now the panel's home: plug an ESP32-S3 or C6 into the Home Assistant machine, pick the room, done. Flashes RuView firmware baked into the image (0.8.8 stable, 0.8.16 prerelease, each checked against a pinned SHA-256 at build), writes WiFi, node number and target, waits for discovery, files the device in the room.
- **Your nodes** list: room, live or offline, signal, presence, move between rooms.
- New options: WiFi name and password, node firmware, Home Assistant address for nodes, keep elder-care alerts.
- Needs USB serial access (`uart`) and the Home Assistant and Supervisor APIs.

## 0.9.6-1
- RuView sensing-server and UI v0.9.6-beta.1, pinned by digest, on the Home Assistant Debian trixie base.
- Ingress panel with path rewriting, offline (no third-party requests, CSP enforced).
- MQTT discovery through the Supervisor's Mosquitto via a loopback relay.
- UDP CSI source allow-list, privacy mode default on, persistent state in /data.
