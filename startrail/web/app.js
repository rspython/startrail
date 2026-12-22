/**
 * StarTrail Main Client Controller.
 * Holographic Spatial Cartography + Flighty Logbook + Atlas Passport + Granular Voice Studio.
 */

import { CoPilotAudio, VOICE_PERSONAS } from "/static/audio.js";
import { StarmapCanvas, formatDistance } from "/static/starmap.js";
import { drawProfileChart, drawDeadReckonTrack } from "/static/charts.js";

const audio = new CoPilotAudio();
let starmap = null;
let appConfig = null;
let scenarios = [];
let messageCatalog = [];
let currentSystem = "stanton";
let currentChannel = "live";
let mapOverlayScope = "session"; // "session" | "all"
let logbookScope = "current"; // "current" | "historic"
let lastPlayerSystem = null;
let systemLocations = [];
let activeView = "starmap";
let selectedSessionId = null;
let passportData = null;
let passportSystem = "stanton";
let bannerTimer = null;
let lastOverlaySync = 0;
let lastOverlayVersion = -1;
let lastRecenterSeq = 0;
let loadingSystemPromise = null;
let loadingSystemName = null;
let pendingVersionPrompt = null;
let dismissedVersionKey = null;
let activeWs = null;
let wsReconnectTimer = null;

const $ = (id) => document.getElementById(id);

const GROUP_LABELS = {
  gpws_alt: "GPWS Radar Altimeter (Descending & Touchdown)",
  terrain: "Terrain & Approach Protection",
  combat: "Combat, Shields & Ship Subsystems",
  atmosphere: "Atmosphere, Suit & Pilot Vitals",
  navigation: "Quantum Travel & Jurisdiction",
};

function fmtDuration(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  return h > 0 ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m ${String(rem).padStart(2, "0")}s`;
}

function fmtClock(tsMs) {
  if (!tsMs) return "--:--";
  return new Date(tsMs).toTimeString().slice(0, 8);
}

function fmtShortDateTime(ms) {
  if (!ms) return "—";
  const d = new Date(ms);
  const now = new Date();
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  if (sameDay) {
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  return (
    d.toLocaleDateString([], { month: "short", day: "numeric" }) +
    " · " +
    d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
  );
}

function fmtRelativeAge(ms) {
  if (!ms) return "Never";
  const diffSec = Math.max(0, Math.floor((Date.now() - ms) / 1000));
  if (diffSec < 90) return "Just now";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 48) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days < 14) return `${days}d ago`;
  const weeks = Math.floor(days / 7);
  if (weeks < 9) return `${weeks}w ago`;
  const months = Math.floor(days / 30);
  if (months < 12) return `${months}mo ago`;
  const years = Math.floor(days / 365);
  return `${years}y ago`;
}

function fmtSpeed(spd) {
  const v = Number(spd || 0);
  if (v >= 1e6) return `${(v / 1e6).toFixed(0)} Mm/s`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)} km/s`;
  return `${Math.round(v)} m/s`;
}

function fmtAgl(ragl) {
  if (ragl == null) return "SPACE";
  if (ragl >= 1000) return `${(ragl / 1000).toFixed(1)}k m`;
  return `${Math.round(ragl)} m`;
}

function fmtUec(val) {
  if (val == null) return "—";
  return `${Number(val).toLocaleString()} aUEC`;
}

async function apiJson(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || res.statusText);
  }
  return res.json();
}

function notifyWsAudio(armed) {
  if (activeWs && activeWs.readyState === WebSocket.OPEN) {
    activeWs.send(JSON.stringify({ type: armed ? "claim_audio" : "release_audio" }));
  }
}

function syncAudioPill() {
  const armBtn = $("btn-audio-arm");
  const lbl = $("audio-arm-label");
  if (!armBtn || !lbl) return;
  armBtn.classList.toggle("armed", audio.armed && audio.unlocked);
  armBtn.classList.toggle("pending", audio.armed && !audio.unlocked);
  if (!audio.armed) {
    lbl.textContent = "Arm Voice";
    armBtn.title = "Voice muted — click to arm GPWS and Co-Pilot audio";
  } else if (!audio.unlocked) {
    lbl.textContent = "Click to Unlock Voice";
    armBtn.title = "Browser autoplay holds audio until your first click anywhere in this tab";
  } else {
    lbl.textContent = "Voice Armed";
    armBtn.title = "Voice armed — click to mute GPWS and Co-Pilot audio";
  }
}

function ensureAudioArmed() {
  audio.arm(true, { fromGesture: true });
  syncAudioPill();
  notifyWsAudio(true);
}

// ── VIEW NAVIGATION ────────────────────────────────────────────────────────

function switchView(viewName) {
  activeView = viewName;
  document.querySelectorAll(".nav-link").forEach((btn) => {
    const active = btn.dataset.view === viewName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  document.querySelectorAll(".view").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `view-${viewName}`);
  });

  if (starmap) starmap.setActive(viewName === "starmap");

  if (viewName === "starmap" && starmap) {
    starmap._resize();
    loadStarmap(currentSystem);
  } else if (viewName === "logbook") {
    loadSessions();
  } else if (viewName === "passport") {
    loadPassport();
  } else if (viewName === "copilot") {
    populateVoices();
  } else if (viewName === "setup") {
    loadVersionAlignment();
  }
}

// ── STARMAP ────────────────────────────────────────────────────────────────

function updateChannelBadges(channel, meta) {
  currentChannel = channel || "live";
  document.querySelectorAll("#channel-switcher .dock-btn").forEach((b) => {
    const active = b.dataset.channel === currentChannel;
    b.classList.toggle("active", active && currentChannel === "live");
    b.classList.toggle("ptu-active", active && currentChannel === "ptu");
  });
  document.querySelectorAll("#logbook-env-switcher .lf-btn").forEach((b) => {
    const active = b.dataset.lbEnv === currentChannel;
    b.classList.toggle("active", active && currentChannel === "live");
    b.classList.toggle("ptu-active", active && currentChannel === "ptu");
  });
  const verStr = meta?.game_version || currentChannel.toUpperCase();
  const majorVer = meta?.major_version || "";
  const extra = meta?.ptu_additions ? ` · +${meta.ptu_additions} PTU` : "";
  const vEl = $("hud-map-version");
  if (vEl) {
    vEl.textContent = `${currentChannel.toUpperCase()} · ${verStr}${extra}`;
    vEl.className = `dh-version-line ${currentChannel === "ptu" ? "text-gold" : ""}`;
  }
  const lbVer = $("logbook-ver-badge");
  if (lbVer && majorVer) {
    lbVer.textContent = `v${majorVer}`;
    lbVer.className = `lf-ver-badge ${currentChannel === "ptu" ? "text-gold" : "text-holo"}`;
  }
}

async function switchStarmapChannel(channel) {
  await apiJson("/api/starmap/channel", {
    method: "POST",
    body: JSON.stringify({ channel }),
  });
  await loadStarmap(currentSystem);
  if (activeView === "logbook") loadSessions();
  if (activeView === "passport") loadPassport();
}

async function loadStarmap(system) {
  if (loadingSystemName === system && loadingSystemPromise) {
    return loadingSystemPromise;
  }
  const switched = currentSystem !== system;
  currentSystem = system;
  document.querySelectorAll("#system-switcher .dock-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.system === system);
  });
  loadingSystemName = system;
  loadingSystemPromise = (async () => {
    try {
      const data = await apiJson(
        `/api/starmap?system=${encodeURIComponent(system)}&scope=${encodeURIComponent(mapOverlayScope)}`
      );
      if (currentSystem !== system) return;
      updateChannelBadges(data.channel, data.meta);
      systemLocations = data.locations || [];
      starmap.setSystemData(data.system, systemLocations, data.overlay);
      if (switched) {
        starmap.selectedUuid = null;
        $("map-inspector").classList.add("hidden");
      }
      renderArcsList(data.overlay?.arcs || [], data.overlay?.tracks || [], data.system);
    } finally {
      if (loadingSystemName === system) {
        loadingSystemName = null;
        loadingSystemPromise = null;
      }
    }
  })();
  return loadingSystemPromise;
}

