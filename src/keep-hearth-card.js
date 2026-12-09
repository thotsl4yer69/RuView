// KEEP Hearth: the home screen from the "A · Hearth" design, as one Home Assistant card.
// Reads rooms from HA areas and floors, so a device assigned to an area shows up by itself.
// No dependencies, no network: fonts are embedded below (Manrope and Inter, SIL OFL 1.1).
/* __FONTS__ */

const PALETTE = {
  light: {
    bg: "#EEF0EA", card: "#FFFFFF", soft: "#F3F4EF", tileOff: "#F7F8F4", ink: "#1F2A24", muted: "#56625A",
    label: "#6A766D", ring: "#2F6B4F", okFg: "#2F6B4F", accentBg: "#DCEBDF", accentFg: "#1F4A36",
    iconOn: "#F6E3B8", iconOnFg: "#7A4F00", iconOff: "#E5E8E1", iconOffFg: "#6A766D",
    dark: "#1F2A24", darkFg: "#FFFFFF", darkLabel: "#B9C6BD", darkLine: "#56625A", cam: "#2B3530", camLabel: "#C9D3CC",
    warnBg: "#FBF1DE", warnFg: "#8A5A00", scrim: "rgba(31,42,36,0.38)",
  },
  dark: {
    bg: "#121613", card: "#1E2420", soft: "#262D28", tileOff: "#1A1F1C", ink: "#E8ECE7", muted: "#A8B3AA",
    label: "#8E9A91", ring: "#7CC09A", okFg: "#7CC09A", accentBg: "#1F3A2B", accentFg: "#B8E3C8",
    iconOn: "#4A3A15", iconOnFg: "#F2CD7A", iconOff: "#2A322D", iconOffFg: "#A8B3AA",
    dark: "#0C0F0D", darkFg: "#E8ECE7", darkLabel: "#8E9A91", darkLine: "#3A443E", cam: "#232B26", camLabel: "#A8B3AA",
    warnBg: "#3A2F1A", warnFg: "#E8C07A", scrim: "rgba(0,0,0,0.55)",
  },
};

// Scenes are scripts named in the card config: scenes: [{ name: "Goodnight", script: script.x }].
const DEFAULT_SCENES = [];
const WEATHER = {
  "clear-night": "clear", cloudy: "cloudy", exceptional: "unusual weather", fog: "foggy", hail: "hail",
  lightning: "storms", "lightning-rainy": "storms", partlycloudy: "partly cloudy", pouring: "pouring",
  rainy: "rainy", snowy: "snow", "snowy-rainy": "sleet", sunny: "sunny", windy: "windy", "windy-variant": "windy",
};
const PRESENCE_CLASSES = ["occupancy", "presence", "motion"];
// RuView repeats a dead node's last reading; per-node entities are only trusted through the room sensor.
const RUVIEW_NODE = /^binary_sensor\.(ruview_.*node\d+_|wifi_densepose_)/;

const ICON_GUESS = [
  [/lounge|living|family/i, "mdi:sofa"], [/kitchen/i, "mdi:countertop"], [/dining/i, "mdi:table-chair"],
  [/laundry/i, "mdi:washing-machine"], [/bath|shower|toilet|ensuite/i, "mdi:shower"], [/garage/i, "mdi:garage"],
  [/work|office|study/i, "mdi:hammer-wrench"], [/green|garden/i, "mdi:sprout"], [/bed|room/i, "mdi:bed"],
];
const guessIcon = (name) => (ICON_GUESS.find(([re]) => re.test(name)) || [null, "mdi:door"])[1];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const bad = (st) => !st || st.state === "unavailable" || st.state === "unknown";

const SVG = {
  mic: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"></rect><path d="M5 11a7 7 0 0 0 14 0M12 18v3"></path></svg>',
  tv: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="3" y="5" width="18" height="12" rx="2"></rect><path d="M8 21h8"></path></svg>',
  pause: '<svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="5" width="4" height="14" rx="1"></rect><rect x="14" y="5" width="4" height="14" rx="1"></rect></svg>',
  play: '<svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z"></path></svg>',
  close: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg>',
};

