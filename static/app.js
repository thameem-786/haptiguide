/* ==========================================================================
   HaptiGuide AI — Complete Functional Dashboard & Navigation Frontend
   - Live Settings store synced with localStorage + Flask /api/settings
   - Backend A* routing, dynamic obstacle rerouting & SSE real-time events
   - Shared interactive MCET ECE Map (Dashboard + Map & Navigation page)
   - Animated human user avatar + directional & stairs animations
   - 8-cue Animated Haptic Feedback Guide with real ESP32 ack status
   ========================================================================== */

"use strict";

/* ── Helpers ──────────────────────────────────────────────────────────── */
const $ = id => document.getElementById(id);
const on = (id, evt, fn) => { const el = $(id); if (el) el.addEventListener(evt, fn); };
const qs = (sel, ctx = document) => ctx.querySelector(sel);
const qsa = (sel, ctx = document) => [...ctx.querySelectorAll(sel)];

async function safeJson(res) {
  const ct = res.headers.get("content-type") || "";
  if (!ct.includes("application/json")) {
    const txt = await res.text();
    throw new Error(`Server returned HTTP ${res.status} (non-JSON). Restart Flask & hard-refresh (Ctrl+Shift+R).`);
  }
  return res.json();
}

/* ── Toast ────────────────────────────────────────────────────────────── */
let toastTimer;
function notify(message) {
  const toast = $("toast");
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 3200);
}

/* ══════════════════════════════════════════════════════════════════════
   1. CENTRALIZED SETTINGS STORE (live UI + localStorage + Flask sync)
   ══════════════════════════════════════════════════════════════════════ */
const SETTINGS_KEY = "haptiguide_settings_v2";
const DEFAULT_SETTINGS = {
  theme: "glass",
  glassIntensity: 75,
  cardOpacity: 72,
  animations: true,
  reducedMotion: false,
  transitionSpeed: "normal",
  pollInterval: 1500,
  connectionTimeout: 5000,
  vibrationIntensity: 80,
  pulseDuration: 300,
  turnPreviewDist: 5,
  obstacleAlert: true,
  disconnectAlert: true,
  batteryAlert: true,
  batteryThreshold: 20,
  dateFormat: "short",
  clockFormat: "12",
};

let settings = { ...DEFAULT_SETTINGS };
let connected = false;
let navigating = false;
let hapticsOn = true;

function loadLocalSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem(SETTINGS_KEY));
    if (saved && typeof saved === "object") settings = { ...DEFAULT_SETTINGS, ...saved };
  } catch { /* ignore */ }
}

function saveLocalSettings() {
  try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings)); } catch { /* ignore */ }
}

function applySettingsVisuals() {
  const root = document.documentElement;
  const body = document.body;

  // Theme
  body.classList.remove("theme-light", "theme-dark", "theme-glass");
  body.classList.add(`theme-${settings.theme || "glass"}`);

  // Glass blur intensity (0..100 -> 0px..22px)
  const blurPx = Math.round((settings.glassIntensity / 100) * 22);
  root.style.setProperty("--glass-blur", `${blurPx}px`);

  // Card opacity (40..100)
  const op = (settings.cardOpacity / 100).toFixed(2);
  if (settings.theme === "dark") {
    root.style.setProperty("--card-bg", `rgba(20, 36, 59, ${op})`);
  } else {
    root.style.setProperty("--card-bg", `rgba(255, 255, 255, ${op})`);
  }

  // Animations & Reduced Motion
  const sysReduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const disableAnim = !settings.animations || settings.reducedMotion || sysReduced;
  body.classList.toggle("no-animations", !settings.animations);
  body.classList.toggle("reduced-motion", Boolean(settings.reducedMotion || sysReduced));

  if (disableAnim) {
    root.style.setProperty("--t-fast", "0ms");
    root.style.setProperty("--t-normal", "0ms");
    root.style.setProperty("--t-slow", "0ms");
    root.style.setProperty("--t-page", "0ms");
  } else {
    const map = {
      fast:   { fast: "90ms",  normal: "140ms", slow: "220ms", page: "180ms" },
      normal: { fast: "150ms", normal: "220ms", slow: "350ms", page: "320ms" },
      slow:   { fast: "250ms", normal: "380ms", slow: "520ms", page: "460ms" },
    }[settings.transitionSpeed || "normal"];
    root.style.setProperty("--t-fast", map.fast);
    root.style.setProperty("--t-normal", map.normal);
    root.style.setProperty("--t-slow", map.slow);
    root.style.setProperty("--t-page", map.page);
  }

  // Update live value badges & Haptic Guide readouts
  if ($("valGlass")) $("valGlass").textContent = `${settings.glassIntensity}%`;
  if ($("valOpacity")) $("valOpacity").textContent = `${settings.cardOpacity}%`;
  if ($("valIntensity")) $("valIntensity").textContent = `${settings.vibrationIntensity}%`;
  if ($("hapticGuideIntensity")) $("hapticGuideIntensity").textContent = `${settings.vibrationIntensity}%`;
  if ($("hapticGuideDuration")) $("hapticGuideDuration").textContent = `${settings.pulseDuration} ms`;

  updateClock();
}

function populateSettingsControls() {
  const setVal = (id, v) => { const el = $(id); if (el) el.value = v; };
  const setChk = (id, v) => { const el = $(id); if (el) el.checked = Boolean(v); };

  setVal("settingTheme", settings.theme);
  setVal("settingGlass", settings.glassIntensity);
  setVal("settingOpacity", settings.cardOpacity);
  setChk("settingAnimations", settings.animations);
  setChk("settingReducedMotion", settings.reducedMotion);
  setVal("settingTransitionSpeed", settings.transitionSpeed);
  setVal("settingPollInterval", settings.pollInterval);
  setVal("settingTimeout", settings.connectionTimeout);
  setVal("settingIntensity", settings.vibrationIntensity);
  setVal("settingPulseDuration", settings.pulseDuration);
  setVal("settingTurnPreview", settings.turnPreviewDist);
  setChk("settingObstacleAlert", settings.obstacleAlert);
  setChk("settingDisconnectAlert", settings.disconnectAlert);
  setChk("settingBatteryAlert", settings.batteryAlert);
  setVal("settingBatteryThreshold", settings.batteryThreshold);
  setVal("settingDateFormat", settings.dateFormat);
  setVal("settingClockFormat", settings.clockFormat);
  applySettingsVisuals();
}

function updateHapticAckUI(ackStatus, espOnline) {
  const badges = [$("hapticAckBadge"), $("hapticSyncStatus")];
  badges.forEach(el => {
    if (!el) return;
    el.classList.remove("pending", "acknowledged", "offline");
    if (!espOnline) {
      el.classList.add("offline");
      el.textContent = "ESP32 Offline — Not Applied";
    } else if (ackStatus === "pending") {
      el.classList.add("pending");
      el.textContent = "Sent to ESP32 — Awaiting Ack";
    } else if (ackStatus === "acknowledged") {
      el.classList.add("acknowledged");
      el.textContent = "Acknowledged by ESP32";
    } else {
      el.textContent = "ESP32 Ready (Idle)";
    }
  });
}

let _syncTimer = null;
async function syncSettingsToBackend(showToast = false) {
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settings),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Settings sync failed");
    if (data.haptic_sync) {
      updateHapticAckUI(data.haptic_sync.status, data.esp32_online);
    }
    if (showToast) {
      const badge = $("settingsSavedBadge");
      if (badge) {
        badge.classList.add("visible");
        setTimeout(() => badge.classList.remove("visible"), 2500);
      }
      notify(data.esp32_online
        ? "Settings saved & queued for ESP32."
        : "Settings saved locally & on server (ESP32 offline).");
    }
  } catch (err) {
    if (showToast) notify("Failed to save settings to server: " + err.message);
  }
}

function bindLiveSetting(id, key, type = "str", syncBackend = false) {
  const el = $(id);
  if (!el) return;
  const handler = () => {
    if (type === "bool") settings[key] = el.checked;
    else if (type === "num") settings[key] = Number(el.value);
    else settings[key] = el.value;

    saveLocalSettings();
    applySettingsVisuals();

    if (key === "pollInterval") updatePollInterval();
    if (syncBackend) {
      clearTimeout(_syncTimer);
      _syncTimer = setTimeout(() => syncSettingsToBackend(false), 200);
    }
  };
  el.addEventListener("input", handler);
  el.addEventListener("change", handler);
}