function fmtType(t) {
  return (
    {
      Manmade: "Station",
      Manmade_VisibleOnInteraction: "Station",
      LandingZone: "Landing Zone",
      PointOfInterest: "POI",
      Anomaly: "Jump Point",
      Asteroid_ValidQT: "Asteroid Base",
    }[t] || t || "Object"
  );
}

function openInspector(loc, visit) {
  $("legs-sheet").classList.add("hidden");
  $("btn-legs-toggle").classList.remove("active");
  const parent = loc.parent_uuid ? starmap.byUuid.get(loc.parent_uuid) : null;
  $("dossier-type").textContent = `${(loc.system || "").toUpperCase()} · ${fmtType(loc.type).toUpperCase()}`;
  $("dossier-title").textContent = loc.name;
  const coordNote = loc.approximate ? "PTU Orbital Estimate (UEX)" : "Exact 3D DataForge";
  $("dossier-body").innerHTML = `
    <div class="kv-clean"><span>Parent Body</span><strong>${parent ? parent.name : "Primary Star"}</strong></div>
    <div class="kv-clean"><span>Exploration</span><strong class="${visit ? "text-gold" : ""}">${visit ? `Visited (${visit.visit_count}×)` : "Uncharted"}</strong></div>
    <div class="kv-clean"><span>Quantum Marker</span><strong>${loc.qt_valid ? "Valid" : "Non-QT"}</strong></div>
    <div class="kv-clean"><span>Coordinate Source</span><strong class="${loc.approximate ? "text-gold" : ""}">${coordNote}</strong></div>
    <div class="kv-clean"><span>X Coordinate</span><strong>${(loc.x / 1000).toFixed(0)} km</strong></div>
    <div class="kv-clean"><span>Y Coordinate</span><strong>${(loc.y / 1000).toFixed(0)} km</strong></div>
    <div class="kv-clean"><span>Z Coordinate</span><strong>${(loc.z / 1000).toFixed(0)} km</strong></div>
    <div style="margin-top:14px;display:flex;gap:8px;">
      <button id="btn-dossier-focus" class="accent-btn" style="flex:1">Focus Orbit</button>
    </div>
  `;
  $("btn-dossier-focus").onclick = () => starmap.focusLocation(loc.uuid);
  $("map-inspector").classList.remove("hidden");
}

function renderArcsList(arcs, tracks, system) {
  const filteredArcs = (arcs || []).filter((a) => (a.system_name || "").toLowerCase() === system);
  const filteredTracks = (tracks || []).filter((t) => (t.system_name || "").toLowerCase() === system);
  $("map-arc-count").textContent = String(filteredArcs.length + filteredTracks.length);
  const el = $("map-arcs-list");
  if (!filteredArcs.length && !filteredTracks.length) {
    const scopeHint = mapOverlayScope === "session" ? "in this session yet" : `in ${system.toUpperCase()} yet`;
    el.innerHTML = `<div class="soft-copy" style="padding:10px 4px;">No Quantum legs or planetary tracks logged ${scopeHint}.</div>`;
    return;
  }

  let html = "";
  if (filteredTracks.length) {
    html += `<div class="eyebrow" style="padding:6px 10px 4px;">PLANETARY FLIGHT TRACKS</div>`;
    html += filteredTracks
      .slice(-8)
      .reverse()
      .map(
        (tr) => `
        <div class="arc-row" data-track-anchor="${tr.anchor_uuid || ""}">
          <div class="arc-route">${tr.location_name || "Surface Flight"}</div>
          <div class="arc-meta">
            <span class="text-mint">${tr.ship_name || "Craft"} · ${tr.points?.length || 0} pts</span>
            <span>Zoom Track →</span>
          </div>
        </div>`
      )
      .join("");
  }

  if (filteredArcs.length) {
    html += `<div class="eyebrow" style="padding:10px 10px 4px;">QUANTUM JUMPS</div>`;
    html += filteredArcs
      .slice(0, 16)
      .map(
        (a) => `
        <div class="arc-row" data-dest="${a.dest_uuid || ""}">
          <div class="arc-route">${a.origin_name} → ${a.dest_name}</div>
          <div class="arc-meta">
            <span class="text-holo">${formatDistance(a.total_distance_m)}</span>
            <span>${a.count}× · ${fmtClock(a.last_jump_ms)}</span>
          </div>
        </div>`
      )
      .join("");
  }

  el.innerHTML = html;
  const revTracks = filteredTracks.slice(-8).reverse();
  el.querySelectorAll("[data-track-anchor]").forEach((row, idx) => {
    row.onclick = () => {
      const tr = revTracks[idx];
      if (tr) {
        starmap.focusTrack(tr);
        $("legs-sheet").classList.add("hidden");
        $("btn-legs-toggle").classList.remove("active");
      } else if (row.dataset.trackAnchor) {
        starmap.focusLocation(row.dataset.trackAnchor, 28);
      }
    };
  });
  el.querySelectorAll("[data-dest]").forEach((row) => {
    row.onclick = () => {
      if (row.dataset.dest) starmap.focusLocation(row.dataset.dest);
    };
  });
}

function initMapSearch() {
  const input = $("map-search-input");
  const results = $("map-search-results");
  input.addEventListener("input", () => {
    const q = input.value.trim().toLowerCase();
    if (q.length < 2) {
      results.classList.add("hidden");
      return;
    }
    const matches = systemLocations
      .filter((l) => !l.hidden && l.name.toLowerCase().includes(q))
      .slice(0, 10);
    if (!matches.length) {
      results.classList.add("hidden");
      return;
    }
    results.innerHTML = matches
      .map(
        (m) => `
        <div class="search-item" data-uuid="${m.uuid}">
          <span>${m.name}</span>
          <span class="search-item-type">${fmtType(m.type)}</span>
        </div>`
      )
      .join("");
    results.classList.remove("hidden");
    results.querySelectorAll(".search-item").forEach((item) => {
      item.onclick = () => {
        starmap.focusLocation(item.dataset.uuid);
        results.classList.add("hidden");
        input.value = "";
      };
    });
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".dock-search")) results.classList.add("hidden");
  });
}

// ── LOGBOOK ────────────────────────────────────────────────────────────────