function ensureFonts() {
  if (document.getElementById("keep-hearth-fonts") || typeof KEEP_FONT_CSS === "undefined") return;
  const s = document.createElement("style");
  s.id = "keep-hearth-fonts";
  s.textContent = KEEP_FONT_CSS;
  document.head.appendChild(s);
}

class KeepHearthCard extends HTMLElement {
  static getStubConfig() {
    return {};
  }

  setConfig(config) {
    this._config = {
      weather: "weather.home",
      mode: "input_select.house_mode",
      players: null,  // media players to show, in order; default: every media player
      watch_path: null,  // where "Find a movie" goes; without it the button opens the player
      exclude_floors: ["outside"],
      outside_floor: "outside",
      scenes: DEFAULT_SCENES,
      ...(config || {}),
    };
    this._room = null;
    this._render(true);
  }

  set hass(hass) {
    this._hass = hass;
    if (this._timer) return;
    this._timer = setTimeout(() => {
      this._timer = null;
      this._render();
    }, 120);
  }

  connectedCallback() {
    ensureFonts();
    this._tick = setInterval(() => this._render(), 30000);  // greeting and clock
  }

  disconnectedCallback() {
    clearInterval(this._tick);
  }

  getCardSize() {
    return 14;
  }

  getGridOptions() {
    return { columns: "full", rows: "auto" };
  }

  // ---------------------------------------------------------------- model
  _areaOf(eid) {
    const e = this._hass.entities?.[eid];
    if (!e || e.hidden || e.entity_category) return null;
    return e.area_id || this._hass.devices?.[e.device_id]?.area_id || null;
  }

