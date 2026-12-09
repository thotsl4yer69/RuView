"""Lay out the test Home Assistant like Jack's (floors, areas, names) and add a storage dashboard
with the KEEP Hearth card, the same way it goes onto the real system (resource + panel view).
Run against HA on 127.0.0.1:8123 (jack / testpass123) with /local/hearth/keep-hearth-card.js in www."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, "/home/claude/keep/phase4-presence/ruview-nodes/tests")
import e2e_ha  # noqa: E402

FLOORS = [("house", "Ground Floor", 0), ("first_floor", "First Floor", 1), ("outside", "Outside", None)]
# test area id -> (name on Jack's system, floor)
AREAS = {
    "lounge": ("Lounge", "house"), "kitchen": ("Kitchen", "house"), "bedroom_2": ("Ella's Room", "house"),
    "laundry": ("Laundry", "house"), "bedroom_1": ("Marcy's Room", "house"),
    "bedroom": ("Bedroom", "first_floor"), "bathroom": ("Bathroom", "first_floor"),
    "green_room": ("Green Room", "first_floor"), "workshop": ("Workshop", "first_floor"),
    "garage": ("Garage", "outside"), "front_yard": ("Front Door", "outside"),
}


async def main():
    ha = await e2e_ha.HA().open()
    have = {f["floor_id"] for f in (await ha.call("config/floor_registry/list"))["result"]}
    for fid, name, level in FLOORS:
        if fid not in have:
            r = await ha.call("config/floor_registry/create", name=name, level=level)
            print("floor", name, r.get("success"), r.get("result", {}).get("floor_id"))
    floors = {f["name"]: f["floor_id"] for f in (await ha.call("config/floor_registry/list"))["result"]}
    fid_by_key = {k: floors[n] for k, n, _ in FLOORS}
    areas = {a["area_id"] for a in (await ha.call("config/area_registry/list"))["result"]}
    for aid, (name, fl) in AREAS.items():
        if aid in areas:
            r = await ha.call("config/area_registry/update", area_id=aid, name=name, floor_id=fid_by_key[fl])
        else:
            r = await ha.call("config/area_registry/create", name=name, floor_id=fid_by_key[fl])
        print("area", aid, name, r.get("success"), r.get("error"))
    res = (await ha.call("lovelace/resources"))["result"]
    if not any(x["url"].startswith("/local/hearth/") for x in res):
        print("resource", (await ha.call("lovelace/resources/create", res_type="module", url="/local/hearth/keep-hearth-card.js?v=1")).get("success"))
    dashes = (await ha.call("lovelace/dashboards/list"))["result"]
    if not any(d["url_path"] == "hearth-test" for d in dashes):
        print("dashboard", (await ha.call("lovelace/dashboards/create", url_path="hearth-test", title="Hearth test",
                                          icon="mdi:home", show_in_sidebar=True, mode="storage")).get("success"))
    cfg = {"views": [{"title": "Home", "path": "home", "type": "panel",
                      "cards": [{"type": "custom:keep-hearth-card", "players": ["media_player.living_room", "media_player.bedroom"],
                                 "scenes": [{"name": "Movie night", "script": "script.keep_scene_movie_night"},
                                            {"name": "Dinner", "script": "script.keep_scene_dinner"},
                                            {"name": "Bedtime", "script": "script.keep_scene_bedtime"},
                                            {"name": "Leaving", "script": "script.keep_scene_leaving"}],
                                 "weather": "weather.demo_weather_south"}]}]}
    print("config", (await ha.call("lovelace/config/save", url_path="hearth-test", config=cfg)).get("success"))
    await ha.close()


asyncio.run(main())
