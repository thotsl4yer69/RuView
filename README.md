# KEEP Hearth card

The KEEP home screen ("A · Hearth") as one Home Assistant card: greeting, status chips, a tile per room (from HA areas and floors), scenes, now playing and outside. Manrope and Inter are embedded (SIL OFL 1.1, see `OFL-*.txt`), so it needs no network.

```yaml
type: custom:keep-hearth-card
weather: weather.home
mode: input_select.house_mode          # optional chip
players: [media_player.tv, media_player.speaker]
watch_path: /keep-home/watch           # where "Find a movie" goes
scenes:
  - { name: "I'm home", script: script.keep_home }
  - { name: Goodnight, script: script.keep_goodnight }
exclude_floors: [outside]              # floors that aren't rooms
outside_floor: outside                 # areas shown under Outside
```

Use it in a **panel** view. Build: `python3 build.py <fonts dir>` writes `dist/keep-hearth-card.js`.