  _model() {
    const h = this._hass;
    const c = this._config;
    const byArea = {};
    for (const eid of Object.keys(h.states)) {
      const a = this._areaOf(eid);
      if (a) (byArea[a] = byArea[a] || []).push(eid);
    }
    const floors = Object.values(h.floors || {}).sort((x, y) => (x.level ?? 99) - (y.level ?? 99));
    // "Downstairs" / "Upstairs" when the floor has that alias (as in the design), else its name.
    const floorName = (id) => {
      const f = h.floors?.[id];
      if (!f) return "";
      const alias = (f.aliases || []).find((x) => /^(downstairs|upstairs|outside)$/i.test(x));
      return alias ? alias[0].toUpperCase() + alias.slice(1).toLowerCase() : f.name;
    };
    // Floors in level order; within a floor, the order the areas have in Home Assistant.
    const rank = (a) => {
      const i = floors.findIndex((f) => f.floor_id === a.floor_id);
      return i < 0 ? floors.length : i;
    };
    const areas = Object.values(h.areas || {})
      .filter((a) => !c.exclude_floors.includes(a.floor_id))
      .map((a, i) => [a, i])
      .sort(([x, i], [y, j]) => rank(x) - rank(y) || i - j)
      .map(([a]) => a);
    const rooms = areas.map((a) => {
      const ents = byArea[a.area_id] || [];
      const st = (e) => h.states[e];
      const lights = ents.filter((e) => e.startsWith("light."));
      const on = lights.filter((e) => st(e)?.state === "on").length;
      const agg = h.states[`binary_sensor.ruview_${a.area_id}_presence`];
      const sensors = ents.filter((e) => e.startsWith("binary_sensor.") && !RUVIEW_NODE.test(e)
        && PRESENCE_CLASSES.includes(st(e)?.attributes?.device_class));
      const live = sensors.filter((e) => !bad(st(e)));
      if (agg && !bad(agg)) live.push(agg.entity_id);
      const hasPresence = sensors.length > 0 || !!agg;
      const occupied = live.some((e) => h.states[e].state === "on");
      let temp = null;
      const tid = a.temperature_entity_id;
      const temps = (tid ? [tid] : ents.filter((e) => e.startsWith("sensor.") && st(e)?.attributes?.device_class === "temperature"))
        .map((e) => parseFloat(st(e)?.state)).filter((v) => !isNaN(v));
      if (temps.length) temp = Math.round(temps.reduce((s, v) => s + v, 0) / temps.length);
      let line;
      if (hasPresence) line = (occupied ? "Occupied" : "Empty") + (lights.length ? ` · ${on ? on + (on === 1 ? " light" : " lights") : "lights off"}` : "");
      else if (lights.length) line = on ? `${on} ${on === 1 ? "light" : "lights"} on` : "Lights off";
      else if (ents.length) line = `${ents.length} ${ents.length === 1 ? "device" : "devices"}`;
      else line = "Nothing set up yet";
      // The green ring means someone's there; with nothing to sense people, lights on stands in.
      return { id: a.area_id, name: a.name, icon: a.icon || guessIcon(a.name), floor: floorName(a.floor_id), temp, line,
        on: hasPresence ? occupied : on > 0, occupied, lights, ents, quiet: !hasPresence && !lights.length && !ents.length };
    });

    // Status chips: only the ones with something real behind them.
    const chips = [];
    const people = Object.keys(h.states).filter((e) => e.startsWith("person."));
    if (people.length) {
      const home = people.filter((p) => h.states[p].state === "home");
      const name = (p) => h.states[p].attributes.friendly_name || p.split(".")[1];
      chips.push({ text: home.length === people.length ? (people.length === 1 ? `${name(home[0])} is home` : "Everyone home")
        : home.length === 0 ? "Nobody home" : home.length === 1 ? `${name(home[0])} is home` : `${home.length} of ${people.length} home`,
        entity: people[0] });
    }
    // Doors: one chip. Named when there's one, counted when there are more.
    const nm = (e) => h.states[e].attributes.friendly_name || e;
    const locks = Object.keys(h.states).filter((e) => e.startsWith("lock.") && !bad(h.states[e]));
    if (locks.length) {
      const open = locks.filter((e) => h.states[e].state !== "locked");
      chips.push(locks.length === 1 ? { text: `${nm(locks[0])} ${h.states[locks[0]].state}`, entity: locks[0], warn: !!open.length }
        : open.length === 0 ? { text: "All doors locked", entity: locks[0] }
        : open.length === 1 ? { text: `${nm(open[0])} unlocked`, entity: open[0], warn: true }
        : { text: `${open.length} doors unlocked`, entity: open[0], warn: true });
    }
    const covers = Object.keys(h.states).filter((e) => e.startsWith("cover.") && ["garage", "gate"].includes(h.states[e].attributes.device_class) && !bad(h.states[e]));
    if (covers.length) {
      const open = covers.filter((e) => h.states[e].state !== "closed");
      chips.push(covers.length === 1 ? { text: `${nm(covers[0])} ${h.states[covers[0]].state}`, entity: covers[0], warn: !!open.length }
        : open.length ? { text: `${nm(open[0])} ${h.states[open[0]].state}`, entity: open[0], warn: true }
        : { text: "Garage and gates closed", entity: covers[0] });
    }
    const allLights = Object.keys(h.states).filter((e) => e.startsWith("light.") && this._hass.entities?.[e] && !this._hass.entities[e].hidden);
    if (allLights.length) {
      const n = allLights.filter((e) => h.states[e].state === "on").length;
      chips.push({ text: n ? `${n} ${n === 1 ? "light" : "lights"} on` : "All lights off" });
    }
    const mode = h.states[c.mode];
    if (mode && !bad(mode)) chips.push({ text: `${mode.state} mode`, entity: c.mode, accent: true });

    // Media: the first configured player that's playing or paused, else the first that exists.
    const players = (c.players || Object.keys(h.states).filter((e) => e.startsWith("media_player.")).sort())
      .map((p) => h.states[p]).filter((p) => p && !bad(p));
    const player = players.find((p) => p.state === "playing") || players.find((p) => p.state === "paused") || players[0] || null;

    // Outside: the areas on the outside floor, with a camera if one is there.
    const outside = Object.values(h.areas || {}).filter((a) => a.floor_id === c.outside_floor).slice(0, 2).map((a) => {
      const ents = byArea[a.area_id] || [];
      const cam = ents.find((e) => e.startsWith("camera.") && !bad(h.states[e]));
      const motion = ents.filter((e) => e.startsWith("binary_sensor.") && PRESENCE_CLASSES.includes(h.states[e]?.attributes?.device_class));
      let sub = cam ? "Live" : "No camera yet";
      if (motion.length) {
        const last = motion.map((e) => h.states[e]).sort((x, y) => new Date(y.last_changed) - new Date(x.last_changed))[0];
        const mins = Math.round((Date.now() - new Date(last.last_changed)) / 60000);
        sub = last.state === "on" ? "Movement now" : mins < 120 ? `Movement ${mins} min ago` : "Quiet";
      }
      return { id: a.area_id, name: a.name, cam, pic: cam ? h.states[cam].attributes.entity_picture : null, sub };
    });
    return { rooms, chips, player, outside };
  }

