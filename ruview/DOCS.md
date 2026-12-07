# RuView

WiFi presence sensing for Home Assistant. ESP32 nodes measure how people disturb the WiFi channel (CSI). This app turns that into presence, motion and person-count entities through MQTT discovery. No cameras and no cloud: the panel works offline and makes no third-party requests.

## Setup

1. Install the **Mosquitto broker** app. RuView finds it automatically; without it you still get the panel but no entities.
2. Set **Allowed node addresses** to your nodes' IPs or LAN range (default `192.168.1.0/24`), then start the app.
3. Add each ESP32-S3 or C6 node with the KEEP node tool (`phase4-presence/ruview-nodes` in the KEEP pack): plug it into a PC, run **Add RuView node**, pick the room. It flashes the firmware, points the node at this Home Assistant on UDP port **5005**, and files the node under that room as `RuView <Room> node <N>`.
4. To do it by hand instead: flash RuView firmware, run RuView's `provision.py --target-ip <ha-ip> --node-id <N>`, then put the `RuView node …` device (Settings > Devices > MQTT) in its area.

## Privacy

Privacy mode is **on** by default: heart rate, breathing rate and pose never leave the app. Turn it off only if you want those in Home Assistant.

## Notes

- The sensing server listens on loopback only. The panel is reachable only through Home Assistant's ingress, and UDP frames are accepted only from the allowed addresses.
- RuView's server refuses plaintext MQTT to any broker but localhost, so the app relays it over loopback to Mosquitto inside Home Assistant's internal network.
- State (client ID, learned baselines, models) lives in the app's data folder and survives updates.
- RuView 0.9.6 keeps re-publishing a node's last reading after the node goes quiet, without marking it offline. KEEP's `keep_rooms.yaml` checks each reading's timestamp so a dead node stops counting; other dashboards may show the old values.