function initSettingsBindings() {
  bindLiveSetting("settingTheme", "theme", "str", true);
  bindLiveSetting("settingGlass", "glassIntensity", "num", true);
  bindLiveSetting("settingOpacity", "cardOpacity", "num", true);
  bindLiveSetting("settingAnimations", "animations", "bool", true);
  bindLiveSetting("settingReducedMotion", "reducedMotion", "bool", true);
  bindLiveSetting("settingTransitionSpeed", "transitionSpeed", "str", true);
  bindLiveSetting("settingPollInterval", "pollInterval", "num", true);
  bindLiveSetting("settingTimeout", "connectionTimeout", "num", true);
  bindLiveSetting("settingIntensity", "vibrationIntensity", "num", true);
  bindLiveSetting("settingPulseDuration", "pulseDuration", "num", true);
  bindLiveSetting("settingTurnPreview", "turnPreviewDist", "num", true);
  bindLiveSetting("settingObstacleAlert", "obstacleAlert", "bool", true);
  bindLiveSetting("settingDisconnectAlert", "disconnectAlert", "bool", true);
  bindLiveSetting("settingBatteryAlert", "batteryAlert", "bool", true);
  bindLiveSetting("settingBatteryThreshold", "batteryThreshold", "num", true);
  bindLiveSetting("settingDateFormat", "dateFormat", "str", true);
  bindLiveSetting("settingClockFormat", "clockFormat", "str", true);

  on("saveSettingsBtn", "click", () => {
    saveLocalSettings();
    applySettingsVisuals();
    syncSettingsToBackend(true);
  });

  on("resetSettingsBtn", "click", () => {
    settings = { ...DEFAULT_SETTINGS };
    saveLocalSettings();
    populateSettingsControls();
    updatePollInterval();
    syncSettingsToBackend(true);
    notify("Settings reset to defaults.");
  });
}

/* ══════════════════════════════════════════════════════════════════════
   2. CLOCK
   ══════════════════════════════════════════════════════════════════════ */
function updateClock() {
  const now = new Date();
  const dateOpts = settings.dateFormat === "long"
    ? { weekday: "long", day: "numeric", month: "long", year: "numeric" }
    : { weekday: "short", day: "2-digit", month: "short", year: "numeric" };
  if ($("dateText")) $("dateText").textContent = now.toLocaleDateString("en-US", dateOpts);
  if ($("timeText")) $("timeText").textContent = now.toLocaleTimeString("en-US", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: settings.clockFormat === "12",
  });
}
setInterval(updateClock, 15000);

/* ══════════════════════════════════════════════════════════════════════
   3. MULTI-PAGE NAVIGATION + SHARED MAP DOCKING
   ══════════════════════════════════════════════════════════════════════ */
const PAGE_MAP = {
  dashboard:   "page-dashboard",
  map:         "page-map",
  destination: "page-destination",
  liveview:    "page-liveview",
  device:      "page-device",
  trips:       "page-trips",
  manual:      "page-manual",
  settings:    "page-settings",
};

let currentPage = "dashboard";

function positionIndicator(activeBtn) {
  const indicator = $("sidebarIndicator");
  if (!indicator || !activeBtn) return;
  indicator.style.top = activeBtn.offsetTop + "px";
}

function dockMapForPage(pageKey) {
  const mapCard = $("sharedMapCard");
  if (!mapCard) return;
  if (pageKey === "map" && $("mapPageSlot")) {
    $("mapPageSlot").appendChild(mapCard);
  } else if ($("dashboardMapSlot")) {
    $("dashboardMapSlot").appendChild(mapCard);
  }
}

function navigateTo(pageKey) {
  if (!PAGE_MAP[pageKey]) return;
  currentPage = pageKey;

  dockMapForPage(pageKey);

  qsa(".page-section").forEach(sec => sec.classList.remove("active"));
  const target = $(PAGE_MAP[pageKey]);
  if (target) target.classList.add("active");

  qsa(".nav-item").forEach(btn => {
    const isActive = btn.dataset.page === pageKey;
    btn.classList.toggle("active", isActive);
    if (isActive) positionIndicator(btn);
  });
  qsa(".mobile-nav-item").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.page === pageKey);
  });

  const content = qs(".content");
  if (content) content.scrollTo({ top: 0, behavior: settings.animations ? "smooth" : "auto" });

  if (pageKey === "destination") buildDestinationGrid();
  if (pageKey === "trips") fetchAndRenderTrips();
  if (pageKey === "settings") populateSettingsControls();
}

qsa(".nav-item").forEach(btn => btn.addEventListener("click", () => navigateTo(btn.dataset.page)));
qsa(".mobile-nav-item").forEach(btn => btn.addEventListener("click", () => navigateTo(btn.dataset.page)));

/* ══════════════════════════════════════════════════════════════════════
   4. DESTINATIONS & BACKEND A* ROUTING
   ══════════════════════════════════════════════════════════════════════ */
const DESTINATIONS_DEFAULT = {
  e201:    "Communication Lab (E201)",
  e202:    "VLSI Lab (E202)",
  e203:    "Embedded Lab (E203)",
  male:    "Restroom (Male)",
  e204:    "Electronics Lab (E204)",
  e205:    "Faculty Room (E205)",
  lift:    "Lift",
  stairs1: "Staircase (ST-1)",
  stairs2: "Staircase (ST-2)",
  e206:    "Classroom (E206)",
  e207:    "Project Lab (E207)",
  e208:    "Seminar Hall (E208)",
  female:  "Restroom (Female)",
  open:    "Open Area",
};

let FLOORS_META = null;
let currentFloor = "Floor 2";
let DESTINATIONS = { ...DESTINATIONS_DEFAULT };
let START_POS = [420, 640];
let currentDestination = ($("destinationSelect") && $("destinationSelect").value) || "e204";
let activeRoute = null;
let userPos = [...START_POS];
let userHeading = 0;

function applyFloor(floorName) {
  if (!FLOORS_META || !FLOORS_META[floorName]) return;
  const f = FLOORS_META[floorName];
  currentFloor = floorName;
  DESTINATIONS = { ...f.destinations };
  START_POS = [...f.start];

  stopWalkPreview();
  walkSegIdx = 0;
  walkSegT = 0;
  walkCompleted = false;
  setUserAvatar(START_POS[0], START_POS[1], 0);
  if ($("walkProgressText")) $("walkProgressText").textContent = "At Start";

  // Swap floor plan image
  const imgEl = $("floorMapImage");
  if (imgEl) {
    imgEl.setAttribute("href", f.image);
  }

  // Rebuild clickable room targets
  const targets = $("roomClickTargets");
  if (targets && Array.isArray(f.rects)) {
    targets.innerHTML = "";
    f.rects.forEach(r => {
      const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      rect.setAttribute("data-destination", r.key);
      rect.setAttribute("x", r.x);
      rect.setAttribute("y", r.y);
      rect.setAttribute("width", r.w);
      rect.setAttribute("height", r.h);
      rect.addEventListener("click", () => {
        if (!obstaclePlaceMode) setDestination(r.key);
      });
      targets.appendChild(rect);
    });
  }

  // Rebuild destination dropdowns
  const keys = Object.keys(DESTINATIONS);
  const defaultKey = DESTINATIONS[currentDestination] ? currentDestination : keys[0];
  ["destinationSelect", "destinationSelectMap"].forEach(selId => {
    const sel = $(selId);
    if (!sel) return;
    sel.innerHTML = keys.map(k => `<option value="${k}">${DESTINATIONS[k]}</option>`).join("");
    sel.value = defaultKey;
  });

  if (currentPage === "destination") buildDestinationGrid();
  if ($("algoLabel")) $("algoLabel").textContent = `A* 4-dir Manhattan · MCET ECE ${floorName}`;
  setDestination(defaultKey, true);
  notify(`Switched map to ${floorName}`);
}

function buildDestinationGrid() {
  const grid = $("destinationGrid");
  if (!grid) return;
  grid.innerHTML = "";
  Object.entries(DESTINATIONS).forEach(([key, name]) => {
    const btn = document.createElement("button");
    btn.style.cssText = `
      padding:12px 14px; border:1px solid var(--card-border);
      border-radius:12px; background:var(--card-bg);
      cursor:pointer; text-align:left; font-size:13px; font-weight:600;
      color:var(--text); transition:background .2s,border-color .2s,transform .15s;
      display:flex; align-items:center; gap:10px;
    `;
    btn.innerHTML = `<span style="font-size:18px">📍</span><span>${name}</span>`;
    btn.addEventListener("click", () => {
      setDestination(key);
      if ($("destinationSelect")) $("destinationSelect").value = key;
      if ($("destinationSelectMap")) $("destinationSelectMap").value = key;
      navigateTo("map");
    });
    grid.appendChild(btn);
  });
}

let _mapStatusDot = null;
function setMapStatus(text) {
  const el = $("mapStatus");
  if (!el) return;
  if (!_mapStatusDot) { _mapStatusDot = document.createElement("i"); _mapStatusDot.className = "tiny-dot"; }
  el.replaceChildren(_mapStatusDot, " " + text);
}

function pathD(points) {
  if (!points || !points.length) return "";
  return points.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
}

function renderMapRoutes(routeData, blockedPts = null, altPts = null) {
  if ($("plannedRoute"))   $("plannedRoute").setAttribute("d", routeData && routeData.points ? pathD(routeData.points) : "");
  if ($("blockedRoute"))   $("blockedRoute").setAttribute("d", blockedPts ? pathD(blockedPts) : "");
  if ($("alternateRoute")) $("alternateRoute").setAttribute("d", altPts ? pathD(altPts) : "");

  const marker = $("destinationMarker");
  if (!marker) return;
  if (routeData && routeData.goal) {
    marker.setAttribute("transform", `translate(${routeData.goal[0]} ${routeData.goal[1]})`);
    marker.style.display = "";
  } else {
    marker.style.display = "none";
  }
}