  _subline() {
    const now = new Date();
    const date = now.toLocaleDateString("en-AU", { weekday: "long", day: "numeric", month: "long" }).replace(",", "");
    const time = now.toLocaleTimeString("en-AU", { hour: "numeric", minute: "2-digit" }).replace(/\s/g, " ").toLowerCase();
    const w = this._hass.states[this._config.weather];
    let wx = "";
    if (w && !bad(w)) {
      const t = w.attributes.temperature;
      wx = ` · ${t != null ? Math.round(t) + "°" : ""} outside${WEATHER[w.state] ? ", " + WEATHER[w.state] : ""}`;
    }
    return `${date} · ${time}${wx}`;
  }

  _greeting() {
    const hr = new Date().getHours();
    return hr < 5 ? "Good night" : hr < 12 ? "Good morning" : hr < 17 ? "Good afternoon" : hr < 22 ? "Good evening" : "Good night";
  }

  // ---------------------------------------------------------------- view
  _render(force) {
    if (!this._hass || !this._config) return;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const p = this._hass.themes?.darkMode ? PALETTE.dark : PALETTE.light;
    const m = this._model();
    const keepFocus = this.shadowRoot.activeElement?.dataset?.key;
    this.shadowRoot.innerHTML = `<style>${this._css(p)}</style>${this._html(m)}`;
    this._wire(m);
    if (keepFocus) this.shadowRoot.querySelector(`[data-key="${keepFocus}"]`)?.focus();
  }

