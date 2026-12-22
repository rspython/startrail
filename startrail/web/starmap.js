/**
 * StarTrail Interactive 2.5D/3D Holographic Starmap & Planetary Aviation Telemetry Renderer.
 *
 * Scales continuously from 60 Gm star-system view -> true-radius 3D wireframe planet globes
 * (with lat/lon graticule, orbital markers, surface outposts) -> 20 m/px local aviation scale
 * showing altitude-colored 3D flight path ribbons, ground-track shadows, and drop-stems.
 */

const SYSTEM_DEFAULT_SCALE = {
  stanton: 1.15e8,
  pyro: 1.85e8,
  nyx: 1.58e8,
};

const SYSTEM_BELTS = {
  stanton: [{ name: "Aaron Halo", radius: 15.5e9, width: 1.2e9, color: "rgba(130, 178, 215, 0.14)" }],
  nyx: [
    { name: "Glaciem Ring", radius: 15.0e9, width: 1.4e9, color: "rgba(120, 200, 245, 0.22)" },
    { name: "Keeger Belt", radius: 48.0e9, width: 2.2e9, color: "rgba(165, 190, 215, 0.16)" },
  ],
  pyro: [{ name: "Akiro Cluster", radius: 28.0e9, width: 1.8e9, color: "rgba(232, 136, 92, 0.12)" }],
};

// Real physical Star Citizen body radii in meters
const BODY_RADII_M = {
  hurston: 1_000_000,
  crusader: 7_450_000,
  arccorp: 800_000,
  microtech: 1_000_000,
  aberdeen: 274_000,
  arial: 344_000,
  ita: 325_000,
  magda: 340_000,
  cellin: 260_000,
  daymar: 295_000,
  yela: 313_000,
  lyria: 223_000,
  wala: 283_000,
  calliope: 240_000,
  clio: 337_000,
  euterpe: 213_000,
  "pyro i": 720_000,
  monox: 920_000,
  bloom: 1_050_000,
  "pyro iv": 1_050_000,
  "pyro v": 4_200_000,
  terminus: 1_100_000,
  adir: 270_000,
  fairo: 290_000,
  fuego: 240_000,
  ignis: 310_000,
  vatra: 280_000,
  vuur: 260_000,
  "nyx i": 950_000,
  "nyx ii": 1_100_000,
  "nyx iii": 2_600_000,
};

export function formatDistance(meters) {
  const m = Math.abs(meters || 0);
  if (m >= 1e9) return `${(m / 1e9).toFixed(2)} Gm`;
  if (m >= 1e6) return `${(m / 1e6).toFixed(1)} Mm`;
  if (m >= 1e3) return `${(m / 1e3).toFixed(1)} km`;
  return `${Math.round(m)} m`;
}

function norm3(x, y, z) {
  const len = Math.hypot(x, y, z) || 1;
  return [x / len, y / len, z / len];
}