function renderObstacles(obstacles = []) {
  const layer = $("dynamicObstaclesLayer");
  if (!layer) return;
  layer.innerHTML = "";
  obstacles.forEach(obs => {
    const g = document.createElementNS("http://www.w3.org/2000/svg", "g");
    g.setAttribute("transform", `translate(${obs.x} ${obs.y})`);
    g.innerHTML = `
      <circle r="${obs.radius_px || 24}" fill="#ef4444" fill-opacity="0.22" stroke="#ef4444" stroke-width="3" stroke-dasharray="6 4"/>
      <path d="M-10 -10 L10 10 M10 -10 L-10 10" stroke="#dc2626" stroke-width="5" stroke-linecap="round"/>
    `;
    layer.appendChild(g);
  });
}

function updateDirectionUI(dirCode, text, subtext, metersLeft, etaMin) {
  const icons = {
    GO_STRAIGHT: "↑",
    SLIGHT_LEFT: "↖",
    TURN_LEFT: "↰",
    SHARP_LEFT: "↰",
    SLIGHT_RIGHT: "↗",
    TURN_RIGHT: "↱",
    SHARP_RIGHT: "↱",
    STAIRS_AHEAD: "🪜",
    OBSTACLE: "⚠",
    PATH_BLOCKED: "🛑",
    DESTINATION_REACHED: "✓",
    STOP: "■",
  };
  const clsMap = {
    GO_STRAIGHT: "dir-straight",
    SLIGHT_LEFT: "dir-left",
    TURN_LEFT: "dir-left",
    SHARP_LEFT: "dir-left",
    SLIGHT_RIGHT: "dir-right",
    TURN_RIGHT: "dir-right",
    SHARP_RIGHT: "dir-right",
    STAIRS_AHEAD: "dir-stairs",
    OBSTACLE: "dir-obstacle",
    PATH_BLOCKED: "dir-blocked",
    DESTINATION_REACHED: "dir-arrived",
  };

  ["", "Map", "Dest"].forEach(suffix => {
    const inst = $(suffix ? "nextInstruction" + suffix : "nextInstruction");
    const icon = $(suffix ? "turnIcon" + suffix : "turnIcon");
    const dist = $(suffix ? "turnDistance" + suffix : "turnDistance");
    const eta  = $(suffix ? "eta" + suffix : "eta");
    const rem  = $(suffix ? "remainingDistance" + suffix : "remainingDistance");
    if (inst) inst.textContent = text;
    if (icon) {
      icon.textContent = icons[dirCode] || "↑";
      icon.className = "turn-icon " + (clsMap[dirCode] || "");
    }
    if (dist) dist.textContent = subtext;
    if (eta && etaMin !== undefined) eta.textContent = etaMin === "—" ? "—" : `${etaMin} min`;
    if (rem && metersLeft !== undefined) rem.textContent = metersLeft === "—" ? "Distance Remaining: —" : `Distance Remaining: ${Math.round(metersLeft)} m`;
  });
}

function updateNavInfoFromRoute(route) {
  if (!route || !route.ok) {
    updateDirectionUI("PATH_BLOCKED", "Route Unavailable", route?.error || "No safe route", "—", "—");
    return;
  }
  const first = route.steps && route.steps[0];
  if (!first) {
    updateDirectionUI("DESTINATION_REACHED", "Destination Reached", "At target", 0, 0);
    return;
  }
  const m = Math.max(1, Math.round(first.meters));
  if (route.has_stairs && first.stairs) {
    updateDirectionUI("STAIRS_AHEAD", "Stairs Ahead", `Use caution · ${m} m`, route.meters, route.eta_min);
  } else if (!first.then || first.then === "straight") {
    updateDirectionUI("GO_STRAIGHT", "Go Straight", `for ${m} m`, route.meters, route.eta_min);
  } else if (first.then === "left" || first.then === "slight_left") {
    updateDirectionUI("TURN_LEFT", "Turn Left", `in ${m} m`, route.meters, route.eta_min);
  } else {
    updateDirectionUI("TURN_RIGHT", "Turn Right", `in ${m} m`, route.meters, route.eta_min);
  }
}

async function setDestination(key, quiet = false) {
  if (!DESTINATIONS[key]) return;
  currentDestination = key;
  if ($("destinationSelect")) $("destinationSelect").value = key;
  if ($("destinationSelectMap")) $("destinationSelectMap").value = key;

  stopWalkPreview();
  walkSegIdx = 0;
  walkSegT = 0;
  if (walkCompleted) {
    walkCompleted = false;
    setUserAvatar(START_POS[0], START_POS[1], 0);
    if ($("walkProgressText")) $("walkProgressText").textContent = "At Start";
  }

  try {
    const res = await fetch(`/api/navigation/route?floor=${encodeURIComponent(currentFloor)}&destination=${encodeURIComponent(key)}&start_x=${userPos[0]}&start_y=${userPos[1]}`);
    const data = await safeJson(res);
    if (!res.ok || !data.ok) {
      activeRoute = null;
      renderMapRoutes(null);
      updateNavInfoFromRoute(data);
      setMapStatus(data.error || "No route found");
      if (!quiet) notify(data.error || "No safe route found.");
      return;
    }
    activeRoute = data;
    renderMapRoutes(data);
    renderObstacles(data.obstacles || []);
    updateNavInfoFromRoute(data);
    setMapStatus(`A* route calculated to ${data.destination_name} (${data.meters} m)`);
    if (!quiet) notify(`A* route calculated: ${data.destination_name}`);
  } catch (err) {
    if (!quiet) notify("Error computing A* route: " + err.message);
  }
}

on("destinationSelect", "change", e => setDestination(e.target.value));
on("destinationSelectMap", "change", e => setDestination(e.target.value));

qsa("#roomClickTargets [data-destination]").forEach(el => {
  el.addEventListener("click", () => {
    if (obstaclePlaceMode) return;
    setDestination(el.dataset.destination);
  });
});

/* ══════════════════════════════════════════════════════════════════════
   5. MAP PANNING, ZOOMING & DYNAMIC OBSTACLE PLACEMENT
   ══════════════════════════════════════════════════════════════════════ */
let zoom = 1;
let panX = 0;
let panY = 0;
let isPanning = false;
let panStartX = 0;
let panStartY = 0;
let obstaclePlaceMode = false;

function applyMapTransform() {
  const svg = $("floorMap");
  if (!svg) return;
  svg.style.transform = `translate(${panX}px, ${panY}px) scale(${zoom})`;
}

on("zoomIn", "click", () => { zoom = Math.min(2.2, +(zoom + 0.15).toFixed(2)); applyMapTransform(); });
on("zoomOut", "click", () => { zoom = Math.max(0.8, +(zoom - 0.15).toFixed(2)); applyMapTransform(); });
on("resetMapViewBtn", "click", () => { zoom = 1; panX = 0; panY = 0; applyMapTransform(); });

on("toggleObstacleMode", "click", () => {
  obstaclePlaceMode = !obstaclePlaceMode;
  const btn = $("toggleObstacleMode");
  const stage = $("mapStage");
  if (btn) btn.classList.toggle("active", obstaclePlaceMode);
  if (stage) stage.classList.toggle("is-obstacle-mode", obstaclePlaceMode);
  notify(obstaclePlaceMode ? "Click anywhere on the map to place a dynamic obstacle." : "Obstacle placement mode off.");
});

on("clearObstaclesBtn", "click", async () => {
  try {
    const res = await fetch("/api/obstacles/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "clear" }),
    });
    const data = await res.json();
    renderObstacles([]);
    if (data.navigation && data.navigation.route) {
      activeRoute = data.navigation.route;
      renderMapRoutes(activeRoute, null, null);
      updateNavInfoFromRoute(activeRoute);
    } else {
      fetch("/api/floors").then(r => r.json()).then(d => {
  if (d && d.ok && d.floors) FLOORS_META = d.floors;
}).catch(() => {});

setDestination(currentDestination, true);
    }
    notify("Temporary obstacles cleared.");
  } catch (err) {
    notify("Failed to clear obstacles.");
  }
});

(function initMapInteractions() {
  const stage = $("mapStage");
  const svg = $("floorMap");
  if (!stage || !svg) return;

  stage.addEventListener("pointerdown", e => {
    if (e.target.closest(".map-zoom") || e.target.closest(".map-legend")) return;
    if (obstaclePlaceMode) {
      const pt = svg.createSVGPoint();
      pt.x = e.clientX;
      pt.y = e.clientY;
      const svgPt = pt.matrixTransform(svg.getScreenCTM().inverse());
      placeObstacleAt(svgPt.x, svgPt.y);
      return;
    }
    isPanning = true;
    panStartX = e.clientX - panX;
    panStartY = e.clientY - panY;
    stage.classList.add("is-panning");
  });

  window.addEventListener("pointermove", e => {
    if (!isPanning) return;
    panX = e.clientX - panStartX;
    panY = e.clientY - panStartY;
    applyMapTransform();
  });

  window.addEventListener("pointerup", () => {
    if (!isPanning) return;
    isPanning = false;
    stage.classList.remove("is-panning");
  });
})();