  _css(p) {
    return `
      :host { display: block; }
      * { box-sizing: border-box; }
      button { font: inherit; cursor: pointer; }
      .page { height: calc(100vh - var(--header-height, 56px) - env(safe-area-inset-top, 0px)); min-height: 640px; padding: 32px; background: ${p.bg}; color: ${p.ink};
        font-family: "KEEP Inter", Inter, system-ui, sans-serif; display: flex; flex-direction: column; gap: 20px; }
      .cq { container-type: inline-size; }
      .head { font-family: "KEEP Manrope", Manrope, system-ui, sans-serif; }
      header { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; }
      h1 { margin: 0; font-size: 36px; font-weight: 800; letter-spacing: -0.5px; line-height: 1.15; }
      .sub { margin: 4px 0 0; font-size: 16px; color: ${p.muted}; }
      .ask { height: 52px; padding: 0 22px; border-radius: 26px; border: 0; background: ${p.dark}; color: ${p.darkFg};
        font-weight: 600; font-size: 16px; display: flex; align-items: center; gap: 10px; flex: none; }
      .chips { display: flex; gap: 10px; flex-wrap: wrap; }
      .chip { padding: 10px 16px; border-radius: 22px; background: ${p.card}; color: ${p.ink}; font-size: 15px; font-weight: 500; border: 0; }
      .chip.accent { background: ${p.accentBg}; color: ${p.accentFg}; font-weight: 600; }
      .chip.warn { background: ${p.warnBg}; color: ${p.warnFg}; font-weight: 600; }
      .main { flex: 1; display: grid; grid-template-columns: 2fr 1fr; gap: 24px; min-height: 0; }
      .rooms { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); grid-auto-rows: minmax(0, 1fr); gap: 16px; min-height: 0; }
      .tile { border: 0; border-radius: 20px; padding: 18px; display: flex; flex-direction: column; justify-content: space-between;
        color: ${p.ink}; background: ${p.tileOff}; text-align: left; min-height: 0; overflow: hidden; -webkit-tap-highlight-color: transparent; }
      .tile.on { background: ${p.card}; box-shadow: 0 0 0 2px ${p.ring} inset; }
      .tile .top { display: flex; justify-content: space-between; align-items: flex-start; width: 100%; }
      .ic { width: 40px; height: 40px; border-radius: 12px; display: grid; place-items: center; background: ${p.iconOff}; color: ${p.iconOffFg}; --mdc-icon-size: 22px; }
      .tile.on .ic { background: ${p.iconOn}; color: ${p.iconOnFg}; }
      .temp { font-size: 22px; font-weight: 700; }
      .meta { display: flex; flex-direction: column; gap: 4px; width: 100%; }
      .floor { font-size: 12px; font-weight: 600; letter-spacing: 0.6px; text-transform: uppercase; color: ${p.label}; }
      .name { font-size: 20px; font-weight: 700; }
      .state { font-size: 14px; font-weight: 500; color: ${p.muted}; }
      .tile.on .state { color: ${p.okFg}; }
      .tile.quiet .state { opacity: 0.8; }
      aside { display: flex; flex-direction: column; gap: 16px; min-height: 0; }
      .panel { background: ${p.card}; border-radius: 20px; padding: 18px; }
      h2 { margin: 0 0 12px; font-size: 17px; font-weight: 700; }
      .scenes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
      .scene { height: 52px; border-radius: 14px; border: 0; background: ${p.soft}; font-weight: 600; font-size: 15px; color: ${p.ink}; }
      .scene.busy { background: ${p.accentBg}; color: ${p.accentFg}; }
      .media { background: ${p.dark}; color: ${p.darkFg}; border-radius: 20px; padding: 18px; display: flex; flex-direction: column; gap: 10px; }
      .eyebrow { font-size: 12px; font-weight: 600; letter-spacing: 0.6px; text-transform: uppercase; color: ${p.darkLabel}; }
      .title { font-size: 19px; font-weight: 700; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .row { display: flex; gap: 10px; }
      .find { flex: 1; height: 46px; border-radius: 12px; border: 0; background: ${p.darkFg}; color: ${p.dark}; font-weight: 600; font-size: 15px; }
      .sq { width: 46px; height: 46px; border-radius: 12px; border: 1px solid ${p.darkLine}; background: transparent; color: ${p.darkFg}; display: grid; place-items: center; }
      .outside { flex: 1; min-height: 0; overflow: hidden; background: ${p.card}; border-radius: 20px; padding: 18px; display: flex; flex-direction: column; gap: 12px; }
      .outside h2 { margin: 0; }
      .cams { flex: 1; min-height: 0; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
      .cam { position: relative; overflow: hidden; border: 0; border-radius: 14px; background: ${p.cam}; color: #FFFFFF; display: flex; flex-direction: column;
        justify-content: flex-end; align-items: flex-start; padding: 12px; gap: 2px; text-align: left; min-height: 64px; }
      .cam img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
      .cam span { position: relative; }
      .cam .n { font-weight: 600; font-size: 15px; }
      .cam .s { font-size: 13px; color: ${p.camLabel}; }
      .cam.live::before { content: ""; position: absolute; inset: 0; background: linear-gradient(transparent 45%, rgba(0,0,0,0.6)); z-index: 1; }
      .cam.live span { z-index: 2; }
      button:focus-visible { outline: 3px solid ${p.ring}; outline-offset: 2px; }
      .sheet-wrap { position: fixed; inset: 0; background: ${p.scrim}; display: grid; place-items: center; z-index: 10; padding: 16px; }
      .sheet { width: min(560px, 100%); max-height: 85vh; overflow: auto; background: ${p.card}; color: ${p.ink}; border-radius: 24px; padding: 22px; }
      .sheet header { align-items: center; margin-bottom: 14px; }
      .sheet h3 { margin: 0; font-size: 24px; font-weight: 800; }
      .x { width: 44px; height: 44px; border-radius: 22px; border: 0; background: ${p.soft}; color: ${p.ink}; display: grid; place-items: center; }
      .ent { display: flex; align-items: center; gap: 12px; padding: 10px 0; border-top: 1px solid ${p.iconOff}; }
      .ent:first-of-type { border-top: 0; }
      .ent .ic { flex: none; }
      .ent .t { flex: 1; min-width: 0; }
      .ent .t b { display: block; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .ent .t span { font-size: 13px; color: ${p.muted}; }
      .ent .more { border: 0; background: transparent; color: inherit; text-align: left; padding: 0; display: flex; gap: 12px; align-items: center; flex: 1; min-width: 0; }
      .switch { width: 52px; height: 32px; border-radius: 16px; border: 0; background: ${p.iconOff}; position: relative; flex: none; }
      .switch::after { content: ""; position: absolute; top: 4px; left: 4px; width: 24px; height: 24px; border-radius: 12px; background: #FFFFFF; transition: left .15s; box-shadow: 0 1px 2px rgba(0,0,0,.2); }
      .switch[aria-checked="true"] { background: ${p.ring}; }
      .switch[aria-checked="true"]::after { left: 24px; }
      input[type=range] { width: 100%; accent-color: ${p.ring}; margin: 6px 0 0; }
      .empty { color: ${p.muted}; padding: 6px 0 2px; }
      @container (max-width: 1000px) {
        .page { padding: 20px; height: auto; }
        .rooms { grid-auto-rows: minmax(140px, auto); }
        .tile { min-height: 140px; }
        .main { grid-template-columns: minmax(0, 1fr); }
        aside { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
        .outside { grid-column: 1 / -1; overflow: visible; }
        .cam { min-height: 110px; }
      }
      @container (max-width: 640px) {
        .page { padding: 16px; gap: 16px; }
        h1 { font-size: 30px; }
        header { flex-direction: column; align-items: stretch; }
        .ask { justify-content: center; }
        .chips { flex-wrap: nowrap; overflow-x: auto; margin: 0 -16px; padding: 0 16px; scrollbar-width: none; }
        .chip { flex: none; }
        .rooms { grid-template-columns: repeat(2, minmax(0, 1fr)); grid-auto-rows: minmax(132px, auto); gap: 12px; }
        .tile { min-height: 132px; padding: 14px; }
        .name { font-size: 18px; }
        aside { display: flex; }
      }`;
  }