async function loadSessions() {
  const data = await apiJson(
    `/api/sessions?limit=60&channel=${encodeURIComponent(currentChannel)}&scope=${encodeURIComponent(logbookScope)}`
  );
  const ch = (data.channel || currentChannel || "live").toLowerCase();
  const curVer = data.current_version || "";

  // Sync environment & scope pill badges
  document.querySelectorAll("#logbook-env-switcher .lf-btn").forEach((b) => {
    const active = b.dataset.lbEnv === ch;
    b.classList.toggle("active", active && ch === "live");
    b.classList.toggle("ptu-active", active && ch === "ptu");
  });
  document.querySelectorAll("#logbook-scope-switcher .lf-scope-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.scope === logbookScope);
  });
  const lbVer = $("logbook-ver-badge");
  if (lbVer) {
    lbVer.textContent = curVer ? `v${curVer}` : ch.toUpperCase();
    lbVer.className = `lf-ver-badge ${ch === "ptu" ? "text-gold" : "text-holo"}`;
  }
  const curLbl = $("lb-scope-cur-lbl");
  if (curLbl) curLbl.textContent = curVer ? `v${curVer}` : "Current";
  const curCnt = $("lb-scope-cur-cnt");
  if (curCnt) curCnt.textContent = String(data.current_count ?? 0);
  const histCnt = $("lb-scope-hist-cnt");
  if (histCnt) histCnt.textContent = String(data.historic_count ?? 0);

  const listEl = $("session-list");
  const sessions = data.sessions || [];
  if (!sessions.length) {
    const emptyMsg =
      logbookScope === "historic"
        ? `No earlier ${ch.toUpperCase()} logbooks from previous patches yet (active: v${curVer || "—"}).`
        : `No ${ch.toUpperCase()} v${curVer || "—"} sorties recorded yet.`;
    listEl.innerHTML = `<div class="quiet-empty" style="padding:32px 14px;">${emptyMsg}</div>`;
    $("session-detail").classList.add("hidden");
    $("session-detail-empty").classList.remove("hidden");
    return;
  }
  if (!selectedSessionId || !sessions.some((s) => s.id === selectedSessionId)) {
    selectedSessionId = sessions[0].id;
  }

  listEl.innerHTML = sessions
    .map((s) => {
      const uecClass = s.uec_delta > 0 ? "text-mint" : s.uec_delta < 0 ? "text-coral" : "";
      const uecStr = s.uec_delta ? `${s.uec_delta > 0 ? "+" : ""}${Number(s.uec_delta).toLocaleString()}` : "0";
      const verTag = s.game_version ? `v${s.game_version}` : "Legacy";
      const tagCls = logbookScope === "historic" ? "historic" : ch === "ptu" ? "ptu" : "";
      return `
        <div class="session-card ${s.id === selectedSessionId ? "active" : ""}" data-id="${s.id}">
          <div class="sc-top">
            <span>#${s.id} · ${fmtShortDateTime(s.started_at_ms)}</span>
            <span class="sc-ver-tag ${tagCls}">${verTag}</span>
          </div>
          <div class="sc-ship">${s.primary_ship || "On Foot"}</div>
          <div class="sc-places">${(s.places || []).join(" → ") || "Acquiring fix…"}</div>
          <div class="sc-metrics">
            <span>${fmtDuration(s.duration_s)}</span>
            <span class="text-holo">${formatDistance(s.qt_distance_m)}</span>
            <span class="${uecClass}">${uecStr} aUEC</span>
          </div>
        </div>`;
    })
    .join("");

  listEl.querySelectorAll(".session-card").forEach((card) => {
    card.onclick = () => {
      selectedSessionId = Number(card.dataset.id);
      listEl.querySelectorAll(".session-card").forEach((c) => c.classList.remove("active"));
      card.classList.add("active");
      loadSessionDetail(selectedSessionId);
    };
  });

  loadSessionDetail(selectedSessionId);
}

async function loadSessionDetail(id) {
  const d = await apiJson(`/api/sessions/${id}`);
  const s = d.session;
  $("session-detail-empty").classList.add("hidden");
  $("session-detail").classList.remove("hidden");

  const envLabel = `${(s.channel || "live").toUpperCase()}${s.game_version ? ` v${s.game_version}` : ""}`;
  $("det-meta").textContent = `${envLabel} · SORTIE #${s.id} · ${new Date(s.started_at_ms).toLocaleString()}`;
  $("det-title").textContent = s.primary_ship || "Flight Sortie";
  const places = [...new Set((d.visits || []).map((v) => v.location_name))];
  $("det-route-line").textContent = places.length ? places.join("  →  ") : "Awaiting location fixes";

  $("det-qt").textContent = formatDistance(s.qt_distance_m);
  $("det-dur").textContent = fmtDuration(s.duration_s);
  $("det-sub").textContent = formatDistance(s.sublight_distance_m);
  $("det-land").textContent = String(s.landings || 0);
  $("det-peak").textContent = `${(s.peak_g || 0).toFixed(1)}G · ${Math.round(s.max_speed || 0)} m/s`;
  $("det-shard").textContent = `${s.shard_name || "Local"} · ${(s.source || "live").toUpperCase()}`;

  const uecEl = $("det-uec");
  uecEl.textContent = `${s.uec_delta > 0 ? "+" : ""}${Number(s.uec_delta || 0).toLocaleString()}`;
  uecEl.className = `om-val ${s.uec_delta > 0 ? "text-mint" : s.uec_delta < 0 ? "text-coral" : ""}`;

  drawProfileChart($("profile-chart"), d.samples, $("chart-hover-readout"));
  drawDeadReckonTrack($("dr-track-chart"), d.samples);

  $("det-jumps-count").textContent = String((d.jumps || []).length);
  $("det-jumps-list").innerHTML = !d.jumps.length
    ? `<div class="soft-copy">No Quantum jumps recorded in this sortie.</div>`
    : d.jumps
        .map(
          (j) => `
          <div class="jump-row">
            <span>${j.origin_name} → ${j.dest_name}</span>
            <span class="jump-meta"><span class="text-holo">${formatDistance(j.distance_m)}</span> · ${j.duration_s}s</span>
          </div>`
        )
        .join("");

  $("det-events-count").textContent = String((d.events || []).length);
  $("det-events-list").innerHTML = !d.events.length
    ? `<div class="soft-copy">No timeline events yet.</div>`
    : d.events
        .map(
          (ev) => `
          <div class="tl-item sev-${ev.severity}">
            <div><strong>${ev.title}</strong>${ev.detail ? ` <span class="soft-copy">— ${ev.detail}</span>` : ""}</div>
            <span class="tl-time">${fmtClock(ev.ts_ms)}</span>
          </div>`
        )
        .join("");
}

// ── PASSPORT ATLAS ─────────────────────────────────────────────────────────

async function loadPassport() {
  passportData = await apiJson(`/api/passport?channel=${encodeURIComponent(currentChannel)}`);
  const ch = (passportData.channel || currentChannel || "live").toUpperCase();
  const ey = $("passport-env-eyebrow");
  if (ey) {
    ey.textContent = `${ch} · VERSE EXPLORATION ATLAS`;
    ey.className = `eyebrow ${ch === "PTU" ? "text-gold" : ""}`;
  }
  const pct = passportData.overall.pct;
  $("pass-pct").textContent = `${pct.toFixed(1)}%`;
  const ring = $("pass-ring");
  if (ring) ring.style.strokeDashoffset = String(314.16 * (1 - pct / 100));
  $("pass-counts").textContent = `${passportData.overall.visited} of ${passportData.overall.total} major worlds, stations, and jump points explored`;

  const c = passportData.career || {};
  $("career-qt").textContent = formatDistance(c.total_qt_m || 0);
  $("career-sub").textContent = formatDistance(c.total_sublight_m || 0);
  $("career-sessions").textContent = String(c.sessions || 0);
  $("career-landings").textContent = String(c.total_landings || 0);
  $("career-g").textContent = `${(c.record_g || 0).toFixed(1)}G`;

  const sysNames = Object.keys(passportData.systems);
  if (!sysNames.includes(passportSystem)) passportSystem = sysNames[0] || "stanton";

  const tabsEl = $("passport-sys-tabs");
  tabsEl.innerHTML = `<div class="pill-group">${sysNames
    .map((s) => {
      const info = passportData.systems[s];
      return `<button class="pill-btn ${s === passportSystem ? "active" : ""}" data-psys="${s}">${s.toUpperCase()} (${info.visited}/${info.total})</button>`;
    })
    .join("")}</div>`;
  tabsEl.querySelectorAll("[data-psys]").forEach((btn) => {
    btn.onclick = () => {
      passportSystem = btn.dataset.psys;
      tabsEl.querySelectorAll("[data-psys]").forEach((b) => b.classList.toggle("active", b === btn));
      renderPassportSystem(passportSystem);
    };
  });
  renderPassportSystem(passportSystem);
}