async function placeObstacleAt(x, y) {
  try {
    const res = await fetch("/api/obstacles/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ x, y, radius_px: 20, ttl_s: 30, source: "map" }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Obstacle failed");

    renderObstacles(data.obstacles || []);
    if (data.reroute) {
      if (data.reroute.ok) {
        activeRoute = data.reroute.route;
        walkSegIdx = 0;
        walkSegT = 0;
        walkCompleted = false;
        renderMapRoutes(activeRoute, data.navigation.blocked_route, data.navigation.alternative_route);
        updateNavInfoFromRoute(activeRoute);
        setMapStatus("Dynamic Rerouting · Alternative A* path active");
        if (settings.obstacleAlert) notify("Obstacle on route! Dynamic A* reroute calculated.");
      } else {
        stopWalkPreview();
        renderMapRoutes(null, data.navigation.blocked_route, null);
        updateDirectionUI("PATH_BLOCKED", "Path Blocked — Stop", "No safe alternative route", "—", "—");
        setMapStatus("EMERGENCY STOP · No safe path available");
        if (settings.obstacleAlert) notify("🛑 Path completely blocked! Emergency stop.");
      }
    } else {
      notify("Obstacle placed on map.");
    }
  } catch (err) {
    notify("Error placing obstacle: " + err.message);
  }
}

/* ══════════════════════════════════════════════════════════════════════
   6. ANIMATED HUMAN USER POSITION & NAVIGATION SIMULATION / PREVIEW
   ══════════════════════════════════════════════════════════════════════ */
let walkRaf = null;
let walkRunning = false;
let walkCompleted = false;
let walkSegIdx = 0;
let walkSegT = 0;
let walkStartTime = null;

function setUserAvatar(x, y, headingDeg) {
  userPos = [x, y];
  if (headingDeg !== null && headingDeg !== undefined) userHeading = headingDeg;
  const grp = $("userAvatarGroup");
  const hdg = $("userAvatarHeading");
  if (grp) grp.setAttribute("transform", `translate(${x.toFixed(1)} ${y.toFixed(1)})`);
  if (hdg && headingDeg !== null && headingDeg !== undefined) {
    hdg.setAttribute("transform", `rotate(${headingDeg.toFixed(1)})`);
  }
}

function stopWalkPreview() {
  walkRunning = false;
  if (walkRaf) cancelAnimationFrame(walkRaf);
  walkRaf = null;
  const grp = $("userAvatarGroup");
  if (grp) grp.classList.remove("user-walking");
  if ($("simulateWalkBtn")) $("simulateWalkBtn").textContent = "▶ Simulate Walk";
}

function resetWalkPosition() {
  stopWalkPreview();
  walkSegIdx = 0;
  walkSegT = 0;
  walkCompleted = false;
  setUserAvatar(START_POS[0], START_POS[1], 0);
  if ($("walkProgressText")) $("walkProgressText").textContent = "At Start";
  fetch("/api/floors").then(r => r.json()).then(d => {
  if (d && d.ok && d.floors) FLOORS_META = d.floors;
}).catch(() => {});

setDestination(currentDestination, true);
}

on("resetWalkBtn", "click", resetWalkPosition);

on("simulateWalkBtn", "click", () => {
  if (walkRunning) {
    stopWalkPreview();
    return;
  }
  if (!activeRoute || !activeRoute.points || activeRoute.points.length < 2) {
    notify("Select a valid destination first.");
    return;
  }
  if (walkCompleted || walkSegIdx >= activeRoute.points.length - 1) {
    walkSegIdx = 0;
    walkSegT = 0;
    walkCompleted = false;
    walkStartTime = Date.now();
    const startPt = activeRoute.points[0];
    setUserAvatar(startPt[0], startPt[1], 0);
  }
  walkRunning = true;
  walkStartTime = walkStartTime || Date.now();
  const grp = $("userAvatarGroup");
  if (grp) grp.classList.add("user-walking");
  if ($("simulateWalkBtn")) $("simulateWalkBtn").textContent = "⏸ Pause Preview";
  if ($("trackingModeBadge")) $("trackingModeBadge").textContent = "Route Preview (Simulated)";

  let lastTs = performance.now();
  const speedPxPerSec = 58; // smooth preview speed

  function step(now) {
    if (!walkRunning) return;
    const dt = Math.min(0.1, (now - lastTs) / 1000);
    lastTs = now;

    const pts = activeRoute.points;
    if (walkSegIdx >= pts.length - 1) {
      // Destination Reached!
      stopWalkPreview();
      walkCompleted = true;
      const endPt = pts[pts.length - 1];
      setUserAvatar(endPt[0], endPt[1], userHeading);
      updateDirectionUI("DESTINATION_REACHED", "Destination Reached", activeRoute.destination_name, 0, 0);
      if ($("walkProgressText")) $("walkProgressText").textContent = "Arrived!";
      setMapStatus(`Destination Reached: ${activeRoute.destination_name}`);
      highlightHapticCue("ARRIVED");
      notify(`✓ Destination Reached: ${activeRoute.destination_name}`);
      saveCompletedTrip("Completed");
      return;
    }

    const p1 = pts[walkSegIdx];
    const p2 = pts[walkSegIdx + 1];
    const segLen = Math.hypot(p2[0] - p1[0], p2[1] - p1[1]) || 1;
    walkSegT += (speedPxPerSec * dt) / segLen;

    while (walkSegT >= 1 && walkSegIdx < pts.length - 1) {
      walkSegT -= 1;
      walkSegIdx++;
    }

    if (walkSegIdx >= pts.length - 1) {
      walkRaf = requestAnimationFrame(step);
      return;
    }

    const a = pts[walkSegIdx];
    const b = pts[walkSegIdx + 1];
    const cx = a[0] + (b[0] - a[0]) * walkSegT;
    const cy = a[1] + (b[1] - a[1]) * walkSegT;
    const hdg = (Math.atan2(b[0] - a[0], -(b[1] - a[1])) * 180 / Math.PI + 360) % 360;
    setUserAvatar(cx, cy, hdg);

    // Remaining distance & live turn instruction
    let remPx = Math.hypot(b[0] - cx, b[1] - cy);
    for (let i = walkSegIdx + 1; i < pts.length - 1; i++) {
      remPx += Math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]);
    }
    const remM = remPx / 36;
    const etaM = Math.max(1, Math.ceil(remM / 0.8 / 60));
    const curStep = activeRoute.steps && activeRoute.steps[walkSegIdx];
    const segRemM = Math.max(1, Math.round(Math.hypot(b[0] - cx, b[1] - cy) / 36));

    if (curStep && curStep.stairs) {
      updateDirectionUI("STAIRS_AHEAD", "Stairs Ahead", `Caution · ${segRemM} m`, remM, etaM);
      highlightHapticCue("STAIRS");
    } else if (curStep && curStep.then && segRemM <= settings.turnPreviewDist) {
      if (curStep.then === "left" || curStep.then === "slight_left") {
        updateDirectionUI("TURN_LEFT", curStep.then === "slight_left" ? "Slight Left" : "Turn Left", `in ${segRemM} m`, remM, etaM);
        highlightHapticCue("LEFT");
      } else if (curStep.then === "right" || curStep.then === "slight_right") {
        updateDirectionUI("TURN_RIGHT", curStep.then === "slight_right" ? "Slight Right" : "Turn Right", `in ${segRemM} m`, remM, etaM);
        highlightHapticCue("RIGHT");
      } else {
        updateDirectionUI("GO_STRAIGHT", "Go Straight", `for ${segRemM} m`, remM, etaM);
        highlightHapticCue("STRAIGHT");
      }
    } else {
      updateDirectionUI("GO_STRAIGHT", "Go Straight", `for ${segRemM} m`, remM, etaM);
      highlightHapticCue("STRAIGHT");
    }

    const pct = Math.min(100, Math.round(((walkSegIdx + walkSegT) / (pts.length - 1)) * 100));
    if ($("walkProgressText")) $("walkProgressText").textContent = `${pct}% · ${Math.round(remM)} m left`;

    walkRaf = requestAnimationFrame(step);
  }

  walkRaf = requestAnimationFrame(step);
});

/* ── Start / Stop Navigation (Backend integrated) ─────────────────────── */
async function startNav() {
  try {
    const res = await fetch("/api/navigation/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ floor: currentFloor, destination: currentDestination, start: userPos }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      notify(data.error || "Cannot start navigation.");
      return;
    }
    navigating = true;
    walkStartTime = Date.now();
    activeRoute = data.navigation.route;
    renderMapRoutes(activeRoute);
    updateNavInfoFromRoute(activeRoute);
    if ($("startNav")) $("startNav").classList.add("is-running");
    if ($("startNavMap")) $("startNavMap").classList.add("is-running");
    setMapStatus(`Navigation active · ${activeRoute.destination_name}`);
    notify(connected
      ? `Navigation started to ${activeRoute.destination_name}.`
      : `Route active to ${activeRoute.destination_name} (ESP32 offline — use Simulate Walk to preview).`);
  } catch (err) {
    notify("Failed to start navigation: " + err.message);
  }
}