  _html(m) {
    const c = this._config;
    const tiles = m.rooms.map((r) => `
      <button type="button" class="tile${r.on ? " on" : ""}${r.quiet ? " quiet" : ""}" data-room="${esc(r.id)}" data-key="room-${esc(r.id)}"
        aria-label="${esc(r.name)}: ${esc(r.line)}${r.lights.length ? ". Hold to switch the lights" : ""}">
        <span class="top"><span class="ic"><ha-icon icon="${esc(r.icon)}"></ha-icon></span>
          <span class="temp head">${r.temp != null ? r.temp + "°" : ""}</span></span>
        <span class="meta"><span class="floor">${esc(r.floor)}</span><span class="name head">${esc(r.name)}</span>
          <span class="state">${esc(r.line)}</span></span>
      </button>`).join("");
    const chips = m.chips.map((ch, i) => ch.entity
      ? `<button type="button" class="chip${ch.accent ? " accent" : ""}${ch.warn ? " warn" : ""}" data-more="${esc(ch.entity)}" data-key="chip-${i}">${esc(ch.text)}</button>`
      : `<span class="chip">${esc(ch.text)}</span>`).join("");
    const scenes = (c.scenes || []).filter((s) => this._hass.states[s.script]).map((s, i) => `
      <button type="button" class="scene${this._hass.states[s.script].state === "on" ? " busy" : ""}" data-scene="${esc(s.script)}" data-key="scene-${i}">${esc(s.name)}</button>`).join("");
    const pl = m.player;
    let media = "";
    if (pl) {
      const a = pl.attributes;
      const where = (this._hass.areas?.[this._areaOf(pl.entity_id)]?.name) || a.friendly_name;
      const src = a.app_name || a.source || "";
      const playing = pl.state === "playing" || pl.state === "paused";
      const title = playing ? (a.media_title || "Playing") + (a.media_artist ? ` · ${a.media_artist}` : "") : pl.state === "off" ? "Off" : "Nothing playing";
      media = `<section class="media" aria-label="Now playing">
        <span class="eyebrow">${esc(where)}${src ? " · " + esc(src) : ""}</span>
        <span class="title head">${esc(title)}</span>
        <div class="row">
          <button type="button" class="find" ${c.watch_path ? `data-nav="${esc(c.watch_path)}"` : `data-more="${esc(pl.entity_id)}"`} data-key="find">Find a movie</button>
          ${playing ? `<button type="button" class="sq" data-playpause="${esc(pl.entity_id)}" data-key="pp" aria-label="${pl.state === "playing" ? "Pause" : "Play"}">${pl.state === "playing" ? SVG.pause : SVG.play}</button>`
            : `<button type="button" class="sq" data-more="${esc(pl.entity_id)}" data-key="tv" aria-label="Choose what to play on">${SVG.tv}</button>`}
        </div></section>`;
    }
    const cams = m.outside.map((o) => `
      <button type="button" class="cam${o.pic ? " live" : ""}" ${o.cam ? `data-more="${esc(o.cam)}"` : `data-room="${esc(o.id)}"`} data-key="cam-${esc(o.id)}">
        ${o.pic ? `<img src="${esc(o.pic)}" alt="">` : ""}<span class="n">${esc(o.name)}</span><span class="s">${esc(o.sub)}</span></button>`).join("");
    return `<div class="cq"><div class="page">
      <header>
        <div><h1 class="head">${esc(this._greeting())}</h1><p class="sub">${esc(this._subline())}</p></div>
        <button type="button" class="ask" data-assist="1" data-key="ask">${SVG.mic}Ask KEEP</button>
      </header>
      ${chips ? `<div class="chips">${chips}</div>` : ""}
      <div class="main">
        <section class="rooms" aria-label="Rooms">${tiles}</section>
        <aside>
          ${scenes ? `<section class="panel"><h2 class="head">Scenes</h2><div class="scenes">${scenes}</div></section>` : ""}
          ${media}
          ${cams ? `<section class="outside"><h2 class="head">Outside</h2><div class="cams">${cams}</div></section>` : ""}
        </aside>
      </div>
      ${this._room ? this._sheet() : ""}
    </div></div>`;
  }