function renderPassportSystem(sys) {
  const info = passportData?.systems?.[sys];
  const body = $("passport-system-body");
  if (!info) {
    body.innerHTML = "";
    return;
  }
  body.innerHTML = info.locations
    .map((loc) => {
      const tier = loc.visited ? `tier-${loc.vibrancy || "active"}` : "tier-uncharted";
      const ageTxt = loc.visited ? fmtRelativeAge(loc.last_visit_ms) : "Uncharted";
      const tooltip = loc.visited && loc.last_visit_ms
        ? `Last visited ${new Date(loc.last_visit_ms).toLocaleString()} (${loc.visits}× total)`
        : "Not yet visited in this environment";
      return `
      <div class="atlas-item ${loc.visited ? "visited" : ""} ${tier}" data-sys="${sys}" data-uuid="${loc.uuid}" title="${tooltip}">
        <div class="atlas-left">
          <span class="world-dot"></span>
          <div style="min-width:0">
            <div class="atlas-name">${loc.name}</div>
            <div class="atlas-sub">${fmtType(loc.type)}${loc.parent_name ? ` · ${loc.parent_name}` : ""}</div>
          </div>
        </div>
        <div class="atlas-right">
          <span class="atlas-stamp">${loc.visited ? `${loc.visits}×` : "—"}</span>
          <span class="atlas-age">${ageTxt}</span>
        </div>
      </div>`;
    })
    .join("");

  body.querySelectorAll(".atlas-item").forEach((item) => {
    item.onclick = async () => {
      const s = item.dataset.sys;
      const uid = item.dataset.uuid;
      switchView("starmap");
      if (s !== currentSystem) await loadStarmap(s);
      starmap.focusLocation(uid);
    };
  });
}

// ── CO-PILOT VOICE STUDIO ──────────────────────────────────────────────────

function populateVoices() {
  const sel = $("cp-voice-select");
  if (!sel) return;
  const voices = audio.getVoices();
  const current = appConfig?.copilot?.voice_name || "";
  $("voice-count-hint").textContent = voices.length ? `(${voices.length} installed)` : "(loading voices…)";
  sel.innerHTML =
    `<option value="">Auto — Match Selected Persona</option>` +
    voices
      .map(
        (v) =>
          `<option value="${v.name}" ${v.name === current ? "selected" : ""}>${v.name} — ${v.lang}</option>`
      )
      .join("");
}

function renderMessageMatrix(cp) {
  const wrap = $("message-matrix");
  if (!wrap || !messageCatalog.length) return;
  const groups = {};
  for (const m of messageCatalog) {
    (groups[m.group] ||= []).push(m);
  }

  wrap.innerHTML = Object.entries(groups)
    .map(([gKey, items]) => {
      const chips = items
        .map((m) => {
          const enabled = cp.messages?.[m.key] !== false;
          return `
            <div class="msg-row ${enabled ? "" : "off"}" data-msg-row="${m.key}">
              <label class="msg-toggle">
                <input type="checkbox" data-msg-key="${m.key}" ${enabled ? "checked" : ""} />
                <span class="msg-name">${m.label}</span>
              </label>
              <button class="msg-play" data-play-key="${m.key}" title="Audition: ${m.sample}">▶</button>
            </div>`;
        })
        .join("");

      return `
        <div>
          <div class="msg-group-head">
            <span class="msg-group-title">${GROUP_LABELS[gKey] || gKey}</span>
            <div class="msg-group-actions">
              <button data-group-set="${gKey}" data-val="1">All</button>
              <button data-group-set="${gKey}" data-val="0">None</button>
            </div>
          </div>
          <div class="msg-chips">${chips}</div>
        </div>`;
    })
    .join("");

  wrap.querySelectorAll("[data-msg-key]").forEach((chk) => {
    chk.onchange = () => {
      const key = chk.dataset.msgKey;
      patchCoPilot({ messages: { [key]: chk.checked } });
    };
  });

  wrap.querySelectorAll("[data-group-set]").forEach((btn) => {
    btn.onclick = () => {
      const gKey = btn.dataset.groupSet;
      const val = btn.dataset.val === "1";
      const patch = {};
      for (const m of messageCatalog) {
        if (m.group === gKey) patch[m.key] = val;
      }
      patchCoPilot({ messages: patch });
    };
  });

  wrap.querySelectorAll("[data-play-key]").forEach((btn) => {
    btn.onclick = async () => {
      ensureAudioArmed();
      await apiJson(`/api/copilot/test/${btn.dataset.playKey}`, { method: "POST" });
    };
  });
}

function renderCoPilotConfig(cp) {
  audio.updateConfig(cp);
  document.querySelectorAll("#cp-persona-group .pill-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.persona === cp.voice_persona);
  });
  document.querySelectorAll("#cp-profile-group .pill-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.profile === cp.profile);
  });
  $("cp-volume").value = cp.volume;
  $("cp-volume-val").textContent = `${Math.round(cp.volume * 100)}%`;
  $("cp-rate").value = cp.voice_rate;
  $("cp-rate-val").textContent = `${Number(cp.voice_rate).toFixed(2)}×`;
  $("cp-pitch").value = cp.voice_pitch;
  $("cp-pitch-val").textContent = Number(cp.voice_pitch).toFixed(2);
  $("chk-use-tones").checked = Boolean(cp.use_tones);
  $("chk-use-speech").checked = Boolean(cp.use_speech);
  $("cp-overg").value = cp.over_g_threshold;
  $("cp-gear-agl").value = cp.gear_warn_agl_m;
  $("cp-qt-eta").value = cp.qt_eta_warn_s;

  populateVoices();
  renderMessageMatrix(cp);
}

async function patchCoPilot(patch) {
  const res = await apiJson("/api/copilot", {
    method: "POST",
    body: JSON.stringify(patch),
  });
  appConfig.copilot = res.copilot;
  renderCoPilotConfig(res.copilot);
}

function showAlertToast(alert) {
  const el = $("alert-toast");
  el.className = `alert-toast sev-${alert.severity}`;
  $("alert-toast-badge").textContent = alert.badge || "ALERT";
  $("alert-toast-text").textContent = alert.text || "";
  clearTimeout(bannerTimer);
  bannerTimer = setTimeout(() => el.classList.add("hidden"), 3400);
}

function prependCoPilotLog(alerts) {
  const feed = $("copilot-feed");
  for (const a of alerts) {
    const row = document.createElement("div");
    row.className = "tr-item";
    row.innerHTML = `
      <div class="tr-top">
        <span class="tr-badge sev-${a.severity}">${a.badge}</span>
        <span class="tr-time">${fmtClock(a.ts_ms)}</span>
      </div>
      <div class="tr-msg">${a.text}</div>
    `;
    feed.prepend(row);
  }
  while (feed.children.length > 60) feed.removeChild(feed.lastChild);
}

// ── LIVE TELEMETRY BINDING ─────────────────────────────────────────────────

function applyConnectionStatus(conn) {
  if (!conn) return;
  const pill = $("conn-pill");
  const st = conn.status || "DISCONNECTED";
  $("conn-label").textContent = st === "SIMULATOR" ? "Sim 20 Hz" : st === "LIVE" ? "Live gRPC" : st;
  pill.className =
    "conn-pill " +
    (st === "LIVE" ? "pill-live" : st === "SIMULATOR" ? "pill-sim" : st === "AUTH_ERROR" ? "pill-err" : "pill-dim");
  pill.title = conn.detail || "";
  $("setup-conn-status").textContent = st;
  $("setup-conn-detail").textContent = conn.detail || "";
}