async function stopNav() {
  stopWalkPreview();
  navigating = false;
  if ($("startNav")) $("startNav").classList.remove("is-running");
  if ($("startNavMap")) $("startNavMap").classList.remove("is-running");
  try {
    await fetch("/api/navigation/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: "stopped" }),
    });
  } catch { /* ignore */ }
  setMapStatus("Navigation stopped · route retained");
  highlightHapticCue("STOP");
  notify("Navigation stopped.");
}

on("startNav", "click", startNav);
on("stopNav", "click", stopNav);
on("startNavMap", "click", startNav);
on("stopNavMap", "click", stopNav);

/* ══════════════════════════════════════════════════════════════════════
   7. 8-CUE ANIMATED HAPTIC FEEDBACK GUIDE
   ══════════════════════════════════════════════════════════════════════ */
const HAPTIC_CUES = [
  { key: "LEFT",     title: "Left Turn",           arrow: "↰", motors: ["M1"],                pattern: "Single pulse · M1 (Left Shoulder)",       diagClass: "" },
  { key: "RIGHT",    title: "Right Turn",          arrow: "↱", motors: ["M3"],                pattern: "Single pulse · M3 (Right Shoulder)",      diagClass: "right" },
  { key: "STRAIGHT", title: "Go Straight",         arrow: "↑", motors: ["M2"],                pattern: "Periodic pulse · M2 (Upper Back)",        diagClass: "forward" },
  { key: "STOP",     title: "Stop",                arrow: "■", motors: ["M4"],                pattern: "Firm double pulse · M4 (Lower Back)",     diagClass: "back" },
  { key: "OBSTACLE", title: "Obstacle Warning",    arrow: "⚠", motors: ["M1", "M3"],          pattern: "3× rapid · M1 + M3 (Both Shoulders)",     diagClass: "alert-obstacle" },
  { key: "STAIRS",   title: "Stairs Warning",      arrow: "🪜", motors: ["M2", "M4"],         pattern: "2× alternating · M2 + M4 (Back)",         diagClass: "alert-stairs" },
  { key: "BLOCKED",  title: "Path Blocked",        arrow: "🛑", motors: ["M1","M2","M3","M4"], pattern: "Continuous rapid · All 4 Motors",         diagClass: "alert-blocked" },
  { key: "ARRIVED",  title: "Destination Reached", arrow: "✓", motors: ["M1","M2","M3","M4"], pattern: "Rolling wave · M1 → M2 → M3 → M4",        diagClass: "alert-blocked" },
];

function renderHapticGuide() {
  const grid = $("hapticGuideGrid");
  if (!grid) return;
  grid.innerHTML = "";
  HAPTIC_CUES.forEach(cue => {
    const card = document.createElement("div");
    card.className = "haptic-cue-card";
    card.dataset.cue = cue.key;
    card.innerHTML = `
      <div class="haptic-cue-arrow">${cue.arrow}</div>
      <h4 style="font-size:13px;font-weight:800;margin:2px 0">${cue.title}</h4>
      <div class="person-diagram ${cue.diagClass}" style="transform:scale(0.68);margin:-14px auto -18px">
        <i class="glow"></i><i class="glow second"></i><i class="glow third"></i><i class="glow fourth"></i>
      </div>
      <div class="haptic-cue-meta">${cue.pattern}</div>
      <button type="button" class="haptic-cue-btn">Send to ESP32</button>
    `;
    card.querySelector(".haptic-cue-btn").addEventListener("click", () => sendHapticCue(cue));
    grid.appendChild(card);
  });
}

function highlightHapticCue(cueKey) {
  qsa(".haptic-cue-card").forEach(c => c.classList.toggle("is-active", c.dataset.cue === cueKey));
}

async function sendHapticCue(cue) {
  highlightHapticCue(cue.key);
  try {
    const res = await fetch("/api/haptic/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instruction: cue.key, motors: cue.motors }),
    });
    const data = await res.json();
    updateHapticAckUI(data.ack_status, data.esp32_online);
    if (!data.esp32_online) {
      notify(`ESP32 offline — "${cue.title}" motor command was NOT executed.`);
    } else {
      notify(`Sent "${cue.title}" (${cue.motors.join("+")}) to ESP32 — awaiting acknowledgment.`);
    }
  } catch (err) {
    notify("Failed to send haptic command.");
  }
}

/* ══════════════════════════════════════════════════════════════════════
   8. TRIP HISTORY (SQLite Backend + UI)
   ══════════════════════════════════════════════════════════════════════ */
async function saveCompletedTrip(status = "Completed") {
  if (!activeRoute) return;
  const durationS = walkStartTime ? Math.max(1, Math.round((Date.now() - walkStartTime) / 1000)) : Math.round((activeRoute.meters || 10) / 0.8);
  walkStartTime = null;
  try {
    await fetch("/api/trips", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        start_location: "Classroom (E206) Corridor",
        destination: activeRoute.destination_name,
        destination_key: activeRoute.destination_key,
        distance_m: activeRoute.meters || 0,
        duration_s: durationS,
        obstacle_count: 0,
        reroute_count: 0,
        status,
      }),
    });
    fetchAndRenderTrips();
  } catch { /* ignore */ }
}

function formatTripDate(iso) {
  const dt = new Date(iso);
  return dt.toLocaleDateString("en-US", { day: "2-digit", month: "short" }) + " · " +
         dt.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" });
}

async function fetchAndRenderTrips() {
  let trips = [];
  try {
    const res = await fetch("/api/trips");
    const data = await res.json();
    if (data.ok) trips = data.trips || [];
  } catch { /* ignore */ }

  ["tripHistoryList", "tripHistoryListPage"].forEach(listId => {
    const list = $(listId);
    if (!list) return;
    if (!trips.length) {
      list.replaceChildren(Object.assign(document.createElement("div"), {
        className: "trip-empty",
        textContent: "No completed trips yet. Start navigation or run Simulate Walk to record one.",
      }));
      return;
    }
    list.replaceChildren(...trips.map(t => {
      const row = document.createElement("div");
      row.className = "trip-row";
      row.innerHTML = `
        <div class="trip-main">
          <b>${t.destination} <span style="font-size:10px;padding:2px 6px;border-radius:999px;background:rgba(22,163,74,.14);color:#16a34a;margin-left:6px">${t.status}</span></b>
          <small>${formatTripDate(t.created_at)} &middot; From: ${t.start_location} &middot; ${Math.round(t.distance_m)} m &middot; ${t.duration_s}s &middot; Obstacles: ${t.obstacle_count} &middot; Reroutes: ${t.reroute_count}</small>
        </div>
        <button class="trip-repeat" type="button">Repeat</button>`;
      row.querySelector(".trip-repeat").addEventListener("click", () => {
        setDestination(t.destination_key);
        navigateTo("map");
      });
      return row;
    }));
  });
}

async function clearAllTrips() {
  await fetch("/api/trips", { method: "DELETE" });
  fetchAndRenderTrips();
  notify("Trip history cleared.");
}
on("clearTripHistory", "click", clearAllTrips);
on("clearTripHistoryPage", "click", clearAllTrips);

/* ══════════════════════════════════════════════════════════════════════
   9. USER MANUAL — ACCORDION & SEARCH
   ══════════════════════════════════════════════════════════════════════ */
const accordionItems = qsa(".accordion-item");
const MANUAL_TOPICS = accordionItems.length;
let openTopicIndex = -1;
const visitedTopics = new Set();

function updateManualProgress() {
  const pct = MANUAL_TOPICS > 0 ? Math.round((visitedTopics.size / MANUAL_TOPICS) * 100) : 0;
  if ($("manualProgressFill")) $("manualProgressFill").style.width = pct + "%";
  if ($("manualCounter")) {
    $("manualCounter").textContent = openTopicIndex >= 0
      ? `Topic ${openTopicIndex + 1} of ${MANUAL_TOPICS}`
      : `${visitedTopics.size} of ${MANUAL_TOPICS} topics read`;
  }
  if ($("manualPrev")) $("manualPrev").disabled = openTopicIndex <= 0;
  if ($("manualNext")) $("manualNext").disabled = openTopicIndex >= MANUAL_TOPICS - 1 && openTopicIndex !== -1;
}

function openAccordion(index) {
  if (index < 0 || index >= MANUAL_TOPICS) return;
  if (openTopicIndex >= 0 && openTopicIndex !== index) {
    accordionItems[openTopicIndex].classList.remove("open");
    accordionItems[openTopicIndex].querySelector(".accordion-trigger").setAttribute("aria-expanded", "false");
  }
  if (openTopicIndex === index) {
    accordionItems[index].classList.remove("open");
    accordionItems[index].querySelector(".accordion-trigger").setAttribute("aria-expanded", "false");
    openTopicIndex = -1;
    updateManualProgress();
    return;
  }
  accordionItems[index].classList.add("open");
  accordionItems[index].querySelector(".accordion-trigger").setAttribute("aria-expanded", "true");
  openTopicIndex = index;
  visitedTopics.add(index);
  updateManualProgress();
}