  _sheet() {
    const h = this._hass;
    const a = h.areas?.[this._room];
    if (!a) return "";
    const order = (e) => ["light", "switch", "fan", "climate", "media_player", "cover", "lock", "binary_sensor", "sensor"].indexOf(e.split(".")[0]);
    const ents = Object.keys(h.states).filter((e) => this._areaOf(e) === this._room)
      .sort((x, y) => ((order(x) + 99) % 99) - ((order(y) + 99) % 99) || x.localeCompare(y));
    const rows = ents.map((e) => {
      const s = h.states[e];
      const dom = e.split(".")[0];
      const name = s.attributes.friendly_name || e;
      const val = typeof h.formatEntityState === "function" ? h.formatEntityState(s)
        : s.attributes.unit_of_measurement ? `${s.state} ${s.attributes.unit_of_measurement}` : s.state.replace(/_/g, " ");
      const toggle = ["light", "switch", "fan"].includes(dom) && !bad(s)
        ? `<button type="button" class="switch" role="switch" aria-checked="${s.state === "on"}" aria-label="${esc(name)}" data-toggle="${esc(e)}" data-key="tg-${esc(e)}"></button>` : "";
      const dim = dom === "light" && s.state === "on" && (s.attributes.supported_color_modes || []).some((m) => m !== "onoff")
        ? `<input type="range" min="1" max="100" value="${Math.round((s.attributes.brightness || 255) / 2.55)}" data-dim="${esc(e)}" aria-label="${esc(name)} brightness">` : "";
      return `<div class="ent"><button type="button" class="more" data-more="${esc(e)}" data-key="m-${esc(e)}">
          <span class="ic"><ha-state-icon></ha-state-icon></span><span class="t"><b>${esc(name)}</b><span>${esc(val)}</span>${dim}</span></button>${toggle}</div>`;
    }).join("");
    return `<div class="sheet-wrap" data-close="1"><div class="sheet" role="dialog" aria-modal="true" aria-label="${esc(a.name)}">
      <header><h3 class="head">${esc(a.name)}</h3><button type="button" class="x" data-close="1" data-key="close" aria-label="Close">${SVG.close}</button></header>
      ${rows || `<p class="empty">Nothing is in this room yet. In Home Assistant, give a device this area and it appears here and on the tile.</p>`}
    </div></div>`;
  }

