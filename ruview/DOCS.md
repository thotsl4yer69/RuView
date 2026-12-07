# RuView

WiFi presence sensing for Home Assistant. ESP32 nodes measure how people disturb the WiFi channel (CSI). This app turns that into presence, motion and person-count entities through MQTT discovery. No cameras and no cloud: the panel works offline and makes no third-party requests.

## Setup

1. Install the **Mosquitto broker** app. RuView finds it automatically; without it you still get the panel but no entities.
2. Set **Allowed node addresses** to your nodes' IPs or LAN range (default `192.168.1.0/24`), then start the app.
3. Point each ESP32 node at this Home Assistant host, UDP port **5005** (RuView's `provision.py --target-ip <ha-ip>`).
4. Entities appear under **Settings > Devices > MQTT** as `RuView node …`. Rename each device to its room (for example `RuView Lounge`) and accept the entity ID rename. KEEP's presence package expects `binary_sensor.ruview_<room>_presence`.

## Privacy

Privacy mode is **on** by default: heart rate, breathing rate and pose never leave the app. Turn it off only if you want those in Home Assistant.

## Notes

- The sensing server listens on loopback only. The panel is reachable only through Home Assistant's ingress, and UDP frames are accepted only from the allowed addresses.
- RuView's server refuses plaintext MQTT to any broker but localhost, so the app relays it over loopback to Mosquitto inside Home Assistant's internal network.
- State (client ID, learned baselines, models) lives in the app's data folder and survives updates.