accordionItems.forEach((item, i) => {
  item.querySelector(".accordion-trigger").addEventListener("click", () => openAccordion(i));
});
on("manualPrev", "click", () => { if (openTopicIndex > 0) openAccordion(openTopicIndex - 1); });
on("manualNext", "click", () => { if (openTopicIndex < MANUAL_TOPICS - 1) openAccordion(openTopicIndex + 1); else if (openTopicIndex === -1) openAccordion(0); });
on("manualSearch", "input", e => {
  const q = e.target.value.toLowerCase().trim();
  accordionItems.forEach(item => {
    const txt = item.textContent.toLowerCase();
    item.style.display = !q || txt.includes(q) ? "" : "none";
  });
});
updateManualProgress();

const manualContent = {
  "How to Wear HaptiGuide": "Wear the device securely with M1 on the left shoulder, M2 below the neck, M3 on the right shoulder, and M4 on the lower back.",
  "Understanding Vibrations": "M1 = left turn, M2 = forward, M3 = right turn, M4 = rear alert. M1+M3 = obstacle; M2+M4 = stairs; all four = path blocked.",
  "How to Select Destination": "Choose a destination from the dropdown or click any room on the floor plan, then press Start Navigation.",
  "Safety Guidelines": "Always use a white cane, companion support, and familiar routes while testing.",
  "FAQ": "Battery, obstacle, LED, and ESP32 connection status reflect live hardware telemetry when connected.",
};
qsa("[data-manual]").forEach(button => button.addEventListener("click", () => {
  $("modalTitle").textContent = button.dataset.manual;
  $("modalBody").textContent = manualContent[button.dataset.manual] || "See the User Manual page for details.";
  $("manualModal").hidden = false;
}));
on("closeModal", "click", () => { $("manualModal").hidden = true; });
on("manualModal", "click", e => { if (e.target.id === "manualModal") e.currentTarget.hidden = true; });

/* ══════════════════════════════════════════════════════════════════════
   10. ESP32 TELEMETRY POLLING & REAL-TIME SSE
   ══════════════════════════════════════════════════════════════════════ */
function batteryConditionText(pct) {
  if (pct >= 80) return "Good";
  if (pct >= 50) return "Fair";
  if (pct >= 20) return "Low";
  return "Critical — charge now";
}

function applyConnectionUI(isConnected) {
  const wasConnected = connected;
  connected = isConnected;

  if ($("headerConnection")) $("headerConnection").textContent = isConnected ? "Device Connected" : "Device Disconnected";
  if ($("headerDevice")) $("headerDevice").textContent = isConnected ? "ESP32 Online" : "ESP32 Offline";

  const dot = $("statusDot");
  if (dot) { dot.classList.toggle("online", isConnected); dot.classList.toggle("offline", !isConnected); }

  ["deviceToggle", "deviceToggleDevice"].forEach(id => {
    const btn = $(id);
    if (!btn) return;
    btn.textContent = isConnected ? "Connected" : "Disconnected";
    btn.classList.toggle("disconnected", !isConnected);
  });

  ["ledDot", "ledDotDevice"].forEach(id => {
    const el = $(id);
    if (el) {
      el.style.background = isConnected ? "#16a34a" : "#e23b4b";
      el.style.boxShadow = isConnected ? "0 0 6px 3px rgba(22,163,74,0.4)" : "0 0 6px 3px rgba(226,59,75,0.3)";
    }
  });
  ["ledText", "ledTextDevice"].forEach(id => {
    const el = $(id);
    if (el) el.textContent = isConnected ? "Green (Connected)" : "Red (Disconnected)";
  });

  if (wasConnected && !isConnected && navigating) {
    navigating = false;
    if ($("startNav")) $("startNav").classList.remove("is-running");
    if ($("startNavMap")) $("startNavMap").classList.remove("is-running");
    if (settings.disconnectAlert) notify("ESP32 disconnected. Navigation stopped.");
  }
}

let pollInFlight = false;
let lastBatteryAlertAt = 0;

async function pollEsp32Telemetry() {
  if (pollInFlight) return;
  pollInFlight = true;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 3000);
  try {
    const response = await fetch("/api/telemetry", { cache: "no-store", signal: ctrl.signal });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const data = await response.json();
    applyConnectionUI(Boolean(data.connected));

    if (data.wifi_ip) {
      ["wifiIp", "wifiIpDevice", "settingIpDisplay"].forEach(id => { if ($(id)) $(id).textContent = data.wifi_ip; });
    }

    if (data.battery !== null && data.battery !== undefined && !Number.isNaN(Number(data.battery))) {
      const pct = Math.max(0, Math.min(100, Number(data.battery)));
      const cond = batteryConditionText(pct);
      ["batteryText", "batteryTextDevice"].forEach(id => { if ($(id)) $(id).textContent = pct + "%"; });
      ["batteryFill", "batteryFillDevice"].forEach(id => { if ($(id)) $(id).style.width = pct + "%"; });
      ["batteryCondition", "batteryConditionDevice"].forEach(id => { if ($(id)) $(id).textContent = cond; });

      if (settings.batteryAlert && pct <= settings.batteryThreshold && connected && Date.now() - lastBatteryAlertAt > 30000) {
        lastBatteryAlertAt = Date.now();
        notify(`⚠ Battery low: ${pct}%. Please charge the device.`);
      }
    }

    if (data.haptic_state) {
      updateHapticAckUI(data.haptic_state.ack_status, Boolean(data.connected));
    }

    if (data.obstacles) renderObstacles(data.obstacles);

    // Real indoor localization if ESP32 supplies coordinates
    if (data.connected && data.pos_x != null && data.pos_y != null) {
      if ($("trackingModeBadge")) $("trackingModeBadge").textContent = "Live Localization";
      setUserAvatar(data.pos_x, data.pos_y, data.heading_deg);
    }

    const obstText = !connected ? "Not Detected"
      : data.obstacle ? (data.distance_cm != null ? `Detected (${Number(data.distance_cm).toFixed(0)} cm)` : "Detected")
      : "Not Detected";
    if ($("obstacleStatus")) $("obstacleStatus").textContent = obstText;
    if ($("obstacleMark")) $("obstacleMark").style.display = connected && data.obstacle ? "" : "none";
    if (connected && $("lastSeenDevice")) $("lastSeenDevice").textContent = "Just now";

    // Sensor fusion panel on Live View
    if ($("fusionFrontDist")) $("fusionFrontDist").textContent = connected && data.distance_cm != null ? `${Number(data.distance_cm).toFixed(0)} cm` : "—";
    if ($("fusionLeftDist"))  $("fusionLeftDist").textContent  = connected && data.left_cm != null ? `${Number(data.left_cm).toFixed(0)} cm` : "—";
    if ($("fusionRightDist")) $("fusionRightDist").textContent = connected && data.right_cm != null ? `${Number(data.right_cm).toFixed(0)} cm` : "—";
    if ($("fusionSensorStatus")) $("fusionSensorStatus").textContent = connected ? "ESP32 Online" : "Offline";
  } catch {
    applyConnectionUI(false);
  } finally {
    clearTimeout(timer);
    pollInFlight = false;
  }
}

let pollHandle = null;
function updatePollInterval() {
  if (pollHandle) clearInterval(pollHandle);
  pollHandle = setInterval(pollEsp32Telemetry, Math.max(500, settings.pollInterval || 1500));
}

function initSSE() {
  if (!window.EventSource) return;
  let es = null;
  let retryMs = 2000;

  function connect() {
    const url = window.HaptiAPI ? window.HaptiAPI.buildUrl("/api/events") : "/api/events";
    es = new EventSource(url);
    es.addEventListener("open", () => { retryMs = 2000; });
    es.addEventListener("navigation_rerouted", e => {
      const data = JSON.parse(e.data);
      if (data.route) {
        activeRoute = data.route;
        renderMapRoutes(activeRoute, data.navigation?.blocked_route, data.navigation?.alternative_route);
        updateNavInfoFromRoute(activeRoute);
        if (settings.obstacleAlert) notify("Dynamic Reroute: Updated A* path active.");
      }
    });
    es.addEventListener("haptic_command_acknowledged", () => {
      updateHapticAckUI("acknowledged", true);
      notify("✓ ESP32 acknowledged haptic motor command.");
    });
    es.addEventListener("device_disconnected", () => {
      applyConnectionUI(false);
      if (settings.disconnectAlert) notify("ESP32 device disconnected.");
    });
    es.addEventListener("device_connected", () => {
      applyConnectionUI(true);
    });
    es.addEventListener("error", () => {
      try { es.close(); } catch { /* ignore */ }
      setTimeout(connect, retryMs);
      retryMs = Math.min(20000, Math.round(retryMs * 1.5));
    });
  }
  connect();
}

if (window.HaptiAPI && window.HaptiAPI.startHealthMonitor) {
  window.HaptiAPI.startHealthMonitor(netInfo => {
    if (netInfo.mobile_urls && netInfo.mobile_urls.length) {
      if ($("mobileLanUrl")) $("mobileLanUrl").textContent = netInfo.mobile_urls.join(" | ");
      notify(`LAN IP changed — Mobile URL: ${netInfo.mobile_urls[0]}`);
    }
  });
}