function applyTelemetryFrame(frame, mapMeta) {
  if (!frame) return;
  const actor = frame.actor || {};
  const v = frame.vehicle || null;
  const loc = actor.location || {};
  const hier = (loc.hierarchy || []).map((h) => h.display_name || h.id);

  $("hdr-ship").textContent = v ? v.name : actor.locomotion || "On Foot";
  $("hdr-loc").textContent = hier.length ? hier[hier.length - 1] : "Acquiring…";
  $("hdr-uec").textContent = fmtUec(actor.uec_balance);

  if (v) {
    const hdg = Math.round(v.heading || 0);
    $("hud-hdg").textContent = `${String(hdg).padStart(3, "0")}°`;
    const arcFill = $("hdg-arc-fill");
    if (arcFill) arcFill.setAttribute("stroke-dashoffset", String(130 - (hdg / 360) * 130));
    $("hud-vel").textContent = fmtSpeed(v.speed);
    $("hud-ragl").textContent = fmtAgl(v.radar_altitude);
    const vsi = Number(v.vsi || 0);
    const vsiEl = $("hud-vsi");
    vsiEl.textContent = `${vsi >= 0 ? "+" : ""}${vsi.toFixed(1)}`;
    vsiEl.className = vsi < -35 ? "text-coral" : vsi < -15 ? "text-gold" : "";
    $("hud-g").textContent = `${Number(v.g_force || 0).toFixed(1)}G`;

    $("bar-h2").style.width = `${Math.round((v.hydrogen_fuel || 0) * 100)}%`;
    $("bar-qt").style.width = `${Math.round((v.quantum_fuel || 0) * 100)}%`;
    $("bar-shd").style.width = `${Math.round((v.shields?.level || 0) * 100)}%`;

    const qt = v.quantum || {};
    const qtStrip = $("hud-qt-strip");
    if (qt.state === "TRAVELING" || qt.state === "ALIGNING") {
      qtStrip.classList.remove("hidden");
      const destName = qt.destination?.display_name || "Target";
      $("hud-qt-dest").textContent = `${qt.state} → ${destName}`;
      $("hud-qt-eta").textContent =
        qt.state === "TRAVELING"
          ? `${formatDistance(qt.remaining_distance_m)} · ${Number(qt.eta_seconds || 0).toFixed(0)}s`
          : `Cal ${Math.round((qt.calibration_ratio || 0) * 100)}%`;
      const prog =
        qt.state === "TRAVELING"
          ? Math.round((mapMeta?.qt_progress || 0) * 100)
          : Math.round((qt.calibration_ratio || 0) * 100);
      $("bar-qt-prog").style.width = `${prog}%`;
    } else {
      qtStrip.classList.add("hidden");
    }
  } else {
    $("hud-vel").textContent = "On Foot";
    $("hud-ragl").textContent = "—";
    $("hud-qt-strip").classList.add("hidden");
  }

  $("hud-jurisdiction").textContent = (loc.jurisdiction || "LAWLESS SPACE").toUpperCase();
  const armEl = $("hud-armistice");
  armEl.textContent = loc.armistice_zone ? "ARMISTICE" : "WEAPONS FREE";
  armEl.className = `dh-pill ${loc.armistice_zone ? "text-mint" : "text-gold"}`;

  if (starmap) {
    // Auto-switch Starmap & rescroll camera on respawn, relocation, initial nav fix, or Jump Gate transit
    const liveSys = (mapMeta?.system || "").toLowerCase();
    const recSeq = mapMeta?.recenter_seq || 0;
    const shouldRecenter = recSeq > lastRecenterSeq;
    const reason = mapMeta?.recenter_reason || "";
    if (shouldRecenter) lastRecenterSeq = recSeq;

    const systemChanged = Boolean(liveSys && liveSys !== lastPlayerSystem);
    if (systemChanged) {
      const prevSys = lastPlayerSystem;
      lastPlayerSystem = liveSys;
      if (liveSys !== currentSystem) {
        loadStarmap(liveSys).then(() => {
          starmap.setLiveTelemetry(frame, mapMeta);
          starmap.focusLiveShip();
        });
        if (prevSys) {
          showAlertToast({
            severity: "info",
            badge: reason === "respawn" ? "REGENERATED" : "SYSTEM TRANSIT",
            text:
              reason === "respawn"
                ? `Regenerated in ${liveSys.toUpperCase()} (${mapMeta?.location_name || "Clinic"})`
                : `Entered ${liveSys.toUpperCase()} system`,
          });
        }
      } else if (shouldRecenter) {
        starmap.setLiveTelemetry(frame, mapMeta);
        starmap.focusLiveShip();
      }
    } else if (shouldRecenter) {
      if (liveSys && liveSys !== currentSystem) {
        loadStarmap(liveSys).then(() => {
          starmap.setLiveTelemetry(frame, mapMeta);
          starmap.focusLiveShip();
        });
      } else {
        starmap.setLiveTelemetry(frame, mapMeta);
        starmap.focusLiveShip();
      }
      if (reason === "respawn" || reason === "relocated") {
        showAlertToast({
          severity: "info",
          badge: reason === "respawn" ? "REGENERATED" : "RELOCATED",
          text: `Map recentered to ${mapMeta?.location_name || "new location"}`,
        });
      }
    } else if (starmap.followShip && liveSys && liveSys !== currentSystem) {
      loadStarmap(liveSys).then(() => {
        starmap.setLiveTelemetry(frame, mapMeta);
        starmap.setFollowShip(true);
      });
    }

    starmap.setLiveTelemetry(frame, mapMeta);

    // Event-driven overlay refresh: only query /api/starmap when visits/jumps/tracks actually changed!
    const ovVer = mapMeta?.overlay_version ?? 0;
    const now = performance.now();
    if (activeView === "starmap" && !document.hidden && ovVer !== lastOverlayVersion && now - lastOverlaySync > 2500) {
      lastOverlaySync = now;
      lastOverlayVersion = ovVer;
      apiJson(
        `/api/starmap?system=${encodeURIComponent(currentSystem)}&scope=${encodeURIComponent(mapOverlayScope)}`
      )
        .then((d) => {
          starmap.setOverlay(d.overlay);
          renderArcsList(d.overlay?.arcs || [], d.overlay?.tracks || [], d.system);
        })
        .catch(() => {});
    }
  }

  if (activeView === "copilot") {
    $("cp-hull-pct").textContent = v?.health != null ? `HULL ${Math.round(v.health * 100)}%` : "HULL —";
    const ann = v?.annunciators || {};
    document.querySelectorAll("#annunciator-grid .ann-pill").forEach((lamp) => {
      const st = ann[lamp.dataset.lamp] || "OFF";
      lamp.className = "ann-pill";
      if (st === "NOMINAL") lamp.classList.add("nominal");
      else if (st.startsWith("MINOR")) lamp.classList.add("minor");
      else if (st.startsWith("MAJOR")) lamp.classList.add("major");
    });

    const faces = v?.shields?.faces || [];
    for (let i = 0; i < 4; i++) {
      const val = faces.length === 1 ? faces[0] : faces[i] ?? 0;
      const arc = $(`sh-arc-${i}`);
      const txt = $(`sh-txt-${i}`);
      if (arc) {
        arc.setAttribute("stroke", val <= 0.22 ? "#FF564A" : val <= 0.5 ? "#F4B860" : "#52C8FF");
        arc.setAttribute("opacity", String(0.2 + val * 0.8));
      }
      if (txt) txt.textContent = v?.shields ? `${Math.round(val * 100)}%` : "—";
    }

    const env = actor.environment || {};
    const vit = actor.vitals || {};
    const brEl = $("cp-breathable");
    brEl.textContent = env.breathable === false ? "NO" : env.breathable ? "OK" : "—";
    brEl.className = env.breathable === false ? "text-coral" : "text-mint";
    $("cp-temp").textContent = env.external_temp_c != null ? `${env.external_temp_c.toFixed(0)}°C` : "—";
    $("cp-rad").textContent = env.radiation_rate != null ? `${env.radiation_rate.toFixed(2)}` : "—";
    $("cp-gear").textContent = v?.gear || "—";
    $("cp-o2").textContent = vit.oxygen != null ? `${Math.round(vit.oxygen * 100)}%` : "—";
    const decoy = (frame.weapons?.countermeasures || []).find((c) => c.type === "DECOY");
    $("cp-decoy").textContent = decoy ? String(decoy.amount) : "—";
    const dbg = frame.game?.debug;
    $("dbg-sfps").textContent = dbg?.server_fps != null ? `${dbg.server_fps.toFixed(0)} fps` : "—";
    $("cp-shard-name").textContent = dbg?.shard_name || "Local";
  }
}

