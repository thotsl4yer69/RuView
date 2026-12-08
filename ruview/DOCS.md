# RuView

WiFi presence sensing for Home Assistant. ESP32 nodes measure how people disturb the WiFi channel (CSI). This app turns that into presence, motion and person-count entities through MQTT discovery. No cameras and no cloud: the panel works offline and makes no third-party requests.

## Setup

1. Install the **Mosquitto broker** app. RuView finds it automatically; without it you still get the panel but no entities.
2. In this app's **Configuration**, fill in **WiFi name** and **WiFi password** (the 2.4 GHz network the nodes join). Leave **Allowed node addresses** as your LAN range (default `192.168.1.0/24`). Start the app.

## Adding a node

1. Plug an ESP32-S3 (or C6) into the Home Assistant machine with a USB data cable.
2. Open **RuView** in the Home Assistant sidebar. The board shows up by itself.
3. Tap the room it's going in, then **Add to <Room>**.

The app installs the RuView firmware (built into the app, so no internet needed), gives the node the next free number, points it at this Home Assistant, waits for Home Assistant to discover it, and files it in that room as `RuView <Room> node <N>`. When it says **Done**, unplug it and put it in the room. A board you've added before keeps its old number.

**Your nodes**, on the same page, lists every node with its room, whether it's live, its signal and whether it sees someone. Use **Move to…** to put a node in a different room. **Live view** at the top opens the RuView sensing view.

New nodes get the elder-care analytics (possible distress, inactivity, no movement, fall risk) turned off, because they fire on normal family life. Turn on **Keep elder-care alerts** to leave them on.

If a board can't be used (an ESP32-C3 or the original ESP32, for example) the page says so. RuView firmware runs on ESP32-S3 and C6 only.

## Privacy

Privacy mode is **on** by default: heart rate, breathing rate and pose never leave the app. Turn it off only if you want those in Home Assistant.

## Notes

- The sensing server listens on loopback only. The panel is reachable only through Home Assistant's ingress, and UDP frames are accepted only from the allowed addresses.
- RuView's server refuses plaintext MQTT to any broker but localhost, so the app relays it over loopback to Mosquitto inside Home Assistant's internal network.
- State (client ID, learned baselines, models) lives in the app's data folder and survives updates.
- RuView 0.9.6 keeps re-publishing a node's last reading after the node goes quiet, without marking it offline. KEEP's `keep_rooms.yaml` checks each reading's timestamp so a dead node stops counting; other dashboards may show the old values.