/* ── Sync Haptic ON/OFF toggle ────────────────────────────────────────── */
["hapticToggle", "hapticToggleDevice"].forEach(id => {
  on(id, "change", e => {
    hapticsOn = e.target.checked;
    const other = $(id === "hapticToggle" ? "hapticToggleDevice" : "hapticToggle");
    if (other) other.checked = hapticsOn;
    ["haptiguideText", "haptiguideTextDevice"].forEach(tid => {
      const t = $(tid);
      if (t && t.childNodes[0]) t.childNodes[0].textContent = hapticsOn ? "ON\u00a0" : "OFF\u00a0";
    });
    notify(hapticsOn ? "Haptic guidance enabled." : "Haptic guidance disabled.");
  });
});

on("floorSelect", "change", e => {
  applyFloor(e.target.value);
});

/* ══════════════════════════════════════════════════════════════════════
   BOOT
   ══════════════════════════════════════════════════════════════════════ */
loadLocalSettings();
initSettingsBindings();
populateSettingsControls();
renderHapticGuide();
updateClock();

// Load authoritative server settings on startup
fetch("/api/settings").then(r => r.json()).then(d => {
  if (d && d.ok && d.settings) {
    settings = { ...settings, ...d.settings };
    saveLocalSettings();
    populateSettingsControls();
    updatePollInterval();
  }
}).catch(() => {});

fetch("/api/floors").then(r => r.json()).then(d => {
  if (d && d.ok && d.floors) FLOORS_META = d.floors;
}).catch(() => {});

setDestination(currentDestination, true);
fetchAndRenderTrips();
pollEsp32Telemetry();
updatePollInterval();
initSSE();

window.addEventListener("DOMContentLoaded", () => {
  const activeBtn = qs(".nav-item.active");
  if (activeBtn) positionIndicator(activeBtn);
});

/* ══════════════════════════════════════════════════════════════════════
   11. LIVE VIEW — ESP32-CAM STREAM & LOCAL YOLO VISION INTEGRATION
   ══════════════════════════════════════════════════════════════════════ */
let _streamAttached = false;
let _visionPollHandle = null;

function setStreamImgActive(shouldShow) {
  const img = $("liveStreamImg");
  const overlay = $("lvOfflineOverlay");
  if (!img || !overlay) return;
  if (shouldShow) {
    if (!_streamAttached) {
      img.src = "/api/camera/stream?t=" + Date.now();
      _streamAttached = true;
    }
    img.style.display = "block";
    overlay.style.display = "none";
  } else {
    if (_streamAttached) {
      img.removeAttribute("src");
      _streamAttached = false;
    }
    img.style.display = "none";
    overlay.style.display = "flex";
  }
}

function renderBboxes(detections = []) {
  const svg = $("visionBboxOverlay");
  if (!svg) return;
  svg.innerHTML = "";
  detections.forEach(d => {
    if (!d.bbox || d.bbox.length !== 4) return;
    const [x1, y1, x2, y2] = d.bbox.map(v => v * 100);
    const w = Math.max(1, x2 - x1);
    const h = Math.max(1, y2 - y1);
    const color = d.direction === "front" ? "#ef4444" : "#22c55e";

    const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    rect.setAttribute("x", x1.toFixed(2));
    rect.setAttribute("y", y1.toFixed(2));
    rect.setAttribute("width", w.toFixed(2));
    rect.setAttribute("height", h.toFixed(2));
    rect.setAttribute("fill", "none");
    rect.setAttribute("stroke", color);
    rect.setAttribute("stroke-width", "0.6");

    const labelBg = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    labelBg.setAttribute("x", x1.toFixed(2));
    labelBg.setAttribute("y", Math.max(0, y1 - 4.2).toFixed(2));
    labelBg.setAttribute("width", "24");
    labelBg.setAttribute("height", "4.2");
    labelBg.setAttribute("fill", color);

    const text = document.createElementNS("http://www.w3.org/2000/svg", "text");
    text.setAttribute("x", (x1 + 0.8).toFixed(2));
    text.setAttribute("y", Math.max(3, y1 - 1.1).toFixed(2));
    text.setAttribute("fill", "#ffffff");
    text.setAttribute("font-size", "2.6");
    text.setAttribute("font-weight", "bold");
    text.textContent = `${d.class} ${Math.round((d.confidence || 0) * 100)}%`;

    svg.appendChild(rect);
    svg.appendChild(labelBg);
    svg.appendChild(text);
  });
}

async function pollVisionAndCamera() {
  try {
    const [camRes, detRes] = await Promise.all([
      fetch("/api/camera/status", { cache: "no-store" }),
      fetch("/api/vision/detections", { cache: "no-store" }),
    ]);
    const cam = await camRes.json();
    const det = await detRes.json();

    // Camera connection & metrics
    const badge = $("camConnBadge");
    if (badge) {
      badge.classList.remove("pending", "acknowledged", "offline");
      if (cam.connected) {
        badge.classList.add("acknowledged");
        badge.textContent = "ESP32-CAM Connected";
      } else if (cam.status === "connecting") {
        badge.classList.add("pending");
        badge.textContent = "Connecting…";
      } else {
        badge.classList.add("offline");
        badge.textContent = "ESP32-CAM Offline";
      }
    }
    if ($("camFpsText")) $("camFpsText").textContent = (cam.fps || 0).toFixed(1);
    if ($("camResText")) $("camResText").textContent = cam.resolution || "—";
    if ($("visionBackendText")) $("visionBackendText").textContent = det.inference_backend || "—";
    if ($("visionInferencePill")) {
      $("visionInferencePill").textContent = !det.detection_enabled
        ? "Detection: OFF"
        : det.model_ready
          ? `YOLO Ready (${det.last_inference_ms} ms)`
          : `Model Unavailable (${det.inference_backend})`;
    }

    if ($("lvOfflineTitle")) {
      $("lvOfflineTitle").textContent = cam.status === "connecting" ? "Connecting to ESP32-CAM…" : "ESP32-CAM Offline";
    }
    if ($("lvOfflineSub")) {
      $("lvOfflineSub").textContent = cam.last_error
        ? `Status: ${cam.last_error}`
        : "Configure your ESP32-CAM stream URL below and click Start Stream.";
    }

    setStreamImgActive(Boolean(cam.running && cam.connected));

    // Detections overlay & list
    const list = det.detections || [];
    renderBboxes(cam.connected && det.detection_enabled ? list : []);
    if ($("visionCountBadge")) $("visionCountBadge").textContent = String(list.length);

    const detListEl = $("visionDetectionList");
    if (detListEl) {
      if (!list.length) {
        detListEl.innerHTML = `<div class="trip-empty" style="padding:14px">${
          !cam.connected ? "Camera offline." : !det.model_ready ? "YOLO model not loaded." : "No objects detected."
        }</div>`;
      } else {
        detListEl.innerHTML = list.map(d => `
          <div class="lv-det-row">
            <b>${d.class} <small style="color:var(--text-muted)">(${d.direction})</small></b>
            <span>${Math.round(d.confidence * 100)}%</span>
          </div>`).join("");
      }
    }

    // Sensor fusion object readout
    const primary = list[0];
    if ($("fusionObject")) $("fusionObject").textContent = primary ? primary.class : "—";
    if ($("fusionDirection")) $("fusionDirection").textContent = primary ? primary.direction : "—";
    if ($("fusionConfidence")) $("fusionConfidence").textContent = primary ? `${Math.round(primary.confidence * 100)}%` : "—";

    // Detection history
    const histEl = $("visionHistoryList");
    const hist = det.history || [];
    if (histEl) {
      if (!hist.length) {
        histEl.innerHTML = `<div class="trip-empty" style="padding:14px">No detections recorded yet.</div>`;
      } else {
        histEl.innerHTML = hist.slice(0, 12).map(h => `
          <div class="lv-det-row">
            <span><b>${h.class}</b> · ${h.direction}</span>
            <small style="color:var(--text-muted)">${Math.round(h.confidence * 100)}% · ${new Date(h.timestamp).toLocaleTimeString()}</small>
          </div>`).join("");
      }
    }
  } catch { /* ignore transient poll errors */ }
}