function renderVersionAlignment(v) {
  if (!v) return;
  const up = v.upstream || {};
  const loc = v.local || {};
  const live = loc.live || {};
  const ptu = loc.ptu || {};

  $("ver-live-val").innerHTML = `${live.game_version || "Not synced"} <span class="${live.aligned ? "text-mint" : "text-gold"}">${live.aligned ? "· ALIGNED" : "· UPDATE AVAILABLE"}</span>`;
  const liveWikiNote = up.wiki_live_behind
    ? `Wiki DataForge still at ${up.wiki_live_build || "?"} + ${live.ptu_additions || 0} UEX ${up.live_version} nodes`
    : `${up.wiki_live_build || "Wiki DataForge"}`;
  $("ver-live-sub").textContent = `Upstream LIVE: ${up.live_version || "?"} · ${live.count || 0} nodes · ${liveWikiNote}`;

  const ptuActive = Boolean(up.ptu_active);
  if (!ptuActive) {
    $("ver-ptu-val").innerHTML = `None active <span class="soft-copy">· IDLE</span>`;
    $("ver-ptu-sub").textContent = `No PTU currently live upstream (cached PTU catalog: ${ptu.count || 0} nodes)`;
  } else {
    $("ver-ptu-val").innerHTML = `${ptu.game_version || "Not synced"} <span class="${ptu.aligned ? "text-mint" : "text-gold"}">${ptu.aligned ? "· ALIGNED" : "· UPDATE AVAILABLE"}</span>`;
    const ptuNote = ptu.is_custom_import
      ? "Custom local Data.p4k import"
      : up.wiki_has_ptu_positions
        ? `Exact Wiki PTU dump (${up.wiki_ptu_build})`
        : `Wiki base + ${ptu.ptu_additions || 0} UEX PTU nodes (import PTU JSON for exact surface XYZ)`;
    $("ver-ptu-sub").textContent = `Upstream PTU: ${up.ptu_version} · ${ptu.count || 0} nodes · ${ptuNote}`;
  }

  $("setup-catalog-count").textContent = `ACTIVE: ${(loc.active_channel || "live").toUpperCase()}`;
}

async function loadVersionAlignment() {
  try {
    const v = await apiJson("/api/starmap/versions");
    renderVersionAlignment(v);
    maybePromptVersionUpdate(v);
  } catch (err) {
    $("setup-action-msg").textContent = `Version check offline: ${err.message}`;
  }
}

function maybePromptVersionUpdate(v) {
  if (!v) return;
  const up = v.upstream || {};
  const loc = v.local || {};
  const live = loc.live || {};
  const ptu = loc.ptu || {};
  const activeCh = (loc.active_channel || currentChannel || "live").toLowerCase();

  let targetCh = null;
  let targetVer = "";
  let localVer = "";

  // Prioritize the active channel if it needs a sync; otherwise notify if LIVE has a new patch
  if (activeCh === "ptu" && up.ptu_active && !ptu.aligned) {
    targetCh = "ptu";
    targetVer = up.ptu_version || "PTU";
    localVer = ptu.game_version || "Not synced";
  } else if (up.live_version && !live.aligned) {
    targetCh = "live";
    targetVer = up.live_version;
    localVer = live.game_version || "Not synced";
  } else if (up.ptu_active && !ptu.aligned) {
    targetCh = "ptu";
    targetVer = up.ptu_version || "PTU";
    localVer = ptu.game_version || "Not synced";
  }

  const promptEl = $("version-update-prompt");
  if (!promptEl) return;
  if (!targetCh) {
    promptEl.classList.add("hidden");
    pendingVersionPrompt = null;
    return;
  }

  const key = `${targetCh}:${targetVer}:${up.wiki_live_build || ""}`;
  if (dismissedVersionKey === key) return;

  pendingVersionPrompt = { channel: targetCh, version: targetVer, key };
  const label = targetCh.toUpperCase();
  const isDataForgeUpgrade =
    targetCh === "live" && !up.wiki_live_behind && (live.major_version || "") === targetVer;
  $("vu-title").textContent = isDataForgeUpgrade
    ? `Exact ${label} v${targetVer} DataForge ready`
    : `${label} updated to v${targetVer}`;
  $("vu-detail").textContent = isDataForgeUpgrade
    ? `Wiki published exact 3D coordinates (${up.wiki_live_build}). Sync ${label} starmap data now?`
    : `Your local ${label} starmap is ${localVer}. Would you like to sync ${label} starmap data now?`;
  const syncBtn = $("btn-vu-sync");
  syncBtn.disabled = false;
  syncBtn.textContent = "Yes, Sync Data";
  promptEl.classList.remove("hidden");
}

// ── SETUP VIEW ─────────────────────────────────────────────────────────────

function renderSetup() {
  if (!appConfig) return;
  document.querySelectorAll("#mode-switch-group .pill-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === appConfig.mode);
  });
  $("inp-grpc-host").value = appConfig.grpc_host || "127.0.0.1";
  $("inp-grpc-port").value = appConfig.grpc_port || 2942;
  $("passphrase-hint").textContent = appConfig.has_passphrase
    ? "Passphrase saved locally in user_data/config.json"
    : "No passphrase saved yet";

  const cardsEl = $("scenario-cards");
  cardsEl.innerHTML = scenarios
    .map(
      (sc) => `
      <button class="scenario-card ${sc.id === appConfig.simulator_scenario ? "active" : ""}" data-scen="${sc.id}">
        <div class="scen-name">${sc.name}</div>
        <div class="scen-ship">${sc.ship} · ${sc.system.toUpperCase()}</div>
        <div class="scen-sub">${sc.subtitle}</div>
      </button>`
    )
    .join("");
  cardsEl.querySelectorAll(".scenario-card").forEach((btn) => {
    btn.onclick = async () => {
      const scenId = btn.dataset.scen;
      if (scenId === "nyx_ptu_tour" && currentChannel !== "ptu") {
        await switchStarmapChannel("ptu");
      }
      const res = await apiJson("/api/connection", {
        method: "POST",
        body: JSON.stringify({ mode: "simulator", simulator_scenario: scenId }),
      });
      appConfig = res.config;
      renderSetup();
      const scenObj = scenarios.find((s) => s.id === scenId);
      if (scenObj && scenObj.system !== currentSystem) loadStarmap(scenObj.system);
    };
  });
}

// ── WEBSOCKET ──────────────────────────────────────────────────────────────