function cross3(a, b) {
  return [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
}

function altColor(ragl) {
  if (ragl == null) return "#52C8FF";
  if (ragl < 450) return "#4DE0A5"; // low approach / landing
  if (ragl < 1800) return "#F4B860"; // mid-altitude cruise
  return "#52C8FF"; // high-altitude flight
}

export class StarmapCanvas {
  constructor(canvas, { onSelect, onScaleChange, onFollowChange } = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onSelect = onSelect || (() => {});
    this.onScaleChange = onScaleChange || (() => {});
    this.onFollowChange = onFollowChange || (() => {});

    this.system = "stanton";
    this.locations = [];
    this.byUuid = new Map();
    this._starNode = null;
    this._orbitBodies = [];
    this.visitedMap = new Map();
    this.arcs = [];
    this.tracks = [];
    this.liveMeta = null;
    this.liveFrame = null;

    this.layers = {
      trails: true,
      orbits: true,
      pois: true,
      heatmap: true,
    };
    this.followShip = true;
    this._autoZoomRegime = null;
    this._manualZoomLocked = false;

    this.cam = {
      cx: 0,
      cy: 0,
      cz: 0,
      mpp: 1.15e8,
      yaw: 0.24,
      tilt: 0.68,
    };
    this.targetCam = { ...this.cam };

    this.selectedUuid = null;
    this.hoveredUuid = null;
    this.projected = [];
    this._labelBoxes = [];

    this.bgStars = Array.from({ length: 240 }, (_, i) => ({
      x: ((i * 73.13 + (i % 7) * 11.3) % 100) / 100,
      y: ((i * 41.77 + (i % 5) * 17.9) % 100) / 100,
      r: i % 9 === 0 ? 1.4 : i % 3 === 0 ? 0.9 : 0.6,
      a: 0.1 + ((i * 23) % 40) / 100,
      tint: i % 11 === 0 ? "rgba(130, 210, 255," : i % 13 === 0 ? "rgba(255, 224, 175," : "rgba(215, 232, 248,",
    }));

    this._drag = null;
    this._active = true;
    this._lastRenderMs = 0;
    this._needsImmediateRender = true;
    this._onVisibility = () => {
      if (!document.hidden && this._active) {
        this._needsImmediateRender = true;
        this._ensureLoop();
      }
    };
    document.addEventListener("visibilitychange", this._onVisibility);
    this._bindEvents();
    this._resize();
    this._ensureLoop();
  }

  setActive(active) {
    this._active = Boolean(active);
    if (this._active && !document.hidden) {
      this._needsImmediateRender = true;
      this._ensureLoop();
    }
  }

  _ensureLoop() {
    if (!this._raf) {
      this._raf = requestAnimationFrame((t) => this._loop(t));
    }
  }

  destroy() {
    if (this._raf) cancelAnimationFrame(this._raf);
    this._raf = null;
    document.removeEventListener("visibilitychange", this._onVisibility);
  }

  _bodyRadiusM(loc) {
    if (!loc) return 900_000;
    const key = (loc.name || "").toLowerCase();
    if (BODY_RADII_M[key]) return BODY_RADII_M[key];
    return loc.type === "Moon" ? 280_000 : 950_000;
  }

  setSystemData(system, locations, overlay) {
    const changed = this.system !== system;
    this.system = system;
    this.locations = locations || [];
    this.byUuid = new Map(this.locations.map((l) => [l.uuid, l]));
    this._starNode = this.locations.find((l) => l.type === "Star") || null;
    this._orbitBodies = this.locations.filter((l) => l.type === "Planet" || l.type === "Moon");
    this.setOverlay(overlay);
    if (changed) {
      this._autoZoomRegime = null;
      this._manualZoomLocked = false;
      this.resetCamera({ keepFollow: this.followShip });
    }
    if (this.followShip && this.liveMeta && (this.liveMeta.system || "").toLowerCase() === system) {
      this._applyFollowCamera(true);
    }
  }

  setOverlay(overlay) {
    this.visitedMap = new Map();
    if (overlay && overlay.visited) {
      for (const v of overlay.visited) {
        this.visitedMap.set(v.location_uuid, v);
      }
      for (const v of overlay.visited) {
        let node = this.byUuid.get(v.location_uuid);
        while (node && node.parent_uuid) {
          const p = node.parent_uuid;
          if (!this.visitedMap.has(p)) {
            this.visitedMap.set(p, {
              location_uuid: p,
              visit_count: v.visit_count,
              last_visit_ms: v.last_visit_ms,
              inherited: true,
            });
          }
          node = this.byUuid.get(p);
        }
      }
    }
    this.arcs = (overlay && overlay.arcs) || [];
    this.tracks = (overlay && overlay.tracks) || [];
  }

  setLiveTelemetry(frame, mapMeta) {
    this.liveFrame = frame;
    this.liveMeta = mapMeta;
    if (this.followShip && mapMeta) {
      const liveSys = (mapMeta.system || "").toLowerCase();
      if (!liveSys || liveSys === this.system) {
        this._applyFollowCamera(false);
      }
    }
  }

  /** Compute 3D world coordinates for Orbital Markers (OM-1..OM-6) around a planet/moon. */
  _omWorldPos(body, omLabel) {
    if (!body || !omLabel) return null;
    const omR = this._bodyRadiusM(body) * 1.42;
    const offsets = {
      "OM-1": [0, 0, omR],
      "OM-2": [0, 0, -omR],
      "OM-3": [0, omR, 0],
      "OM-4": [0, -omR, 0],
      "OM-5": [omR, 0, 0],
      "OM-6": [-omR, 0, 0],
    };
    const off = offsets[omLabel.toUpperCase()];
    if (!off) return null;
    return { x: body.x + off[0], y: body.y + off[1], z: body.z + off[2] };
  }

  /** Effective altitude (m): uses radar AGL below 500m, cleanly falls back to MSL above 500m. */
  _effectiveAltitudeM() {
    const v = this.liveFrame?.vehicle || null;
    if (!v) return null;
    const ragl = v.radar_altitude;
    const alt = v.altitude;
    const landed = Boolean(v.is_landed);
    if (landed) return 0;
    // Above ~500m, Star Citizen radar_altitude can read 0 or null — always trust MSL altitude there!
    if (alt != null && alt > 600 && (ragl == null || ragl < 1)) return alt;
    if (ragl != null && ragl > 0.05 && (alt == null || alt < 1500)) return ragl;
    return alt != null ? alt : ragl;
  }

  /** Compute the ideal flight regime & automatic zoom (mpp) for the ship's current altitude/location. */
  _computeAutoZoom(pos) {
    const sysDefault = SYSTEM_DEFAULT_SCALE[this.system] || 1.2e8;
    if (!pos) {
      return { regime: "space", mpp: sysDefault, tilt: 0.68 };
    }

    const effAlt = this._effectiveAltitudeM();

    // 1. Active Quantum Travel -> zoom out to frame route (orbital OM hop vs cross-system jump)
    if (pos.inQt) {
      if (pos.orbitalQt && pos.body) {
        const bodyR = this._bodyRadiusM(pos.body);
        return { regime: "planet_orbit", mpp: Math.max(2200, bodyR / 105), tilt: 0.62 };
      }
      const rem = pos.remainingM ?? 1.5e10;
      const legDist =
        pos.origin && pos.dest
          ? Math.hypot(pos.dest.x - pos.origin.x, pos.dest.y - pos.origin.y, pos.dest.z - pos.origin.z)
          : rem;
      const span = Math.max(rem, Math.min(legDist, rem * 1.6));
      const mpp = Math.max(3.5e6, Math.min(sysDefault, span / 220));
      return { regime: "qt", mpp, tilt: 0.66 };
    }

    // 2. Holding at an Orbital Marker (OM-1..OM-6) -> frame full 3D planet globe + OM ring cleanly!
    if (pos.atOrbitalMarker && pos.body) {
      const bodyR = this._bodyRadiusM(pos.body);
      return { regime: "planet_orbit", mpp: Math.max(2200, bodyR / 105), tilt: 0.62 };
    }

    // 3. Approximate jurisdiction sector OR Dog-Leg deep-space waypoint -> wide space view
    if (pos.approxRegion || pos.atWaypoint) {
      return { regime: "space", mpp: Math.min(sysDefault, 5.5e7), tilt: 0.68 };
    }

    const node = pos.node || null;
    const isSurfacePoi =
      node && (node.type === "Outpost" || node.type === "LandingZone" || node.type === "PointOfInterest");
    const isPlanetOrMoon = node && (node.type === "Planet" || node.type === "Moon");

    // 4. Full local aviation zoom reached by <= 3 km altitude (MSL or AGL) so zooming completes well above 500m radar handoff!
    if ((effAlt != null && effAlt <= 3000) || (isSurfacePoi && effAlt == null)) {
      let trackSpanM = 0;
      const liveTrack = this.liveMeta?.live_track;
      if (liveTrack && liveTrack.length >= 2) {
        let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
        for (const pt of liveTrack) {
          const dx = pt.dx_m || 0;
          const dy = pt.dy_m || 0;
          if (dx < minX) minX = dx;
          if (dx > maxX) maxX = dx;
          if (dy < minY) minY = dy;
          if (dy > maxY) maxY = dy;
        }
        trackSpanM = Math.max(maxX - minX, maxY - minY);
      }
      // Full crisp local zoom (~150-240 m/px) by 3 km, expanding smoothly only if the flight track grows wider
      const mpp = Math.max(110, Math.min(1800, Math.max(trackSpanM / 280, 185)));
      return { regime: "surface", mpp, tilt: 0.54 };
    }

    // 5. High orbital descent (3 km -> 180 km MSL): start zooming in high up & smoothly reach full zoom by 3 km!
    if ((effAlt != null && effAlt <= 180_000) || isPlanetOrMoon) {
      const bodyNode =
        isPlanetOrMoon
          ? node
          : this.liveMeta?.dr_body_uuid
            ? this.byUuid.get(this.liveMeta.dr_body_uuid)
            : node?.parent_uuid
              ? this.byUuid.get(node.parent_uuid)
              : null;
      const bodyR = this._bodyRadiusM(bodyNode);
      const globeMpp = Math.max(2200, bodyR / 110);
      const fullZoomMpp = 195;
      if (effAlt != null && effAlt <= 180_000) {
        // Logarithmic curve from 180 km (full globe) down to 3 km (full local zoom)
        const t = Math.max(0, Math.min(1, Math.log(effAlt / 3000) / Math.log(180_000 / 3000)));
        const mpp = Math.exp(Math.log(fullZoomMpp) + (Math.log(globeMpp) - Math.log(fullZoomMpp)) * t);
        return { regime: "planet_descent", mpp, tilt: 0.54 + 0.08 * t };
      }
      return { regime: "planet_orbit", mpp: globeMpp, tilt: 0.62 };
    }

    // 6. Departed into space -> zoom out to wide space scale
    if (pos.departed) {
      return { regime: "space", mpp: Math.min(sysDefault, 5.5e7), tilt: 0.68 };
    }

    // 7. Orbital station (near a planet) vs Deep-space station (Lagrange / Belt / Gateway)
    if (node) {
      const parent = node.parent_uuid ? this.byUuid.get(node.parent_uuid) : null;
      if (parent && (parent.type === "Planet" || parent.type === "Moon")) {
        const bodyR = this._bodyRadiusM(parent);
        return { regime: "station_orbit", mpp: Math.max(1.2e6, bodyR / 80), tilt: 0.64 };
      }
      return { regime: "space", mpp: Math.min(sysDefault, 3.8e7), tilt: 0.68 };
    }

    return { regime: "space", mpp: sysDefault, tilt: 0.68 };
  }

  _applyFollowCamera(forceZoom = false) {
    const pos = this._getLiveShipWorldPos();
    if (!pos) {
      // Deep space with no nav fix -> zoom out cleanly to full star system overview
      if (forceZoom || this._autoZoomRegime !== "space") {
        this._autoZoomRegime = "space";
        this._manualZoomLocked = false;
        const mpp = SYSTEM_DEFAULT_SCALE[this.system] || 1.2e8;
        this.targetCam.cx = 0;
        this.targetCam.cy = 0;
        this.targetCam.cz = 0;
        this.targetCam.mpp = mpp;
      }
      return false;
    }

    this.targetCam.cx = pos.x;
    this.targetCam.cy = pos.y;
    this.targetCam.cz = pos.z;

    const auto = this._computeAutoZoom(pos);
    const regimeChanged = this._autoZoomRegime !== auto.regime;
    if (regimeChanged) {
      this._autoZoomRegime = auto.regime;
      // Entering a new flight regime (e.g. surface <-> planet orbit <-> QT <-> space) resumes auto-zoom!
      this._manualZoomLocked = false;
    }

    if (forceZoom || regimeChanged || !this._manualZoomLocked) {
      // Deadband avoids 60fps thrashing on tiny 0.1m telemetry jitter while staying responsive
      const ratio = Math.abs(Math.log(Math.max(3, auto.mpp) / Math.max(3, this.targetCam.mpp)));
      if (forceZoom || regimeChanged || ratio > 0.035) {
        this.targetCam.mpp = auto.mpp;
      }
      if ((forceZoom || regimeChanged) && this._drag === null) {
        this.targetCam.tilt = auto.tilt;
      }
    }
    if (forceZoom || regimeChanged) {
      this._needsImmediateRender = true;
    }
    return true;
  }

  setLayer(name, enabled) {
    this.layers[name] = enabled;
    this._needsImmediateRender = true;
  }

  setFollowShip(enabled) {
    const next = Boolean(enabled);
    const changed = this.followShip !== next;
    this.followShip = next;
    if (next) {
      this._manualZoomLocked = false;
      this._applyFollowCamera(true);
    }
    if (changed) {
      this.onFollowChange(this.followShip);
    }
  }

  /** Smoothly fly & zoom the Starmap camera to the player's current position (respawn, nav fix, follow). */
  focusLiveShip() {
    this._manualZoomLocked = false;
    return this._applyFollowCamera(true);
  }

  resetCamera({ keepFollow = false } = {}) {
    if (!keepFollow && this.followShip) {
      this.followShip = false;
      this.onFollowChange(false);
    }
    const mpp = SYSTEM_DEFAULT_SCALE[this.system] || 1.2e8;
    this.targetCam = { cx: 0, cy: 0, cz: 0, mpp, yaw: 0.24, tilt: 0.68 };
    this._needsImmediateRender = true;
  }

  focusTrack(track) {
    if (!track || !track.anchor_uuid || !track.points || track.points.length < 2) return;
    const anchor = this.byUuid.get(track.anchor_uuid);
    if (!anchor) return;
    if (this.followShip) {
      this.followShip = false;
      this.onFollowChange(false);
    }
    const body = track.body_uuid ? this.byUuid.get(track.body_uuid) : null;
    const tf = this._tangentFrame(anchor, body);

    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const pt of track.points) {
      const dx = pt.dx_m || 0;
      const dy = pt.dy_m || 0;
      if (dx < minX) minX = dx;
      if (dx > maxX) maxX = dx;
      if (dy < minY) minY = dy;
      if (dy > maxY) maxY = dy;
    }
    const midDx = (minX + maxX) * 0.5;
    const midDy = (minY + maxY) * 0.5;
    const spanM = Math.max(800, maxX - minX, maxY - minY);
    const centerWorld = this._localToWorld(tf, midDx, midDy, 0).surface;

    this.selectedUuid = track.anchor_uuid;
    this.targetCam.cx = centerWorld[0];
    this.targetCam.cy = centerWorld[1];
    this.targetCam.cz = centerWorld[2];
    this.targetCam.tilt = 0.52; // crisp 3D aviation oblique angle so altitude drop-stems stand out!
    this.targetCam.mpp = Math.max(4, spanM / 460);
    this._needsImmediateRender = true;
  }

  focusLocation(uuid, zoomFactor = null) {
    const loc = this.byUuid.get(uuid);
    if (!loc) return;
    if (this.followShip) {
      this.followShip = false;
      this.onFollowChange(false);
    }
    this.selectedUuid = uuid;
    this.targetCam.cx = loc.x;
    this.targetCam.cy = loc.y;
    this.targetCam.cz = loc.z;
    if (zoomFactor !== null) {
      this.targetCam.mpp = zoomFactor;
    } else if (loc.type === "Star") {
      this.targetCam.mpp = SYSTEM_DEFAULT_SCALE[this.system] || 1.2e8;
    } else if (loc.type === "Planet") {
      // Frame the planet as a generous ~260px diameter 3D holographic globe!
      this.targetCam.mpp = Math.max(4500, this._bodyRadiusM(loc) / 130);
    } else if (loc.type === "Moon") {
      this.targetCam.mpp = Math.max(1800, this._bodyRadiusM(loc) / 115);
    } else if (loc.type === "Outpost" || loc.type === "LandingZone" || loc.type === "PointOfInterest") {
      // Zoom right down to local aviation scale so surface tracks & settlements are crystal clear
      this.targetCam.mpp = 180;
    } else {
      this.targetCam.mpp = 4500;
    }
    this._needsImmediateRender = true;
    this.onSelect(loc, this.visitedMap.get(uuid) || null);
  }

  _resize() {
    const rect = this.canvas.parentElement.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.width = Math.max(300, rect.width);
    this.height = Math.max(200, rect.height);
    this.canvas.width = Math.round(this.width * dpr);
    this.canvas.height = Math.round(this.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  _bindEvents() {
    window.addEventListener("resize", () => this._resize());
    this.canvas.addEventListener("contextmenu", (e) => e.preventDefault());

    this.canvas.addEventListener("pointerdown", (e) => {
      this.canvas.setPointerCapture(e.pointerId);
      const isTilt = e.button === 2 || e.shiftKey;
      this._drag = { x: e.clientX, y: e.clientY, startX: e.clientX, startY: e.clientY, moved: false, isTilt };
    });

    this.canvas.addEventListener("pointermove", (e) => {
      const rect = this.canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;

      if (this._drag) {
        const dx = e.clientX - this._drag.x;
        const dy = e.clientY - this._drag.y;
        if (Math.hypot(e.clientX - this._drag.startX, e.clientY - this._drag.startY) > 6) {
          this._drag.moved = true;
          // Only disengage Follow when the user actually pans/drags the map (never on simple click or 3D tilt!)
          if (!this._drag.isTilt && this.followShip) {
            this.followShip = false;
            this.onFollowChange(false);
          }
        }
        this._drag.x = e.clientX;
        this._drag.y = e.clientY;

        if (this._drag.isTilt) {
          this.targetCam.yaw += dx * 0.0065;
          this.targetCam.tilt = Math.max(0.18, Math.min(1.0, this.targetCam.tilt + dy * 0.0045));
        } else if (this._drag.moved) {
          const cosY = Math.cos(this.cam.yaw);
          const sinY = Math.sin(this.cam.yaw);
          const worldDx = -dx * this.cam.mpp;
          const worldDy = (dy * this.cam.mpp) / Math.max(0.22, this.cam.tilt);
          this.targetCam.cx += worldDx * cosY - worldDy * sinY;
          this.targetCam.cy += worldDx * sinY + worldDy * cosY;
        }
        this._needsImmediateRender = true;
        return;
      }

      const hit = this._hitTest(mx, my);
      this.hoveredUuid = hit ? hit.loc.uuid : null;
      this.canvas.style.cursor = hit ? "pointer" : "grab";
    });

    this.canvas.addEventListener("pointerup", (e) => {
      const wasClick = this._drag && !this._drag.moved && e.button === 0;
      this._drag = null;
      if (wasClick) {
        const rect = this.canvas.getBoundingClientRect();
        const hit = this._hitTest(e.clientX - rect.left, e.clientY - rect.top);
        if (hit) {
          this.selectedUuid = hit.loc.uuid;
          this.onSelect(hit.loc, this.visitedMap.get(hit.loc.uuid) || null);
        }
      }
    });

    this.canvas.addEventListener("dblclick", (e) => {
      const rect = this.canvas.getBoundingClientRect();
      const hit = this._hitTest(e.clientX - rect.left, e.clientY - rect.top);
      if (hit) this.focusLocation(hit.loc.uuid);
    });

    this.canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const rect = this.canvas.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;

        const oldMpp = this.targetCam.mpp;
        const factor = e.deltaY > 0 ? 1.24 : 1 / 1.24;
        // Deep continuous zoom from 420 Mm/px all the way down to 3 m/px local aviation scale!
        const newMpp = Math.max(3, Math.min(4.2e8, oldMpp * factor));
        if (newMpp === oldMpp) return;

        // Keep the exact world point under the mouse cursor pinned as we zoom!
        const dxScreen = mx - this.width * 0.5;
        const dyScreen = this.height * 0.48 - my;
        const offCenter = Math.hypot(dxScreen, dyScreen) > 45;

        if (this.followShip) {
          if (e.deltaY < 0 && offCenter) {
            // Zooming IN toward an off-center point on the map: disengage Follow so we zoom right to the cursor
            this.followShip = false;
            this.onFollowChange(false);
          } else {
            // Respect manual wheel zoom within current flight regime; auto-zoom resumes on next regime change
            this._manualZoomLocked = true;
          }
        }

        if (!this.followShip) {
          const drx = dxScreen * (oldMpp - newMpp);
          const dry = (dyScreen * (oldMpp - newMpp)) / Math.max(0.22, this.targetCam.tilt);
          const cosY = Math.cos(this.targetCam.yaw);
          const sinY = Math.sin(this.targetCam.yaw);
          this.targetCam.cx += drx * cosY - dry * sinY;
          this.targetCam.cy += drx * sinY + dry * cosY;
        }

        this.targetCam.mpp = newMpp;
        this._needsImmediateRender = true;
      },
      { passive: false }
    );
  }

  _hitTest(mx, my) {
    let best = null;
    let bestDist = 24;
    for (const item of this.projected) {
      const d = Math.hypot(item.sx - mx, item.sy - my);
      const hitR = Math.max(18, Math.min(item.r || 12, 48));
      if (d < hitR && d < bestDist + hitR * 0.5) {
        bestDist = d;
        best = item;
      }
    }
    return best;
  }

  /** Transform world (x,y,z) relative to camera into camera-space (rx, ry, rz) + screen (sx, sy). */
  project(x, y, z) {
    const dx = x - this.cam.cx;
    const dy = y - this.cam.cy;
    const dz = z - this.cam.cz;

    const cosY = Math.cos(this.cam.yaw);
    const sinY = Math.sin(this.cam.yaw);
    const rx = dx * cosY + dy * sinY;
    const ry = -dx * sinY + dy * cosY;

    const sinT = Math.sqrt(Math.max(0.04, 1 - this.cam.tilt * this.cam.tilt));
    const sx = this.width * 0.5 + rx / this.cam.mpp;
    const sy = this.height * 0.48 - (ry * this.cam.tilt + dz * sinT) / this.cam.mpp;
    // View-depth along camera forward axis (positive = closer to viewer)
    const vz = -ry * sinT + dz * this.cam.tilt;
    return { sx, sy, vz };
  }

  /** Build a local tangent frame (up, east, north) on a planet sphere at an anchor outpost. */
  _tangentFrame(anchor, body) {
    if (!body || anchor.uuid === body.uuid) {
      return {
        center: [anchor.x, anchor.y, anchor.z],
        radius: 0,
        up: [0, 0, 1],
        east: [1, 0, 0],
        north: [0, 1, 0],
      };
    }
    const vx = anchor.x - body.x;
    const vy = anchor.y - body.y;
    const vz = anchor.z - body.z;
    const dist = Math.hypot(vx, vy, vz);
    const radius = dist > 50_000 ? dist : this._bodyRadiusM(body);
    const up = dist > 10 ? [vx / dist, vy / dist, vz / dist] : [0, 0, 1];
    const ref = Math.abs(up[2]) > 0.92 ? [1, 0, 0] : [0, 0, 1];
    const east = norm3(...cross3(ref, up));
    const north = norm3(...cross3(up, east));
    return { center: [body.x, body.y, body.z], radius, up, east, north };
  }

  /** Map local (dx_m east, dy_m north, alt_m radial) onto the 3D planet sphere surface & airspace. */
  _localToWorld(frame, dx, dy, altM = 0) {
    if (frame.radius <= 0) {
      return {
        surface: [frame.center[0] + dx, frame.center[1] + dy, frame.center[2]],
        air: [frame.center[0] + dx, frame.center[1] + dy, frame.center[2] + altM],
      };
    }
    const R = frame.radius;
    const tx = frame.up[0] * R + frame.east[0] * dx + frame.north[0] * dy;
    const ty = frame.up[1] * R + frame.east[1] * dx + frame.north[1] * dy;
    const tz = frame.up[2] * R + frame.east[2] * dx + frame.north[2] * dy;
    const [nx, ny, nz] = norm3(tx, ty, tz);
    // Gentle visual altitude boost so climb/descent ribbons & drop-stems read crisply in 3D
    const altBoost = Math.max(0.65, Math.min(18.0, this.cam.mpp / 45));
    const rAir = R + Math.max(0, altM) * altBoost;
    return {
      surface: [frame.center[0] + nx * R, frame.center[1] + ny * R, frame.center[2] + nz * R],
      air: [frame.center[0] + nx * rAir, frame.center[1] + ny * rAir, frame.center[2] + nz * rAir],
    };
  }

  _getLiveShipWorldPos() {
    if (!this.liveMeta) return null;
    const fix = this.liveMeta.position_fix || "exact";

    // True deep space (bed-logged / system-only hierarchy with no anchor) — NEVER draw in the sun!
    if (fix === "deep_space") return null;

    // 1. Orbital Marker Quantum Jump (e.g. Hurston -> OM-1 around planet)
    if (this.liveMeta.qt_active && this.liveMeta.qt_dest_om && this.liveMeta.qt_dest_body_uuid) {
      const body = this.byUuid.get(this.liveMeta.qt_dest_body_uuid);
      const destPos = this._omWorldPos(body, this.liveMeta.qt_dest_om);
      if (body && destPos) {
        let originPos = this.liveMeta.qt_origin_om
          ? this._omWorldPos(body, this.liveMeta.qt_origin_om)
          : null;
        if (!originPos && this.liveMeta.qt_origin_uuid) {
          const origNode = this.byUuid.get(this.liveMeta.qt_origin_uuid);
          if (origNode && origNode.type !== "Star") originPos = origNode;
        }
        if (!originPos) originPos = body;
        const p = Math.max(0, Math.min(1, this.liveMeta.qt_progress ?? 0));
        return {
          x: originPos.x + (destPos.x - originPos.x) * p,
          y: originPos.y + (destPos.y - originPos.y) * p,
          z: originPos.z + (destPos.z - originPos.z) * p,
          inQt: true,
          orbitalQt: true,
          inboundUnknownOrigin: false,
          onSurface: false,
          origin: originPos,
          dest: destPos,
          body,
          remainingM: this.liveMeta.qt_remaining_m,
        };
      }
    }

    // 2. Standard inter-body Quantum Jump (supports originating from an Orbital Marker OR a mid-QT Dog-Leg waypoint!)
    if (this.liveMeta.qt_active && this.liveMeta.qt_dest_uuid) {
      const b = this.byUuid.get(this.liveMeta.qt_dest_uuid);
      if (b) {
        let a = null;
        if (this.liveMeta.qt_origin_om && this.liveMeta.qt_origin_body_uuid) {
          const oBody = this.byUuid.get(this.liveMeta.qt_origin_body_uuid);
          a = this._omWorldPos(oBody, this.liveMeta.qt_origin_om);
        }
        if (!a && Array.isArray(this.liveMeta.qt_origin_xyz) && this.liveMeta.qt_origin_xyz.length === 3) {
          a = {
            x: this.liveMeta.qt_origin_xyz[0],
            y: this.liveMeta.qt_origin_xyz[1],
            z: this.liveMeta.qt_origin_xyz[2],
          };
        }
        if (!a && this.liveMeta.qt_origin_uuid) {
          const cand = this.byUuid.get(this.liveMeta.qt_origin_uuid);
          if (cand && cand.type !== "Star") a = cand;
        }
        if (a) {
          const p = Math.max(0, Math.min(1, this.liveMeta.qt_progress ?? 0));
          return {
            x: a.x + (b.x - a.x) * p,
            y: a.y + (b.y - a.y) * p,
            z: a.z + (b.z - a.z) * p,
            inQt: true,
            inboundUnknownOrigin: false,
            onSurface: false,
            origin: a,
            dest: b,
            remainingM: this.liveMeta.qt_remaining_m,
          };
        }
        // Started mid-QT without a known origin: place ship at exact remaining_distance_m closing on dest
        const rem = Math.max(100_000, Math.min(4.5e10, this.liveMeta.qt_remaining_m || 2e9));
        // Project inbound vector opposite ship heading (or outward from dest if heading unavailable)
        const hdgRad = (((this.liveFrame?.vehicle?.heading ?? 45) + 180) * Math.PI) / 180;
        let dx = Math.sin(hdgRad);
        let dy = Math.cos(hdgRad);
        let px = b.x + dx * rem;
        let py = b.y + dy * rem;
        // Ensure projected point never accidentally lands inside the star corona
        if (Math.hypot(px, py) < 2.2e9) {
          dx = -dx;
          dy = -dy;
          px = b.x + dx * rem;
          py = b.y + dy * rem;
        }
        return {
          x: px,
          y: py,
          z: b.z,
          inQt: true,
          inboundUnknownOrigin: true,
          onSurface: false,
          origin: null,
          dest: b,
          remainingM: rem,
        };
      }
    }

    // 2b. Quantum Jump toward a dynamic/unknown marker (mission beacon, party member, etc.):
    // Project outward from origin along heading by traveled distance so we STILL show active QT travel!
    if (this.liveMeta.qt_active && !this.liveMeta.qt_dest_uuid && !this.liveMeta.qt_dest_om) {
      let origin = null;
      if (Array.isArray(this.liveMeta.qt_origin_xyz) && this.liveMeta.qt_origin_xyz.length === 3) {
        origin = { x: this.liveMeta.qt_origin_xyz[0], y: this.liveMeta.qt_origin_xyz[1], z: this.liveMeta.qt_origin_xyz[2] };
      } else if (this.liveMeta.qt_origin_uuid) {
        const cand = this.byUuid.get(this.liveMeta.qt_origin_uuid);
        if (cand && cand.type !== "Star") origin = cand;
      }
      if (origin) {
        const traveled = Math.max(0, Math.min(4.5e10, this.liveMeta.qt_traveled_m || 0));
        const hdgRad = ((this.liveFrame?.vehicle?.heading ?? 0) * Math.PI) / 180;
        const px = origin.x + Math.sin(hdgRad) * traveled;
        const py = origin.y + Math.cos(hdgRad) * traveled;
        return {
          x: px,
          y: py,
          z: origin.z,
          inQt: true,
          unknownDestQt: true,
          onSurface: false,
          origin,
          dest: null,
          remainingM: this.liveMeta.qt_remaining_m,
          destName: this.liveMeta.qt_dest_name || "QT Target",
        };
      }
    }

    // 3. Holding at an Orbital Marker (OM-1..OM-6) after jumping around a planet
    if (fix === "orbital_marker" && this.liveMeta.om_label && this.liveMeta.om_body_uuid) {
      const body = this.byUuid.get(this.liveMeta.om_body_uuid);
      const omPos = this._omWorldPos(body, this.liveMeta.om_label);
      if (body && omPos) {
        return {
          x: omPos.x,
          y: omPos.y,
          z: omPos.z,
          inQt: false,
          onSurface: false,
          atOrbitalMarker: true,
          omLabel: this.liveMeta.om_label,
          body,
          node: body,
        };
      }
    }

    // 3b. Holding at a mid-QT Dog-Leg drop-out waypoint in deep space
    if (fix === "deep_space_waypoint" && Array.isArray(this.liveMeta.waypoint_xyz) && this.liveMeta.waypoint_xyz.length === 3) {
      return {
        x: this.liveMeta.waypoint_xyz[0],
        y: this.liveMeta.waypoint_xyz[1],
        z: this.liveMeta.waypoint_xyz[2],
        inQt: false,
        onSurface: false,
        atWaypoint: true,
        waypointLabel: this.liveMeta.location_name || "DOG-LEG WAYPOINT",
      };
    }

    // If flying around a planet/outpost, place the live ship at its real dead-reckoned 3D track tip!
    if (this.liveMeta.dr_anchor_uuid) {
      const anchor = this.byUuid.get(this.liveMeta.dr_anchor_uuid);
      const body = this.liveMeta.dr_body_uuid ? this.byUuid.get(this.liveMeta.dr_body_uuid) : null;
      if (anchor && anchor.type !== "Star") {
        const tf = this._tangentFrame(anchor, body);
        const ragl = this.liveFrame?.vehicle?.radar_altitude ?? 0;
        const pos = this._localToWorld(tf, this.liveMeta.dr_dx_m || 0, this.liveMeta.dr_dy_m || 0, ragl);
        return {
          x: pos.air[0],
          y: pos.air[1],
          z: pos.air[2],
          inQt: false,
          onSurface: true,
          heading: this.liveFrame?.vehicle?.heading ?? 0,
          node: anchor,
        };
      }
    }

    if (this.liveMeta.location_uuid) {
      const node = this.byUuid.get(this.liveMeta.location_uuid);
      if (node && node.type !== "Star") {
        return {
          x: node.x,
          y: node.y,
          z: node.z,
          inQt: false,
          onSurface: false,
          approxRegion: fix === "jurisdiction_region",
          departed: fix === "departed",
          node,
        };
      }
    }
    return null;
  }

  _loop(timeMs) {
    this._raf = null;
    // Pause all 2D/3D canvas rendering when hidden behind fullscreen game or on another tab
    if (document.hidden || !this._active) {
      return;
    }

    const k = 0.14;
    const dcx = this.targetCam.cx - this.cam.cx;
    const dcy = this.targetCam.cy - this.cam.cy;
    const dcz = this.targetCam.cz - this.cam.cz;
    const logMpp = Math.log(Math.max(3, this.cam.mpp));
    const logTarget = Math.log(Math.max(3, this.targetCam.mpp));
    const dLogMpp = logTarget - logMpp;
    const dyaw = this.targetCam.yaw - this.cam.yaw;
    const dtilt = this.targetCam.tilt - this.cam.tilt;

    this.cam.cx += dcx * k;
    this.cam.cy += dcy * k;
    this.cam.cz += dcz * k;
    // Logarithmic zoom lerp: smooth cinematic speed both diving into planets AND pulling back to space!
    this.cam.mpp = Math.exp(logMpp + dLogMpp * 0.12);
    this.cam.yaw += dyaw * k;
    this.cam.tilt += dtilt * k;

    const camMoving =
      this._drag !== null ||
      Math.abs(dLogMpp) > 0.002 ||
      Math.abs(dyaw) > 0.0005 ||
      Math.abs(dtilt) > 0.0005 ||
      Math.hypot(dcx, dcy, dcz) > Math.max(5.0, this.cam.mpp * 0.15);

    // Full 60fps while dragging/zooming; throttle to ~12fps when settled on a second monitor
    const minIntervalMs = camMoving ? 0 : 80;
    if (this._needsImmediateRender || timeMs - this._lastRenderMs >= minIntervalMs) {
      this._needsImmediateRender = false;
      this._lastRenderMs = timeMs;
      this._render(timeMs);
    }

    this._raf = requestAnimationFrame((t) => this._loop(t));
  }

  _render(timeMs) {
    const ctx = this.ctx;
    const w = this.width;
    const h = this.height;
    ctx.clearRect(0, 0, w, h);

    // 1. Subtle holographic cosmic haze (skip offscreen 80M-px gradients when zoomed onto a planet!)
    const orig = this.project(0, 0, 0);
    if (this.cam.mpp > 1e6 && Math.abs(orig.sx) < w * 3 && Math.abs(orig.sy) < h * 3) {
      const nebulaR = Math.max(w, h) * 0.55;
      const neb = ctx.createRadialGradient(orig.sx, orig.sy, 10, orig.sx, orig.sy, nebulaR);
      if (this.system === "pyro") {
        neb.addColorStop(0, "rgba(232, 106, 59, 0.10)");
        neb.addColorStop(0.45, "rgba(120, 48, 36, 0.04)");
        neb.addColorStop(1, "rgba(4, 9, 17, 0)");
      } else {
        neb.addColorStop(0, "rgba(82, 200, 255, 0.08)");
        neb.addColorStop(0.45, "rgba(32, 92, 145, 0.04)");
        neb.addColorStop(1, "rgba(4, 9, 17, 0)");
      }
      ctx.fillStyle = neb;
      ctx.fillRect(0, 0, w, h);
    }

    // 2. Parallax deep starfield (fast fillRect — 20x faster than 240 separate arc paths)
    for (const st of this.bgStars) {
      const px = ((st.x * w - this.cam.yaw * 55) % w + w) % w;
      const py = st.y * h;
      ctx.fillStyle = `${st.tint}${st.a})`;
      const sz = st.r * 1.6;
      ctx.fillRect(px, py, sz, sz);
    }

    // 3. Range rings & asteroid belts at system zoom
    if (this.layers.orbits && this.cam.mpp > 1.5e7) {
      this._drawRangeRings(ctx);
      this._drawAsteroidBelts(ctx);
    }

    // 4. Orbital paths (skip when zoomed onto planetary surface to avoid massive offscreen arcs)
    if (this.layers.orbits && this.cam.mpp > 2e4) {
      this._drawOrbits(ctx);
    }

    // 5. Golden Quantum Jump Arcs (skip at local planetary surface zoom to avoid 100M-px Bezier tessellation!)
    if (this.layers.trails && this.cam.mpp > 5e4) {
      this._drawQuantumArcs(ctx, timeMs);
    }

    // 6. Celestial bodies (draw giant zoomed-in planets FIRST as background globes, then surface POIs on top!)
    this.projected = [];
    this._labelBoxes = [];
    const mpp = this.cam.mpp;
    const visible = [];
    const starUuid = this._starNode ? this._starNode.uuid : null;

    for (const loc of this.locations) {
      const t = loc.type;
      const isVisited = this.visitedMap.has(loc.uuid);
      const isSelected = loc.uuid === this.selectedUuid;
      const isDeepSpaceHub = !loc.parent_uuid || loc.parent_uuid === starUuid;

      if (t === "Star" || t === "Planet") {
        visible.push(loc);
      } else if (t === "Anomaly") {
        if (loc.name.toLowerCase().includes("wreck") && mpp > 2e6 && !isSelected) continue;
        visible.push(loc);
      } else if (t === "Moon") {
        if (mpp < 3.5e7 || isVisited || isSelected) visible.push(loc);
      } else if (t === "Manmade" || t === "Manmade_VisibleOnInteraction") {
        if (loc.hidden && !isVisited && !isSelected) continue;
        if (loc.name.startsWith("Comm Array ") && mpp > 5e5 && !isSelected) continue;
        if (
          (this.layers.pois && isDeepSpaceHub) ||
          loc.name.includes("Gateway") ||
          loc.name === "Levski" ||
          mpp < 1.8e7 ||
          isVisited ||
          isSelected
        ) {
          visible.push(loc);
        }
      } else if (t === "LandingZone") {
        if (loc.hidden && !isVisited && !isSelected) continue;
        if (mpp < 1.8e7 || isVisited || isSelected) visible.push(loc);
      } else if (this.layers.pois && (t === "Outpost" || t === "PointOfInterest")) {
        if (loc.hidden && !isVisited && !isSelected) continue;
        const isUexHighlight = (loc.data_source || "").startsWith("uex");
        if (mpp < 3.5e5 || (isUexHighlight && mpp < 3.5e6) || (isVisited && mpp < 8e6) || isSelected) {
          visible.push(loc);
        }
      }
    }

    // Draw zoomed-in planet/moon 3D globes FIRST so outposts & aviation flight tracks sit cleanly ON TOP!
    const globes = visible.filter((l) => l.type === "Planet" || l.type === "Moon");
    const nonGlobes = visible.filter((l) => l.type !== "Planet" && l.type !== "Moon");

    for (const loc of globes) {
      const p = this.project(loc.x, loc.y, loc.z);
      const r = this._computeBodyPxRadius(loc);
      if (p.sx < -r - 120 || p.sx > w + r + 120 || p.sy < -r - 120 || p.sy > h + r + 120) continue;
      this._drawBody(ctx, loc, p, r, timeMs);
      // Only make the planet clickable if we aren't zoomed inside its surface (< 180px radius)
      if (r < 220) this.projected.push({ loc, sx: p.sx, sy: p.sy, r });
    }

    // 7. 3D Aviation Telemetry Flight Lines (drawn right over the zoomed-in planet globe!)
    if (this.layers.trails && this.cam.mpp < 8e5) {
      this._drawAviationTracks(ctx);
    }

    // 8. Draw Stars, Jump Points, Stations, Landing Zones, and Surface Outposts on top
    const priorityOf = (loc) => {
      if (loc.uuid === this.selectedUuid || loc.uuid === this.hoveredUuid) return 0;
      if (loc.name === "Levski") return 2;
      return {
        Star: 1,
        Anomaly: 3,
        LandingZone: 4,
        Manmade: 5,
        Manmade_VisibleOnInteraction: 6,
        Outpost: 6,
      }[loc.type] ?? 7;
    };
    nonGlobes.sort((a, b) => priorityOf(a) - priorityOf(b));

    for (const loc of nonGlobes) {
      const p = this.project(loc.x, loc.y, loc.z);
      if (p.sx < -80 || p.sx > w + 80 || p.sy < -80 || p.sy > h + 80) continue;
      const r = this._computeBodyPxRadius(loc);
      this._drawBody(ctx, loc, p, r, timeMs);
      this.projected.push({ loc, sx: p.sx, sy: p.sy, r });
    }

    // 9. Live Craft Chevron & Heading Vector
    this._drawLiveShip(ctx, timeMs);

    if (!this._lastScalePush || timeMs - this._lastScalePush > 140) {
      this._lastScalePush = timeMs;
      this.onScaleChange(`${formatDistance(this.cam.mpp * 100)} / 100PX`);
    }
  }

  _computeBodyPxRadius(loc) {
    const t = loc.type;
    if (t === "Star") return 11;
    if (t === "Planet") {
      const truePx = this._bodyRadiusM(loc) / this.cam.mpp;
      return Math.max(6.5, truePx);
    }
    if (t === "Moon") {
      const truePx = this._bodyRadiusM(loc) / this.cam.mpp;
      return Math.max(3.6, truePx);
    }
    if (t === "Anomaly") return 5.5;
    if (t === "LandingZone" || t === "Manmade" || t === "Manmade_VisibleOnInteraction") {
      return loc.name === "Levski" ? 4.8 : t === "Manmade" ? 3.5 : 2.8;
    }
    return loc.data_source === "uex-ptu" ? 3.4 : 2.6;
  }

  /** Draw 3D holographic planet globe with latitude/longitude wireframe graticule & Orbital Markers. */
  _drawHolographicGlobe(ctx, loc, p, r) {
    const color = loc.color || "#7DA3B8";
    const R = this._bodyRadiusM(loc);

    // Fast path when zoomed onto the planetary surface (r > 1200 px):
    // NEVER rasterize giant r-pixel radial gradients or ctx.clip() circular masks (chokes Chromium Skia!).
    if (r > 1200) {
      const w = this.width;
      const h = this.height;
      ctx.fillStyle = "rgba(7, 17, 29, 0.84)";
      ctx.fillRect(0, 0, w, h);

      // Lightweight viewport-local tactical surface grid (< 0.05 ms!)
      const gridPx = Math.max(48, Math.min(110, 80));
      const offX = ((-this.cam.cx / this.cam.mpp) % gridPx + gridPx) % gridPx;
      const offY = ((this.cam.cy / this.cam.mpp) % gridPx + gridPx) % gridPx;
      ctx.strokeStyle = "rgba(82, 200, 255, 0.065)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = offX; x < w; x += gridPx) {
        ctx.moveTo(x, 0);
        ctx.lineTo(x, h);
      }
      for (let y = offY; y < h; y += gridPx) {
        ctx.moveTo(0, y);
        ctx.lineTo(w, y);
      }
      ctx.stroke();
      return;
    }

    // Outer atmospheric rim halo (skip when planet disc is very large)
    if (r <= 650) {
      const rim = ctx.createRadialGradient(p.sx, p.sy, r * 0.88, p.sx, p.sy, r * 1.16);
      rim.addColorStop(0, "rgba(82, 200, 255, 0.24)");
      rim.addColorStop(0.55, "rgba(82, 200, 255, 0.08)");
      rim.addColorStop(1, "rgba(82, 200, 255, 0)");
      ctx.fillStyle = rim;
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, r * 1.16, 0, Math.PI * 2);
      ctx.fill();
    }

    // Base lit planetary sphere — deep dark holographic ocean/slate so bright flight lines & HUD pop cleanly
    const lit = ctx.createRadialGradient(p.sx - r * 0.34, p.sy - r * 0.34, r * 0.08, p.sx, p.sy, r);
    lit.addColorStop(0, r > 450 ? "rgba(18, 34, 52, 0.94)" : "rgba(185, 215, 238, 0.22)");
    lit.addColorStop(0.38, r > 450 ? "rgba(11, 24, 38, 0.95)" : `${color}34`);
    lit.addColorStop(0.8, "rgba(7, 17, 29, 0.96)");
    lit.addColorStop(1, "rgba(4, 10, 18, 0.98)");
    ctx.beginPath();
    ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
    ctx.fillStyle = lit;
    ctx.fill();

    // Project front-hemisphere 3D latitude/longitude graticule lines (no expensive ctx.clip() needed!)
    ctx.lineWidth = 1;
    const latStep = r > 220 ? 20 : 30;
    for (let latDeg = -60; latDeg <= 60; latDeg += latStep) {
      const phi = (latDeg * Math.PI) / 180;
      const cosP = Math.cos(phi);
      const sinP = Math.sin(phi);
      ctx.beginPath();
      let penDown = false;
      for (let lonDeg = 0; lonDeg <= 360; lonDeg += 12) {
        const th = (lonDeg * Math.PI) / 180;
        const wx = loc.x + R * cosP * Math.cos(th);
        const wy = loc.y + R * cosP * Math.sin(th);
        const wz = loc.z + R * sinP;
        const pt = this.project(wx, wy, wz);
        if (pt.vz >= p.vz) {
          if (!penDown) {
            ctx.moveTo(pt.sx, pt.sy);
            penDown = true;
          } else {
            ctx.lineTo(pt.sx, pt.sy);
          }
        } else {
          penDown = false;
        }
      }
      ctx.strokeStyle = latDeg === 0 ? "rgba(82, 200, 255, 0.30)" : "rgba(82, 200, 255, 0.13)";
      ctx.stroke();
    }

    const lonStep = r > 220 ? 20 : 30;
    ctx.strokeStyle = "rgba(82, 200, 255, 0.12)";
    ctx.beginPath();
    for (let lonDeg = 0; lonDeg < 180; lonDeg += lonStep) {
      const th = (lonDeg * Math.PI) / 180;
      const cosT = Math.cos(th);
      const sinT = Math.sin(th);
      let penDown = false;
      for (let latDeg = -90; latDeg <= 270; latDeg += 12) {
        const phi = (latDeg * Math.PI) / 180;
        const cosP = Math.cos(phi);
        const sinP = Math.sin(phi);
        const wx = loc.x + R * cosP * cosT;
        const wy = loc.y + R * cosP * sinT;
        const wz = loc.z + R * sinP;
        const pt = this.project(wx, wy, wz);
        if (pt.vz >= p.vz) {
          if (!penDown) {
            ctx.moveTo(pt.sx, pt.sy);
            penDown = true;
          } else {
            ctx.lineTo(pt.sx, pt.sy);
          }
        } else {
          penDown = false;
        }
      }
    }
    ctx.stroke();

    // Crisp outer holographic horizon ring
    ctx.beginPath();
    ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(82, 200, 255, 0.42)";
    ctx.lineWidth = 1.4;
    ctx.stroke();

    // Orbital Markers (OM-1..OM-6) at planetary orbit zoom
    if (r >= 55 && r <= 340) {
      const omR = R * 1.42;
      const oms = [
        ["OM-1", 0, 0, omR],
        ["OM-2", 0, 0, -omR],
        ["OM-3", 0, omR, 0],
        ["OM-4", 0, -omR, 0],
        ["OM-5", omR, 0, 0],
        ["OM-6", -omR, 0, 0],
      ];
      ctx.font = '400 9px "IBM Plex Mono", monospace';
      for (const [label, dx, dy, dz] of oms) {
        const op = this.project(loc.x + dx, loc.y + dy, loc.z + dz);
        ctx.strokeStyle = "rgba(82, 200, 255, 0.45)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(op.sx - 3, op.sy); ctx.lineTo(op.sx + 3, op.sy);
        ctx.moveTo(op.sx, op.sy - 3); ctx.lineTo(op.sx, op.sy + 3);
        ctx.stroke();
        ctx.fillStyle = "rgba(130, 196, 238, 0.55)";
        ctx.fillText(label, op.sx + 5, op.sy + 3);
      }
    }
  }

  /** Draw ForeFlight/Tacview-style 3D aviation flight path lines on/above planets. */
  _drawAviationTracks(ctx) {
    // Combine saved session tracks + live active track into one list
    const allTracks = [];
    for (const tr of this.tracks) {
      if ((tr.system_name || "").toLowerCase() !== this.system) continue;
      if (tr.points && tr.points.length >= 2) allTracks.push({ ...tr, isLive: false });
    }
    if (
      this.liveMeta?.dr_anchor_uuid &&
      this.liveMeta?.live_track &&
      this.liveMeta.live_track.length >= 2 &&
      (this.liveMeta.system || "").toLowerCase() === this.system
    ) {
      allTracks.push({
        anchor_uuid: this.liveMeta.dr_anchor_uuid,
        body_uuid: this.liveMeta.dr_body_uuid,
        points: this.liveMeta.live_track,
        isLive: true,
      });
    }

    for (const tr of allTracks) {
      const anchor = this.byUuid.get(tr.anchor_uuid);
      if (!anchor) continue;
      const ap = this.project(anchor.x, anchor.y, anchor.z);
      if (ap.sx < -this.width * 2 || ap.sx > this.width * 3 || ap.sy < -this.height * 2 || ap.sy > this.height * 3) {
        continue;
      }
      const body = tr.body_uuid ? this.byUuid.get(tr.body_uuid) : null;
      const tf = this._tangentFrame(anchor, body);

      const projectedPts = tr.points.map((pt) => {
        const wPos = this._localToWorld(tf, pt.dx_m || 0, pt.dy_m || 0, pt.ragl ?? 0);
        return {
          ...pt,
          surf: this.project(wPos.surface[0], wPos.surface[1], wPos.surface[2]),
          air: this.project(wPos.air[0], wPos.air[1], wPos.air[2]),
        };
      });

      // 0. Subtle local aviation range rings around anchor when zoomed to local flight scale
      if (this.cam.mpp < 120) {
        ctx.save();
        ctx.strokeStyle = "rgba(82, 200, 255, 0.10)";
        ctx.setLineDash([2, 6]);
        ctx.lineWidth = 1;
        ctx.font = '400 9px "IBM Plex Mono", monospace';
        for (const km of [2, 5, 10]) {
          const radM = km * 1000;
          if (radM / this.cam.mpp < 28 || radM / this.cam.mpp > 900) continue;
          ctx.beginPath();
          for (let a = 0; a <= 48; a++) {
            const ang = (a / 48) * Math.PI * 2;
            const wp = this._localToWorld(tf, Math.cos(ang) * radM, Math.sin(ang) * radM, 0).surface;
            const sp = this.project(wp[0], wp[1], wp[2]);
            if (a === 0) ctx.moveTo(sp.sx, sp.sy);
            else ctx.lineTo(sp.sx, sp.sy);
          }
          ctx.stroke();
          const lwp = this._localToWorld(tf, radM, 0, 0).surface;
          const lsp = this.project(lwp[0], lwp[1], lwp[2]);
          ctx.fillStyle = "rgba(130, 196, 240, 0.38)";
          ctx.fillText(`${km} KM`, lsp.sx + 5, lsp.sy + 3);
        }
        ctx.restore();
      }

      // 1. Ground-track shadow polyline directly on planet surface
      ctx.save();
      ctx.beginPath();
      projectedPts.forEach((p, i) => {
        if (i === 0) ctx.moveTo(p.surf.sx, p.surf.sy);
        else ctx.lineTo(p.surf.sx, p.surf.sy);
      });
      ctx.strokeStyle = "rgba(130, 196, 240, 0.38)";
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1.3;
      ctx.stroke();
      ctx.setLineDash([]);

      // 2. Vertical altitude drop-stems (Tacview curtain posts) batched in one path
      ctx.strokeStyle = "rgba(82, 200, 255, 0.30)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let i = 0; i < projectedPts.length; i += 3) {
        const p = projectedPts[i];
        if (Math.hypot(p.air.sx - p.surf.sx, p.air.sy - p.surf.sy) > 3) {
          ctx.moveTo(p.surf.sx, p.surf.sy);
          ctx.lineTo(p.air.sx, p.air.sy);
        }
      }
      ctx.stroke();

      // 3. Altitude-colored 3D flight path segments (glow + crisp core line)
      for (let i = 1; i < projectedPts.length; i++) {
        const a = projectedPts[i - 1];
        const b = projectedPts[i];
        const col = altColor(b.ragl);

        // Outer subtle glow
        ctx.beginPath();
        ctx.moveTo(a.air.sx, a.air.sy);
        ctx.lineTo(b.air.sx, b.air.sy);
        ctx.strokeStyle = col + "38";
        ctx.lineWidth = tr.isLive ? 6 : 4;
        ctx.stroke();

        // Crisp aviation flight line
        ctx.beginPath();
        ctx.moveTo(a.air.sx, a.air.sy);
        ctx.lineTo(b.air.sx, b.air.sy);
        ctx.strokeStyle = col;
        ctx.lineWidth = tr.isLive ? 2.4 : 1.8;
        ctx.stroke();

        // Directional chevron every 12 points
        if (i % 12 === 0) {
          const dx = b.air.sx - a.air.sx;
          const dy = b.air.sy - a.air.sy;
          if (Math.hypot(dx, dy) > 4) {
            const ang = Math.atan2(dy, dx);
            ctx.save();
            ctx.translate(b.air.sx, b.air.sy);
            ctx.rotate(ang);
            ctx.strokeStyle = "#ECF4FA";
            ctx.lineWidth = 1.4;
            ctx.beginPath();
            ctx.moveTo(-4, -3);
            ctx.lineTo(1, 0);
            ctx.lineTo(-4, 3);
            ctx.stroke();
            ctx.restore();
          }
        }
      }

      // 4. Takeoff / Track Start & End markers (plus live altitude tags along peak points)
      const startP = projectedPts[0];
      const endP = projectedPts[projectedPts.length - 1];
      ctx.fillStyle = "#4DE0A5";
      ctx.beginPath();
      ctx.arc(startP.air.sx, startP.air.sy, 4.2, 0, Math.PI * 2);
      ctx.fill();
      if (this.cam.mpp < 4500) {
        ctx.font = '600 10px "IBM Plex Mono", monospace';
        ctx.fillStyle = "#4DE0A5";
        ctx.fillText(`START · ${Math.round(startP.ragl || 0)}m`, startP.air.sx + 8, startP.air.sy - 4);
      }

      // Label highest altitude waypoint along the track when zoomed close
      if (this.cam.mpp < 120) {
        let peak = projectedPts[0];
        for (const p of projectedPts) {
          if ((p.ragl || 0) > (peak.ragl || 0)) peak = p;
        }
        if (peak !== startP && peak !== endP && (peak.ragl || 0) > 300) {
          ctx.fillStyle = "#52C8FF";
          ctx.beginPath();
          ctx.arc(peak.air.sx, peak.air.sy, 3.2, 0, Math.PI * 2);
          ctx.fill();
          ctx.font = '500 9.5px "IBM Plex Mono", monospace';
          ctx.fillText(`ALT ${Math.round(peak.ragl)}m · ${Math.round(peak.spd || 0)} m/s`, peak.air.sx + 7, peak.air.sy - 4);
        }
      }

      if (!tr.isLive) {
        ctx.strokeStyle = "#F4B860";
        ctx.lineWidth = 1.8;
        ctx.beginPath();
        ctx.arc(endP.air.sx, endP.air.sy, 5.0, 0, Math.PI * 2);
        ctx.stroke();
        if (this.cam.mpp < 4500) {
          ctx.font = '600 10px "IBM Plex Mono", monospace';
          ctx.fillStyle = "#F4B860";
          ctx.fillText("LDG", endP.air.sx + 9, endP.air.sy + 4);
        }
      }

      ctx.restore();
    }
  }

  _drawRangeRings(ctx) {
    ctx.save();
    ctx.setLineDash([2, 6]);
    ctx.font = '400 9.5px "IBM Plex Mono", monospace';
    for (const gm of [10, 20, 30, 40, 50]) {
      const radius = gm * 1e9;
      if (radius / this.cam.mpp < 45) continue;
      ctx.beginPath();
      for (let i = 0; i <= 72; i++) {
        const ang = (i / 72) * Math.PI * 2;
        const pt = this.project(Math.cos(ang) * radius, Math.sin(ang) * radius, 0);
        if (i === 0) ctx.moveTo(pt.sx, pt.sy);
        else ctx.lineTo(pt.sx, pt.sy);
      }
      ctx.strokeStyle = "rgba(82, 200, 255, 0.065)";
      ctx.lineWidth = 1;
      ctx.stroke();

      const lblPt = this.project(0, radius, 0);
      ctx.fillStyle = "rgba(126, 172, 210, 0.28)";
      ctx.fillText(`${gm} GM`, lblPt.sx + 5, lblPt.sy - 3);
    }
    ctx.restore();
  }

  _drawAsteroidBelts(ctx) {
    const belts = SYSTEM_BELTS[this.system] || [];
    if (!belts.length) return;
    ctx.save();
    for (const belt of belts) {
      const pxRadius = belt.radius / this.cam.mpp;
      if (pxRadius < 35) continue;
      const dots = Math.min(220, Math.max(72, Math.round(pxRadius * 0.9)));
      ctx.fillStyle = belt.color;
      for (let i = 0; i < dots; i++) {
        const ang = (i / dots) * Math.PI * 2;
        const jitter = (((i * 37) % 19) / 19 - 0.5) * belt.width;
        const r = belt.radius + jitter;
        const pt = this.project(Math.cos(ang) * r, Math.sin(ang) * r, (((i * 13) % 7) - 3) * 2e7);
        ctx.fillRect(pt.sx, pt.sy, 1.5, 1.5);
      }
      const lpt = this.project(belt.radius * 0.72, -belt.radius * 0.72, 0);
      ctx.font = '400 9.5px "IBM Plex Mono", monospace';
      ctx.fillStyle = "rgba(141, 178, 210, 0.42)";
      ctx.fillText(belt.name.toUpperCase(), lpt.sx + 6, lpt.sy);
    }
    ctx.restore();
  }

  _drawOrbits(ctx) {
    const mpp = this.cam.mpp;
    for (const loc of this._orbitBodies) {
      if (loc.type === "Moon" && mpp >= 1.2e7) continue;
      const parent = loc.parent_uuid ? this.byUuid.get(loc.parent_uuid) : null;
      const px = parent ? parent.x : 0;
      const py = parent ? parent.y : 0;
      const pz = parent ? parent.z : 0;
      const radius = Math.hypot(loc.x - px, loc.y - py);
      if (radius < 1000 || radius / mpp < 8 || radius / mpp > 6000) continue;

      ctx.beginPath();
      for (let i = 0; i <= 80; i++) {
        const ang = (i / 80) * Math.PI * 2;
        const pt = this.project(px + Math.cos(ang) * radius, py + Math.sin(ang) * radius, pz);
        if (i === 0) ctx.moveTo(pt.sx, pt.sy);
        else ctx.lineTo(pt.sx, pt.sy);
      }
      ctx.strokeStyle = loc.type === "Planet" ? "rgba(82, 200, 255, 0.16)" : "rgba(165, 205, 235, 0.15)";
      ctx.lineWidth = 1;
      ctx.stroke();
    }
  }

  _drawQuantumArcs(ctx, timeMs) {
    const pulsePhase = (timeMs * 0.00042) % 1;
    for (const arc of this.arcs) {
      if ((arc.system_name || "").toLowerCase() !== this.system) continue;
      const a =
        (arc.origin_uuid ? this.byUuid.get(arc.origin_uuid) : null) ||
        (arc.origin_x != null ? { x: arc.origin_x, y: arc.origin_y, z: arc.origin_z || 0 } : null);
      const b =
        (arc.dest_uuid ? this.byUuid.get(arc.dest_uuid) : null) ||
        (arc.dest_x != null ? { x: arc.dest_x, y: arc.dest_y, z: arc.dest_z || 0 } : null);
      if (!a || !b) continue;

      const pa = this.project(a.x, a.y, a.z);
      const pb = this.project(b.x, b.y, b.z);
      const midX = (a.x + b.x) * 0.5;
      const midY = (a.y + b.y) * 0.5;
      const span = Math.hypot(b.x - a.x, b.y - a.y);
      const liftZ = Math.max(span * 0.16, 2.5e5);
      const pc = this.project(midX, midY, (a.z + b.z) * 0.5 + liftZ);

      const weight = Math.min(3.4, 1.4 + Math.log2((arc.count || 1) + 1) * 0.65);

      ctx.beginPath();
      ctx.moveTo(pa.sx, pa.sy);
      ctx.quadraticCurveTo(pc.sx, pc.sy, pb.sx, pb.sy);
      ctx.strokeStyle = "rgba(244, 184, 96, 0.22)";
      ctx.lineWidth = weight + 4;
      ctx.stroke();

      ctx.beginPath();
      ctx.moveTo(pa.sx, pa.sy);
      ctx.quadraticCurveTo(pc.sx, pc.sy, pb.sx, pb.sy);
      ctx.strokeStyle = "rgba(244, 184, 96, 0.85)";
      ctx.lineWidth = weight;
      ctx.stroke();

      // Mark dog-leg mid-QT drop-out vertices with a crisp hollow diamond so bent routes read clearly
      if (!arc.dest_uuid) {
        ctx.save();
        ctx.translate(pb.sx, pb.sy);
        ctx.rotate(Math.PI / 4);
        ctx.strokeStyle = "#F4B860";
        ctx.lineWidth = 1.4;
        ctx.strokeRect(-3.5, -3.5, 7, 7);
        ctx.restore();
      }

      const t = pulsePhase;
      const inv = 1 - t;
      const qx = inv * inv * pa.sx + 2 * inv * t * pc.sx + t * t * pb.sx;
      const qy = inv * inv * pa.sy + 2 * inv * t * pc.sy + t * t * pb.sy;
      ctx.fillStyle = "#FFF7E2";
      ctx.beginPath();
      ctx.arc(qx, qy, 2.7, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  _drawBody(ctx, loc, p, r, timeMs) {
    const t = loc.type;
    const visit = this.visitedMap.get(loc.uuid);
    const isSelected = loc.uuid === this.selectedUuid;
    const isHovered = loc.uuid === this.hoveredUuid;
    const color = loc.color || "#8CA8C4";

    if ((t === "Planet" || t === "Moon") && r >= 26) {
      this._drawHolographicGlobe(ctx, loc, p, r);
      // Draw planet name subtly near top edge of globe
      if (r < 420) {
        ctx.font = '500 12px "Exo 2", sans-serif';
        ctx.fillStyle = "rgba(200, 224, 244, 0.78)";
        ctx.fillText(loc.name.toUpperCase(), p.sx - ctx.measureText(loc.name.toUpperCase()).width * 0.5, p.sy - r - 12);
      }
      return;
    }

    if (t === "Star") {
      const corona = ctx.createRadialGradient(p.sx, p.sy, 2, p.sx, p.sy, 48);
      corona.addColorStop(0, "#FFFFFF");
      corona.addColorStop(0.22, color);
      corona.addColorStop(0.55, this.system === "pyro" ? "rgba(232,106,59,0.22)" : "rgba(242,198,121,0.18)");
      corona.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = corona;
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, 48, 0, Math.PI * 2);
      ctx.fill();
    } else if (t === "Planet") {
      const halo = ctx.createRadialGradient(p.sx, p.sy, r * 0.8, p.sx, p.sy, r * 2.1);
      halo.addColorStop(0, "rgba(82, 200, 255, 0.16)");
      halo.addColorStop(1, "rgba(82, 200, 255, 0)");
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, r * 2.1, 0, Math.PI * 2);
      ctx.fill();
    }

    // Visited golden resonance ring
    if (this.layers.heatmap && visit && t !== "Star") {
      const ringR = r + 5 + Math.min(8, (visit.visit_count || 1) * 1.3);
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, ringR, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(244, 184, 96, 0.58)";
      ctx.lineWidth = 1.25;
      ctx.stroke();
    }

    if (t === "Anomaly") {
      ctx.save();
      ctx.translate(p.sx, p.sy);
      ctx.rotate(Math.PI / 4);
      ctx.strokeStyle = "#52C8FF";
      ctx.lineWidth = 1.4;
      ctx.strokeRect(-4.5, -4.5, 9, 9);
      ctx.restore();
    } else if (t === "LandingZone" || t === "Manmade" || t === "Manmade_VisibleOnInteraction") {
      ctx.fillStyle =
        loc.name === "Levski"
          ? "#F4B860"
          : visit
            ? "#F4B860"
            : t === "Manmade_VisibleOnInteraction"
              ? "rgba(130, 205, 245, 0.85)"
              : "#DCECF8";
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
      ctx.fill();
    } else if (t === "Planet" || t === "Moon") {
      const lit = ctx.createRadialGradient(p.sx - r * 0.35, p.sy - r * 0.35, r * 0.15, p.sx, p.sy, r);
      lit.addColorStop(0, "#FFFFFF");
      lit.addColorStop(0.28, color);
      lit.addColorStop(1, "rgba(7, 15, 24, 0.92)");
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
      ctx.fillStyle = lit;
      ctx.fill();
    } else if (t !== "Star") {
      // Surface outpost diamond/pin marker
      ctx.fillStyle = visit ? "#F4B860" : (loc.data_source || "").startsWith("uex") ? "#52C8FF" : "rgba(165, 200, 228, 0.85)";
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = "rgba(4, 9, 17, 0.8)";
      ctx.lineWidth = 1;
      ctx.stroke();
    }

    if (isSelected || isHovered) {
      const rr = r + 8;
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, rr, 0, Math.PI * 2);
      ctx.strokeStyle = isSelected ? "#52C8FF" : "rgba(82, 200, 255, 0.55)";
      ctx.lineWidth = 1.4;
      ctx.setLineDash(isSelected ? [6, 4] : [3, 4]);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    const isMajorHub =
      loc.name === "Levski" ||
      loc.name === "Checkmate" ||
      loc.name === "Orbituary" ||
      loc.name === "Ruin Station" ||
      loc.name.startsWith("People's Service") ||
      loc.name.startsWith("Transit Point Glaciem");

    const showLabel =
      t === "Star" ||
      t === "Planet" ||
      t === "Anomaly" ||
      isMajorHub ||
      isSelected ||
      isHovered ||
      (t === "Moon" && this.cam.mpp < 1.8e7) ||
      ((t === "LandingZone" || t === "Manmade" || t === "Manmade_VisibleOnInteraction") && this.cam.mpp < 6.5e7) ||
      ((loc.data_source || "").startsWith("uex") && this.cam.mpp < 3.5e6) ||
      this.cam.mpp < 2.2e5;

    if (showLabel) {
      const text = loc.name;
      ctx.font =
        t === "Planet" || t === "Star"
          ? '500 11.5px "Exo 2", sans-serif'
          : '400 10.5px "IBM Plex Mono", monospace';
      const lx = p.sx + r + 8;
      const ly = p.sy + 3.5;
      const tw = ctx.measureText(text).width;
      const box = { x1: lx - 3, y1: ly - 11, x2: lx + tw + 5, y2: ly + 4 };
      const collides =
        !isSelected &&
        !isHovered &&
        this._labelBoxes.some(
          (b) => !(box.x2 < b.x1 || box.x1 > b.x2 || box.y2 < b.y1 || box.y1 > b.y2)
        );
      if (!collides) {
        this._labelBoxes.push(box);
        ctx.fillStyle = isSelected
          ? "#52C8FF"
          : visit
            ? "#EDF4FA"
            : t === "Planet" || t === "Star"
              ? "#C8DDF0"
              : "#8FAAC2";
        ctx.fillText(text, lx, ly);
      }
    }
  }

  _drawLiveShip(ctx, timeMs) {
    if (this.liveMeta && this.liveMeta.system && this.liveMeta.system !== this.system) return;

    // Deep space / bed-log with no known anchor: display honest nav-fix status banner instead of drawing in the sun
    if (this.liveMeta && this.liveMeta.position_fix === "deep_space") {
      const msg = `${(this.liveMeta.system || this.system).toUpperCase()} DEEP SPACE · NO NAV FIX (SPOOL QT OR APPROACH BODY)`;
      ctx.save();
      ctx.font = '500 10.5px "IBM Plex Mono", monospace';
      const tw = ctx.measureText(msg).width;
      const bx = this.width * 0.5 - tw * 0.5 - 14;
      const by = 68;
      ctx.fillStyle = "rgba(8, 17, 29, 0.78)";
      ctx.strokeStyle = "rgba(244, 184, 96, 0.42)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(bx, by, tw + 28, 26, 13);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = "#F4B860";
      ctx.fillText(msg, bx + 14, by + 16.5);
      ctx.restore();
      return;
    }

    const pos = this._getLiveShipWorldPos();
    if (!pos) return;

    // Approximate jurisdiction sector (e.g. deep space inside Hurston Dynamics space): draw sector ring
    if (pos.approxRegion) {
      const p = this.project(pos.x, pos.y, pos.z);
      const pulseR = 26 + Math.sin(timeMs * 0.004) * 5;
      ctx.save();
      ctx.setLineDash([5, 5]);
      ctx.strokeStyle = "rgba(244, 184, 96, 0.72)";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, pulseR, 0, Math.PI * 2);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.font = '500 10.5px "IBM Plex Mono", monospace';
      ctx.fillStyle = "#F4B860";
      ctx.fillText(
        `${(this.liveMeta?.location_name || "SECTOR").toUpperCase()} · APPROX`,
        p.sx + pulseR + 8,
        p.sy + 4
      );
      ctx.restore();
      return;
    }

    if (pos.inQt && pos.unknownDestQt && pos.origin) {
      const pa = this.project(pos.origin.x, pos.origin.y, pos.origin.z);
      const pShip = this.project(pos.x, pos.y, pos.z);
      ctx.save();
      ctx.strokeStyle = "rgba(82, 200, 255, 0.78)";
      ctx.lineWidth = 2;
      ctx.setLineDash([7, 5]);
      ctx.beginPath();
      ctx.moveTo(pa.sx, pa.sy);
      ctx.lineTo(pShip.sx, pShip.sy);
      ctx.stroke();
      ctx.restore();
    } else if (pos.inQt && pos.dest) {
      const pShip = this.project(pos.x, pos.y, pos.z);
      const pb = this.project(pos.dest.x, pos.dest.y, pos.dest.z);
      ctx.save();
      if (pos.inboundUnknownOrigin) {
        // Draw faint distance-to-dest range ring + dashed inbound closing vector
        const pxDist = Math.hypot(pShip.sx - pb.sx, pShip.sy - pb.sy);
        if (pxDist > 14 && pxDist < Math.max(this.width, this.height) * 1.4) {
          ctx.strokeStyle = "rgba(82, 200, 255, 0.16)";
          ctx.lineWidth = 1;
          ctx.setLineDash([3, 6]);
          ctx.beginPath();
          ctx.arc(pb.sx, pb.sy, pxDist, 0, Math.PI * 2);
          ctx.stroke();
        }
        ctx.strokeStyle = "rgba(82, 200, 255, 0.78)";
        ctx.lineWidth = 1.8;
        ctx.setLineDash([5, 5]);
        ctx.beginPath();
        ctx.moveTo(pShip.sx, pShip.sy);
        ctx.lineTo(pb.sx, pb.sy);
        ctx.stroke();
      } else if (pos.origin) {
        const pa = this.project(pos.origin.x, pos.origin.y, pos.origin.z);
        ctx.strokeStyle = "rgba(82, 200, 255, 0.85)";
        ctx.lineWidth = 2;
        ctx.setLineDash([7, 5]);
        ctx.beginPath();
        ctx.moveTo(pa.sx, pa.sy);
        ctx.lineTo(pb.sx, pb.sy);
        ctx.stroke();
      }
      ctx.restore();
    }

    const p = this.project(pos.x, pos.y, pos.z);
    const pulse = 10 + Math.sin(timeMs * 0.005) * 3.5;

    ctx.beginPath();
    ctx.arc(p.sx, p.sy, pulse, 0, Math.PI * 2);
    ctx.strokeStyle = pos.inQt ? "rgba(82, 200, 255, 0.85)" : "rgba(77, 224, 165, 0.85)";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Rotate aircraft chevron by live heading when flying on-planet!
    ctx.save();
    ctx.translate(p.sx, p.sy);
    if (pos.onSurface && pos.heading != null) {
      ctx.rotate(((pos.heading || 0) * Math.PI) / 180 - this.cam.yaw);
    }
    ctx.fillStyle = pos.inQt ? "#52C8FF" : "#4DE0A5";
    ctx.beginPath();
    ctx.moveTo(0, -7);
    ctx.lineTo(5.5, 5);
    ctx.lineTo(0, 2);
    ctx.lineTo(-5.5, 5);
    ctx.closePath();
    ctx.fill();
    ctx.restore();

    const shipLabel = this.liveFrame?.vehicle?.name || "Pilot";
    const effAlt = this._effectiveAltitudeM();
    const suffix = pos.inboundUnknownOrigin
      ? ` · INBOUND ${formatDistance(pos.remainingM)}`
      : pos.unknownDestQt
        ? ` · QT → ${pos.destName}${pos.remainingM ? ` (${formatDistance(pos.remainingM)})` : ""}`
        : pos.atOrbitalMarker && pos.omLabel
          ? ` · ${pos.omLabel}`
          : pos.atWaypoint
            ? " · MID-QT"
            : pos.onSurface && effAlt != null
              ? ` · ${Math.round(effAlt)}m`
              : pos.departed
                ? " · DEPARTING"
                : "";
    ctx.font = '500 10.5px "Exo 2", sans-serif';
    ctx.fillStyle = pos.inQt ? "#52C8FF" : "#4DE0A5";
    ctx.fillText(`${shipLabel}${suffix}`, p.sx + 13, p.sy - 13);
  }
}