on("camStartBtn", "click", async () => {
  const url = $("camUrlInput") ? $("camUrlInput").value.trim() : "";
  const user = $("camUserInput") ? $("camUserInput").value.trim() : "";
  const password = $("camPassInput") ? $("camPassInput").value : "";
  const body = {};
  if (url) body.url = url;
  if (user) body.user = user;
  if (password) body.password = password;
  try {
    const res = await fetch("/api/camera/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await safeJson(res);
    if (!res.ok || !data.ok) { notify(data.error || "Could not start stream."); return; }
    notify("ESP32-CAM stream started.");
    pollVisionAndCamera();
  } catch (err) {
    notify("Camera start error: " + err.message);
  }
});

on("camStopBtn", "click", async () => {
  await fetch("/api/camera/stop", { method: "POST" });
  setStreamImgActive(false);
  renderBboxes([]);
  notify("Camera stream stopped.");
  pollVisionAndCamera();
});

on("camReconnectBtn", "click", async () => {
  setStreamImgActive(false);
  await fetch("/api/camera/stop", { method: "POST" });
  const res = await fetch("/api/camera/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  const data = await safeJson(res);
  notify(data.ok ? "Reconnecting to ESP32-CAM…" : (data.error || "Reconnect failed."));
  pollVisionAndCamera();
});

on("camSnapshotBtn", "click", async () => {
  try {
    const res = await fetch("/api/camera/snapshot", { method: "POST" });
    const data = await safeJson(res);
    if (!res.ok || !data.ok) { notify(data.error || "Snapshot failed."); return; }
    if ($("snapshotPreviewBox")) $("snapshotPreviewBox").style.display = "block";
    if ($("snapshotPreviewImg")) $("snapshotPreviewImg").src = data.url;
    notify(`Snapshot saved: ${data.filename}`);
  } catch (err) {
    notify("Snapshot error: " + err.message);
  }
});

on("camFullscreenBtn", "click", () => {
  const el = $("lvVideoContainer");
  if (!el) return;
  if (!document.fullscreenElement) el.requestFullscreen?.();
  else document.exitFullscreen?.();
});

on("visionConfSlider", "input", e => {
  if ($("valVisionConf")) $("valVisionConf").textContent = `${e.target.value}%`;
});

async function pushVisionConfig() {
  const payload = {
    detection_enabled: $("visionDetectToggle") ? $("visionDetectToggle").checked : true,
    confidence_threshold: $("visionConfSlider") ? Number($("visionConfSlider").value) / 100 : 0.45,
    inference_every_n: $("visionSkipSelect") ? Number($("visionSkipSelect").value) : 4,
  };
  const url = $("camUrlInput") ? $("camUrlInput").value.trim() : "";
  const user = $("camUserInput") ? $("camUserInput").value.trim() : "";
  const pass = $("camPassInput") ? $("camPassInput").value : "";
  if (url) payload.camera_url = url;
  if (user) payload.camera_user = user;
  if (pass) payload.camera_pass = pass;

  const res = await fetch("/api/vision/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await safeJson(res);
  if (!res.ok || !data.ok) notify(data.error || "Config update failed.");
  else notify("Camera & AI config updated.");
  pollVisionAndCamera();
}

on("visionDetectToggle", "change", pushVisionConfig);
on("saveCameraConfigBtn", "click", pushVisionConfig);

// Poll camera/vision status at 1s when Live View is active, or 4s otherwise
_visionPollHandle = setInterval(() => {
  if (!document.hidden && currentPage === "liveview") pollVisionAndCamera();
}, 1000);
pollVisionAndCamera();

/* ══════════════════════════════════════════════════════════════════════
   12. MOBILE TOUCH PINCH-ZOOM, OFFLINE SYNC & PWA REGISTRATION
   ══════════════════════════════════════════════════════════════════════ */
(function initMobileTouchPinchZoom() {
  const stage = $("mapStage");
  if (!stage) return;
  let pinchStartDist = 0;
  let pinchStartZoom = 1;

  stage.addEventListener("touchstart", e => {
    if (e.touches.length === 2) {
      isPanning = false;
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      pinchStartDist = Math.hypot(dx, dy) || 1;
      pinchStartZoom = zoom;
    }
  }, { passive: true });

  stage.addEventListener("touchmove", e => {
    if (e.touches.length === 2 && pinchStartDist > 0) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      const dist = Math.hypot(dx, dy);
      zoom = Math.max(0.8, Math.min(2.5, +(pinchStartZoom * (dist / pinchStartDist)).toFixed(2)));
      applyMapTransform();
    }
  }, { passive: true });

  stage.addEventListener("touchend", () => { pinchStartDist = 0; }, { passive: true });
})();

/* Backend Connectivity & Offline Mode UI */
function updateBackendIndicator(online, errMsg = null) {
  const dot = $("backendDot");
  const txt = $("backendStatusText");
  const sub = $("networkModeText");
  const dev = $("backendStatusDevice");
  if (dot) {
    dot.classList.toggle("online", online);
    dot.classList.toggle("offline", !online);
  }
  if (txt) txt.textContent = online ? "Backend Online" : "Offline Mode";
  if (sub) sub.textContent = online ? "Live Mode" : (errMsg || "Cached Maps & Settings");
  if (dev) dev.textContent = online ? "Connected" : `Offline (${errMsg || "Unreachable"})`;
}

if (window.HaptiAPI) {
  window.HaptiAPI.onStatusChange(st => updateBackendIndicator(st.online, st.error));
}

window.addEventListener("offline", () => {
  updateBackendIndicator(false, "No network connection");
  notify("Offline Mode: cached floor plans & saved trips remain available.");
});

window.addEventListener("online", async () => {
  updateBackendIndicator(true);
  notify("Network restored — syncing queued data…");
  if (window.HaptiOffline && window.HaptiAPI) {
    const synced = await window.HaptiOffline.flushSyncQueue(window.HaptiAPI.apiFetch);
    if (synced > 0) notify(`Synced ${synced} offline item(s) to server.`);
  }
  pollEsp32Telemetry();
  fetchAndRenderTrips();
});

/* Custom Backend URL for Mobile LAN / Hotspot */
if ($("settingBackendUrl") && window.HaptiAPI) {
  $("settingBackendUrl").value = window.HaptiAPI.getBaseUrl();
}
on("applyBackendUrlBtn", "click", () => {
  if (!window.HaptiAPI) return;
  const val = $("settingBackendUrl") ? $("settingBackendUrl").value : "";
  const res = window.HaptiAPI.setBaseUrl(val);
  if (!res.ok) { notify(res.error); return; }
  notify(`Backend URL set to ${res.url}`);
  pollEsp32Telemetry();
});

/* Fetch Ubuntu PC LAN URL for Mobile Connection Info */
(function loadNetworkInfo() {
  const fetchFn = window.HaptiAPI ? window.HaptiAPI.apiFetch : fetch;
  fetchFn("/api/network-info").then(r => r.json()).then(d => {
    if (d && d.ok && d.mobile_urls && d.mobile_urls.length && $("mobileLanUrl")) {
      $("mobileLanUrl").textContent = d.mobile_urls.join(" | ");
    }
  }).catch(() => {});
})();

/* Cache floor metadata & routes in IndexedDB for offline use */
(function cacheFloorsOffline() {
  if (!window.HaptiOffline) return;
  window.addEventListener("load", async () => {
    if (FLOORS_META) {
      await window.HaptiOffline.kvSet("floors_meta", FLOORS_META);
    } else {
      const cached = await window.HaptiOffline.kvGet("floors_meta");
      if (cached) FLOORS_META = cached;
    }
  });
})();

/* PWA Installation & Service Worker Registration */
let _deferredInstallPrompt = null;
const isStandalone = window.matchMedia && window.matchMedia("(display-mode: standalone)").matches;
if ($("pwaStatusText")) {
  $("pwaStatusText").textContent = isStandalone ? "Installed (Standalone App)" : "Browser Mode (Installable)";
}

window.addEventListener("beforeinstallprompt", e => {
  e.preventDefault();
  _deferredInstallPrompt = e;
  if ($("pwaInstallBtn")) $("pwaInstallBtn").hidden = false;
  if ($("settingsInstallBtn")) $("settingsInstallBtn").hidden = false;
});

async function triggerPwaInstall() {
  if (!_deferredInstallPrompt) {
    notify("Open Chrome menu (⋮) → Add to Home Screen to install.");
    return;
  }
  _deferredInstallPrompt.prompt();
  const choice = await _deferredInstallPrompt.userChoice;
  _deferredInstallPrompt = null;
  if ($("pwaInstallBtn")) $("pwaInstallBtn").hidden = true;
  if ($("settingsInstallBtn")) $("settingsInstallBtn").hidden = true;
  if (choice && choice.outcome === "accepted") {
    notify("HaptiGuide AI installed!");
    if ($("pwaStatusText")) $("pwaStatusText").textContent = "Installed (Standalone App)";
  }
}
on("pwaInstallBtn", "click", triggerPwaInstall);
on("settingsInstallBtn", "click", triggerPwaInstall);

window.addEventListener("appinstalled", () => {
  if ($("pwaInstallBtn")) $("pwaInstallBtn").hidden = true;
  if ($("settingsInstallBtn")) $("settingsInstallBtn").hidden = true;
  if ($("pwaStatusText")) $("pwaStatusText").textContent = "Installed (Standalone App)";
  notify("HaptiGuide AI installed to Home Screen.");
});

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/service-worker.js", { scope: "/" }).then(reg => {
      reg.addEventListener("updatefound", () => {
        const nw = reg.installing;
        if (!nw) return;
        nw.addEventListener("statechange", () => {
          if (nw.state === "installed" && navigator.serviceWorker.controller) {
            nw.postMessage({ type: "SKIP_WAITING" });
            notify("HaptiGuide AI updated to latest version.");
          }
        });
      });
    }).catch(() => {});
  });
}