  _wire(m) {
    const root = this.shadowRoot;
    root.querySelectorAll(".sheet ha-state-icon").forEach((el, i) => {
      const id = root.querySelectorAll(".sheet .more")[i]?.dataset.more;
      if (id) { el.hass = this._hass; el.stateObj = this._hass.states[id]; }
    });
    root.querySelectorAll("[data-room]").forEach((el) => {
      let timer = null, held = false;
      const room = m.rooms.find((r) => r.id === el.dataset.room);
      el.addEventListener("pointerdown", () => {
        held = false;
        if (!room || !room.lights.length) return;
        timer = setTimeout(() => {
          held = true;
          const anyOn = room.lights.some((l) => this._hass.states[l]?.state === "on");
          this._hass.callService("light", anyOn ? "turn_off" : "turn_on", {}, { area_id: room.id });
        }, 550);
      });
      const cancel = () => clearTimeout(timer);
      el.addEventListener("pointerup", cancel);
      el.addEventListener("pointerleave", cancel);
      el.addEventListener("contextmenu", (ev) => ev.preventDefault());
      el.addEventListener("click", () => {
        if (held) return;
        this._room = el.dataset.room;
        this._render();
        root.querySelector(".x")?.focus();
      });
    });
    root.querySelectorAll("[data-more]").forEach((el) => el.addEventListener("click", (ev) => {
      ev.stopPropagation();
      this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId: el.dataset.more }, bubbles: true, composed: true }));
    }));
    root.querySelectorAll("[data-scene]").forEach((el) => el.addEventListener("click", () => {
      this._hass.callService("script", "turn_on", {}, { entity_id: el.dataset.scene });
    }));
    root.querySelectorAll("[data-toggle]").forEach((el) => el.addEventListener("click", (ev) => {
      ev.stopPropagation();
      this._hass.callService("homeassistant", "toggle", {}, { entity_id: el.dataset.toggle });
    }));
    root.querySelectorAll("[data-dim]").forEach((el) => {
      el.addEventListener("click", (ev) => ev.stopPropagation());
      el.addEventListener("change", () => this._hass.callService("light", "turn_on", { brightness_pct: Number(el.value) }, { entity_id: el.dataset.dim }));
    });
    root.querySelectorAll("[data-playpause]").forEach((el) => el.addEventListener("click", () => {
      this._hass.callService("media_player", "media_play_pause", {}, { entity_id: el.dataset.playpause });
    }));
    root.querySelectorAll("[data-nav]").forEach((el) => el.addEventListener("click", () => {
      history.pushState(null, "", el.dataset.nav);
      window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
    }));
    root.querySelector("[data-assist]")?.addEventListener("click", () => {
      this.dispatchEvent(new CustomEvent("hass-action", {
        detail: { config: { tap_action: { action: "assist", start_listening: true } }, action: "tap" }, bubbles: true, composed: true }));
    });
    root.querySelectorAll("[data-close]").forEach((el) => el.addEventListener("click", (ev) => {
      if (ev.target !== el && !el.classList.contains("x")) return;
      this._room = null;
      this._render();
    }));
    if (this._room) {
      root.querySelector(".sheet-wrap")?.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape") { this._room = null; this._render(); }
      });
    }
  }
}

if (!customElements.get("keep-hearth-card")) {
  customElements.define("keep-hearth-card", KeepHearthCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: "keep-hearth-card", name: "KEEP Hearth", description: "The KEEP home screen: rooms, scenes, now playing and outside.", preview: false });
}