function connectWebSocket() {
  clearTimeout(wsReconnectTimer);
  if (activeWs) {
    try {
      activeWs.onclose = null;
      activeWs.close();
    } catch (_) {}
  }
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws`);
  activeWs = ws;

  ws.onopen = () => {
    if (audio.armed) notifyWsAudio(true);
  };

  ws.onmessage = (evt) => {
    const msg = JSON.parse(evt.data);
    if (msg.type === "hello") {
      applyConnectionStatus(msg.connection);
      if (msg.frame) applyTelemetryFrame(msg.frame, msg.map_meta);
      if (msg.recent_alerts?.length) prependCoPilotLog(msg.recent_alerts);
      if (msg.version_check) {
        renderVersionAlignment(msg.version_check);
        maybePromptVersionUpdate(msg.version_check);
      }
    } else if (msg.type === "version_update") {
      if (msg.versions) {
        renderVersionAlignment(msg.versions);
        maybePromptVersionUpdate(msg.versions);
      }
    } else if (msg.type === "status") {
      applyConnectionStatus(msg.connection);
    } else if (msg.type === "telemetry") {
      applyConnectionStatus(msg.connection);
      applyTelemetryFrame(msg.frame, msg.map_meta);
    } else if (msg.type === "alerts") {
      const alerts = msg.alerts || [];
      if (alerts.length) {
        showAlertToast(alerts[0]);
        prependCoPilotLog(alerts);
        alerts.forEach((a) => audio.dispatch(a));
      }
    } else if (msg.type === "alerts_visual") {
      // Visual-only update (another tab currently owns voice output)
      const alerts = msg.alerts || [];
      if (alerts.length) {
        showAlertToast(alerts[0]);
        prependCoPilotLog(alerts);
      }
    } else if (msg.type === "audio_disarmed") {
      if (audio.armed) {
        audio.arm(false);
        syncAudioPill();
      }
    } else if (msg.type === "data_cleared") {
      loadStarmap(currentSystem);
      if (activeView === "logbook") loadSessions();
      if (activeView === "passport") loadPassport();
    }
  };
  ws.onclose = () => {
    if (activeWs === ws) {
      wsReconnectTimer = setTimeout(connectWebSocket, 1500);
    }
  };
}

// ── BOOTSTRAP ──────────────────────────────────────────────────────────────

async function init() {
  document.querySelectorAll(".nav-link").forEach((btn) => {
    btn.onclick = () => switchView(btn.dataset.view);
  });

  const armBtn = $("btn-audio-arm");
  // Armed by default: unlocks automatically if browser permits autoplay, or on the first click anywhere in the tab
  audio.onStateChange = () => {
    syncAudioPill();
    if (audio.armed && audio.unlocked) notifyWsAudio(true);
  };
  audio.onDisarmCallback = () => syncAudioPill();
  audio.arm(true, { silent: true, fromGesture: false });
  syncAudioPill();
  armBtn.onclick = () => {
    // If armed-but-locked by browser autoplay, one click unlocks it (no disarm+rearm needed!)
    if (audio.armed && !audio.unlocked) {
      audio.unlockFromGesture({ playPip: true });
      notifyWsAudio(true);
      syncAudioPill();
      return;
    }
    const armed = audio.arm(!audio.armed, { fromGesture: true });
    syncAudioPill();
    notifyWsAudio(armed);
  };

  // Startup version update prompt actions
  const vuSyncBtn = $("btn-vu-sync");
  const vuDismissBtn = $("btn-vu-dismiss");
  if (vuDismissBtn) {
    vuDismissBtn.onclick = () => {
      if (pendingVersionPrompt) dismissedVersionKey = pendingVersionPrompt.key;
      $("version-update-prompt")?.classList.add("hidden");
    };
  }
  if (vuSyncBtn) {
    vuSyncBtn.onclick = async () => {
      if (!pendingVersionPrompt) return;
      const targetCh = pendingVersionPrompt.channel;
      vuSyncBtn.disabled = true;
      vuSyncBtn.textContent = `Syncing ${targetCh.toUpperCase()}…`;
      try {
        const res = await apiJson(`/api/starmap/refresh?channel=${encodeURIComponent(targetCh)}`, {
          method: "POST",
        });
        renderVersionAlignment(res.versions);
        $("version-update-prompt")?.classList.add("hidden");
        pendingVersionPrompt = null;
        await loadStarmap(currentSystem);
        if (activeView === "logbook") loadSessions();
        if (activeView === "passport") loadPassport();
        const newVer = res.versions?.local?.[targetCh]?.game_version || targetCh.toUpperCase();
        showAlertToast({
          severity: "info",
          badge: "STARMAP SYNCED",
          text: `${targetCh.toUpperCase()} catalog updated to ${newVer}`,
        });
      } catch (err) {
        vuSyncBtn.disabled = false;
        vuSyncBtn.textContent = "Retry Sync";
        $("vu-detail").textContent = `Sync failed: ${err.message}`;
      }
    };
  }

  audio.onVoicesChanged(() => populateVoices());

  starmap = new StarmapCanvas($("starmap-canvas"), {
    onSelect: (loc, visit) => openInspector(loc, visit),
    onScaleChange: (txt) => ($("map-scale-text").textContent = txt),
    onFollowChange: (on) => $("btn-map-follow").classList.toggle("active", Boolean(on)),
  });
  $("btn-map-follow").classList.toggle("active", starmap.followShip);
  initMapSearch();

  $("btn-close-inspector").onclick = () => {
    $("map-inspector").classList.add("hidden");
    starmap.selectedUuid = null;
  };
  $("btn-legs-toggle").onclick = (e) => {
    const open = $("legs-sheet").classList.contains("hidden");
    $("map-inspector").classList.add("hidden");
    $("legs-sheet").classList.toggle("hidden", !open);
    e.currentTarget.classList.toggle("active", open);
  };
  $("btn-close-legs").onclick = () => {
    $("legs-sheet").classList.add("hidden");
    $("btn-legs-toggle").classList.remove("active");
  };

  document.querySelectorAll("#channel-switcher .dock-btn").forEach((btn) => {
    btn.onclick = () => switchStarmapChannel(btn.dataset.channel);
  });
  document.querySelectorAll("#system-switcher .dock-btn").forEach((btn) => {
    btn.onclick = () => {
      if (btn.dataset.system !== lastPlayerSystem) {
        starmap.setFollowShip(false);
      }
      loadStarmap(btn.dataset.system);
    };
  });
  document.querySelectorAll("#map-scope-switcher .dock-btn").forEach((btn) => {
    btn.onclick = async () => {
      const next = btn.dataset.mapScope === "all" ? "all" : "session";
      if (next === mapOverlayScope) return;
      mapOverlayScope = next;
      document.querySelectorAll("#map-scope-switcher .dock-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.mapScope === mapOverlayScope);
      });
      const d = await apiJson(
        `/api/starmap?system=${encodeURIComponent(currentSystem)}&scope=${encodeURIComponent(mapOverlayScope)}`
      );
      starmap.setOverlay(d.overlay);
      renderArcsList(d.overlay?.arcs || [], d.overlay?.tracks || [], d.system);
    };
  });
  document.querySelectorAll("[data-layer]").forEach((btn) => {
    btn.onclick = () => {
      const on = !btn.classList.contains("active");
      btn.classList.toggle("active", on);
      starmap.setLayer(btn.dataset.layer, on);
    };
  });
  $("btn-map-follow").onclick = async () => {
    const on = !starmap.followShip;
    if (on && lastPlayerSystem && lastPlayerSystem !== currentSystem) {
      await loadStarmap(lastPlayerSystem);
    }
    starmap.setFollowShip(on);
  };
  $("btn-map-reset").onclick = () => starmap.resetCamera();
  $("btn-refresh-sessions").onclick = () => loadSessions();
  document.querySelectorAll("#logbook-env-switcher .lf-btn").forEach((btn) => {
    btn.onclick = () => switchStarmapChannel(btn.dataset.lbEnv);
  });
  document.querySelectorAll("#logbook-scope-switcher .lf-scope-btn").forEach((btn) => {
    btn.onclick = () => {
      logbookScope = btn.dataset.scope;
      selectedSessionId = null;
      loadSessions();
    };
  });

  // Co-Pilot Voice Studio controls
  document.querySelectorAll("#cp-persona-group .pill-btn").forEach((btn) => {
    btn.onclick = () => {
      const pKey = btn.dataset.persona;
      const preset = VOICE_PERSONAS[pKey];
      if (!preset) return;
      patchCoPilot({
        voice_persona: pKey,
        voice_name: "",
        voice_rate: preset.rate,
        voice_pitch: preset.pitch,
        use_speech: preset.use_speech,
        use_tones: preset.use_tones,
      });
    };
  });
  document.querySelectorAll("#cp-profile-group .pill-btn").forEach((btn) => {
    btn.onclick = () => patchCoPilot({ profile: btn.dataset.profile });
  });
  $("cp-voice-select").onchange = (e) => patchCoPilot({ voice_name: e.target.value });
  $("cp-volume").oninput = (e) => {
    const v = Number(e.target.value);
    $("cp-volume-val").textContent = `${Math.round(v * 100)}%`;
    audio.updateConfig({ volume: v });
  };
  $("cp-volume").onchange = (e) => patchCoPilot({ volume: Number(e.target.value) });
  $("cp-rate").oninput = (e) => {
    const v = Number(e.target.value);
    $("cp-rate-val").textContent = `${v.toFixed(2)}×`;
    audio.updateConfig({ voice_rate: v });
  };
  $("cp-rate").onchange = (e) => patchCoPilot({ voice_rate: Number(e.target.value) });
  $("cp-pitch").oninput = (e) => {
    const v = Number(e.target.value);
    $("cp-pitch-val").textContent = v.toFixed(2);
    audio.updateConfig({ voice_pitch: v });
  };
  $("cp-pitch").onchange = (e) => patchCoPilot({ voice_pitch: Number(e.target.value) });
  $("chk-use-tones").onchange = (e) => patchCoPilot({ use_tones: e.target.checked });
  $("chk-use-speech").onchange = (e) => patchCoPilot({ use_speech: e.target.checked });
  $("cp-overg").onchange = (e) => patchCoPilot({ over_g_threshold: Number(e.target.value) });
  $("cp-gear-agl").onchange = (e) => patchCoPilot({ gear_warn_agl_m: Number(e.target.value) });
  $("cp-qt-eta").onchange = (e) => patchCoPilot({ qt_eta_warn_s: Number(e.target.value) });

  $("btn-preview-voice").onclick = () => {
    ensureAudioArmed();
    const sample = {
      id: "preview",
      category: "navigation",
      severity: "info",
      priority: 2,
      tone: "qt_chime",
      text: "StarTrail Co-Pilot online. Five hundred, one hundred, fifty, touchdown.",
      badge: "VOICE PREVIEW",
      ts_ms: Date.now(),
    };
    showAlertToast(sample);
    audio.dispatch(sample);
  };

  $("btn-descent-check").onclick = () => {
    ensureAudioArmed();
    audio.runDescentCheck((alert) => {
      showAlertToast(alert);
      prependCoPilotLog([alert]);
    });
  };

  $("btn-msgs-all").onclick = () => {
    const patch = {};
    messageCatalog.forEach((m) => (patch[m.key] = true));
    patchCoPilot({ messages: patch });
  };
  $("btn-msgs-none").onclick = () => {
    const patch = {};
    messageCatalog.forEach((m) => (patch[m.key] = false));
    patchCoPilot({ messages: patch });
  };

  // Setup controls
  document.querySelectorAll("#mode-switch-group .pill-btn").forEach((btn) => {
    btn.onclick = async () => {
      const res = await apiJson("/api/connection", {
        method: "POST",
        body: JSON.stringify({ mode: btn.dataset.mode }),
      });
      appConfig = res.config;
      renderSetup();
    };
  });

  $("btn-save-live").onclick = async () => {
    const payload = {
      mode: "live",
      grpc_host: $("inp-grpc-host").value.trim() || "127.0.0.1",
      grpc_port: Number($("inp-grpc-port").value) || 2942,
    };
    const pass = $("inp-passphrase").value.trim();
    if (pass) payload.passphrase = pass;
    const res = await apiJson("/api/connection", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    appConfig = res.config;
    $("inp-passphrase").value = "";
    renderSetup();
  };

  $("btn-check-versions").onclick = async () => {
    $("setup-action-msg").textContent = "Checking current LIVE & PTU versions from UEX Corp and Star Citizen Wiki…";
    await loadVersionAlignment();
    $("setup-action-msg").textContent = "Version alignment check complete.";
  };

  $("btn-sync-live").onclick = async () => {
    $("setup-action-msg").textContent = "Syncing LIVE starmap catalog from Star Citizen Wiki…";
    try {
      const res = await apiJson("/api/starmap/refresh?channel=live", { method: "POST" });
      renderVersionAlignment(res.versions);
      $("setup-action-msg").textContent = "LIVE starmap catalog synced and verified.";
      loadStarmap(currentSystem);
    } catch (err) {
      $("setup-action-msg").textContent = `LIVE sync failed: ${err.message}`;
    }
  };

  $("btn-sync-ptu").onclick = async () => {
    $("setup-action-msg").textContent = "Syncing PTU starmap catalog (Wiki DataForge + UEX Corp PTU)…";
    try {
      const res = await apiJson("/api/starmap/refresh?channel=ptu", { method: "POST" });
      renderVersionAlignment(res.versions);
      $("setup-action-msg").textContent = "PTU starmap catalog synced and verified.";
      loadStarmap(currentSystem);
    } catch (err) {
      $("setup-action-msg").textContent = `PTU sync failed: ${err.message}`;
    }
  };

  $("inp-import-ptu").onchange = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    $("setup-action-msg").textContent = `Importing ${file.name} into PTU catalog…`;
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const res = await apiJson("/api/starmap/import", {
        method: "POST",
        body: JSON.stringify({ channel: "ptu", version_label: file.name.replace(/\.json$/i, ""), payload: parsed }),
      });
      $("setup-action-msg").textContent = `Imported ${res.summary.count} locations into PTU channel.`;
      await switchStarmapChannel("ptu");
      await loadVersionAlignment();
    } catch (err) {
      $("setup-action-msg").textContent = `Import failed: ${err.message}`;
    }
    e.target.value = "";
  };

  $("btn-clear-data").onclick = async () => {
    if (!confirm("Permanently delete all locally recorded StarTrail sessions, jumps, and visits?")) return;
    await apiJson("/api/data/clear", { method: "POST" });
    $("setup-action-msg").textContent = "All local logbook data wiped.";
  };

  const [cfgRes, healthRes] = await Promise.all([apiJson("/api/config"), apiJson("/api/health")]);
  appConfig = cfgRes.config;
  scenarios = cfgRes.scenarios || [];
  messageCatalog = cfgRes.message_catalog || [];
  $("setup-catalog-count").textContent = `${healthRes.catalog_count} locations`;

  renderCoPilotConfig(appConfig.copilot);
  renderSetup();
  await loadStarmap(currentSystem);
  connectWebSocket();
}

init();
