/**
 * StarTrail Interactive 2.5D/3D Holographic Starmap Renderer.
 * Full-bleed MobiGlas-inspired celestial projection: deep cosmic gradient, concentric
 * astronomical range rings, 3D-shaded planets with atmospheric limb glow, luminous golden
 * flight trails, and semantic zoom down to surface outposts.
 */

const SYSTEM_DEFAULT_SCALE = {
  stanton: 1.15e8,
  pyro: 1.85e8,
  nyx: 1.58e8,
};

// Known iconic asteroid rings/belts (radius in meters around star origin)
const SYSTEM_BELTS = {
  stanton: [{ name: "Aaron Halo", radius: 15.5e9, width: 1.2e9, color: "rgba(130, 178, 215, 0.14)" }],
  nyx: [
    { name: "Glaciem Ring", radius: 15.0e9, width: 1.4e9, color: "rgba(120, 200, 245, 0.22)" },
    { name: "Keeger Belt", radius: 48.0e9, width: 2.2e9, color: "rgba(165, 190, 215, 0.16)" },
  ],
  pyro: [{ name: "Akiro Cluster", radius: 28.0e9, width: 1.8e9, color: "rgba(232, 136, 92, 0.12)" }],
};

export function formatDistance(meters) {
  const m = Math.abs(meters || 0);
  if (m >= 1e9) return `${(m / 1e9).toFixed(2)} Gm`;
  if (m >= 1e6) return `${(m / 1e6).toFixed(1)} Mm`;
  if (m >= 1e3) return `${(m / 1e3).toFixed(1)} km`;
  return `${Math.round(m)} m`;
}

export class StarmapCanvas {
  constructor(canvas, { onSelect, onScaleChange } = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onSelect = onSelect || (() => {});
    this.onScaleChange = onScaleChange || (() => {});

    this.system = "stanton";
    this.locations = [];
    this.byUuid = new Map();
    this.visitedMap = new Map();
    this.arcs = [];
    this.liveMeta = null;
    this.liveFrame = null;

    this.layers = {
      trails: true,
      orbits: true,
      pois: true,
      heatmap: true,
    };
    this.followShip = false;

    this.cam = {
      cx: 0,
      cy: 0,
      cz: 0,
      mpp: 1.05e8,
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
    this._bindEvents();
    this._resize();
    this._raf = requestAnimationFrame((t) => this._loop(t));
  }

  destroy() {
    cancelAnimationFrame(this._raf);
  }

  setSystemData(system, locations, overlay) {
    const changed = this.system !== system;
    this.system = system;
    this.locations = locations || [];
    this.byUuid = new Map(this.locations.map((l) => [l.uuid, l]));
    this.setOverlay(overlay);
    if (changed) this.resetCamera();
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
  }

  setLiveTelemetry(frame, mapMeta) {
    this.liveFrame = frame;
    this.liveMeta = mapMeta;
    if (this.followShip && mapMeta) {
      const pos = this._getLiveShipWorldPos();
      if (pos) {
        this.targetCam.cx = pos.x;
        this.targetCam.cy = pos.y;
        this.targetCam.cz = pos.z;
      }
    }
  }

  setLayer(name, enabled) {
    this.layers[name] = enabled;
  }

  setFollowShip(enabled) {
    this.followShip = enabled;
    if (enabled) {
      const pos = this._getLiveShipWorldPos();
      if (pos) {
        this.targetCam.cx = pos.x;
        this.targetCam.cy = pos.y;
        this.targetCam.cz = pos.z;
      }
    }
  }

  resetCamera() {
    const mpp = SYSTEM_DEFAULT_SCALE[this.system] || 1.1e8;
    this.targetCam = { cx: 0, cy: 0, cz: 0, mpp, yaw: 0.24, tilt: 0.68 };
  }

  focusLocation(uuid, zoomFactor = null) {
    const loc = this.byUuid.get(uuid);
    if (!loc) return;
    this.selectedUuid = uuid;
    this.targetCam.cx = loc.x;
    this.targetCam.cy = loc.y;
    this.targetCam.cz = loc.z;
    if (zoomFactor !== null) {
      this.targetCam.mpp = zoomFactor;
    } else if (loc.type === "Star") {
      this.targetCam.mpp = SYSTEM_DEFAULT_SCALE[this.system] || 1.1e8;
    } else if (loc.type === "Planet") {
      this.targetCam.mpp = 3.0e5;
    } else if (loc.type === "Moon") {
      this.targetCam.mpp = 8.0e4;
    } else {
      this.targetCam.mpp = 1.6e4;
    }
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
      if (!isTilt) this.followShip = false;
    });

    this.canvas.addEventListener("pointermove", (e) => {
      const rect = this.canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;

      if (this._drag) {
        const dx = e.clientX - this._drag.x;
        const dy = e.clientY - this._drag.y;
        if (Math.hypot(e.clientX - this._drag.startX, e.clientY - this._drag.startY) > 4) {
          this._drag.moved = true;
        }
        this._drag.x = e.clientX;
        this._drag.y = e.clientY;

        if (this._drag.isTilt) {
          this.targetCam.yaw += dx * 0.006;
          this.targetCam.tilt = Math.max(0.24, Math.min(1.0, this.targetCam.tilt + dy * 0.004));
        } else {
          const cosY = Math.cos(this.cam.yaw);
          const sinY = Math.sin(this.cam.yaw);
          const worldDx = -dx * this.cam.mpp;
          const worldDy = (dy * this.cam.mpp) / Math.max(0.24, this.cam.tilt);
          this.targetCam.cx += worldDx * cosY - worldDy * sinY;
          this.targetCam.cy += worldDx * sinY + worldDy * cosY;
        }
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
        const factor = e.deltaY > 0 ? 1.22 : 1 / 1.22;
        this.targetCam.mpp = Math.max(1200, Math.min(4.2e8, this.targetCam.mpp * factor));
      },
      { passive: false }
    );
  }

  _hitTest(mx, my) {
    let best = null;
    let bestDist = 20;
    for (const item of this.projected) {
      const d = Math.hypot(item.sx - mx, item.sy - my);
      if (d < bestDist) {
        bestDist = d;
        best = item;
      }
    }
    return best;
  }

  project(x, y, z) {
    const dx = x - this.cam.cx;
    const dy = y - this.cam.cy;
    const dz = z - this.cam.cz;

    const cosY = Math.cos(this.cam.yaw);
    const sinY = Math.sin(this.cam.yaw);
    const rx = dx * cosY + dy * sinY;
    const ry = -dx * sinY + dy * cosY;

    const centerX = this.width * 0.5;
    const centerY = this.height * 0.48;

    const sx = centerX + rx / this.cam.mpp;
    const sy = centerY - (ry * this.cam.tilt + dz * Math.sqrt(Math.max(0.05, 1 - this.cam.tilt * this.cam.tilt))) / this.cam.mpp;
    return { sx, sy, depth: ry };
  }

  _getLiveShipWorldPos() {
    if (!this.liveMeta) return null;
    if (this.liveMeta.qt_active && this.liveMeta.qt_origin_uuid && this.liveMeta.qt_dest_uuid) {
      const a = this.byUuid.get(this.liveMeta.qt_origin_uuid);
      const b = this.byUuid.get(this.liveMeta.qt_dest_uuid);
      if (a && b) {
        const p = Math.max(0, Math.min(1, this.liveMeta.qt_progress ?? 0));
        return { x: a.x + (b.x - a.x) * p, y: a.y + (b.y - a.y) * p, z: a.z + (b.z - a.z) * p, inQt: true, origin: a, dest: b };
      }
    }
    if (this.liveMeta.location_uuid) {
      const node = this.byUuid.get(this.liveMeta.location_uuid);
      if (node) return { x: node.x, y: node.y, z: node.z, inQt: false, node };
    }
    return null;
  }

  _loop(timeMs) {
    const k = 0.14;
    this.cam.cx += (this.targetCam.cx - this.cam.cx) * k;
    this.cam.cy += (this.targetCam.cy - this.cam.cy) * k;
    this.cam.cz += (this.targetCam.cz - this.cam.cz) * k;
    this.cam.mpp += (this.targetCam.mpp - this.cam.mpp) * k;
    this.cam.yaw += (this.targetCam.yaw - this.cam.yaw) * k;
    this.cam.tilt += (this.targetCam.tilt - this.cam.tilt) * k;

    this._render(timeMs);
    this._raf = requestAnimationFrame((t) => this._loop(t));
  }

  _render(timeMs) {
    const ctx = this.ctx;
    const w = this.width;
    const h = this.height;
    ctx.clearRect(0, 0, w, h);

    // 1. Subtle holographic cosmic haze around the star origin
    const orig = this.project(0, 0, 0);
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

    // 2. Parallax deep starfield
    for (const st of this.bgStars) {
      const px = ((st.x * w - this.cam.yaw * 55) % w + w) % w;
      const py = st.y * h;
      ctx.fillStyle = `${st.tint}${st.a})`;
      ctx.beginPath();
      ctx.arc(px, py, st.r, 0, Math.PI * 2);
      ctx.fill();
    }

    // 3. Concentric holographic range rings & asteroid belts
    if (this.layers.orbits && this.cam.mpp > 1.5e7) {
      this._drawRangeRings(ctx);
      this._drawAsteroidBelts(ctx);
    }

    // 4. Orbital paths
    if (this.layers.orbits) {
      this._drawOrbits(ctx);
    }

    // 5. Golden Quantum Jump Arcs (your trails)
    if (this.layers.trails) {
      this._drawQuantumArcs(ctx, timeMs);
    }

    // 6. Celestial bodies & POIs with semantic LOD + label collision avoidance
    this.projected = [];
    this._labelBoxes = [];
    const mpp = this.cam.mpp;
    const visible = [];

    // Identify the system's star UUID so deep-space star-orbiting hubs (Levski, PSS, QV Breaker, Lagrange stations)
    // are always shown cleanly at system scale
    const starNode = this.locations.find((l) => l.type === "Star");
    const starUuid = starNode ? starNode.uuid : null;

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
        // Deep-space hubs (Levski, PSS Alpha/Delta/Lambda/Theta, QV Breaker, Glaciem Transit,
        // Pyro Checkmate/Gaslight/Patch City/etc., Stanton Lagrange L1-L5) show at system zoom!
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
        const isPtuHighlight = loc.data_source === "uex-ptu";
        if (mpp < 2.4e5 || (isPtuHighlight && mpp < 1.6e6) || (isVisited && mpp < 8e6) || isSelected) {
          visible.push(loc);
        }
      }
    }

    const priorityOf = (loc) => {
      if (loc.uuid === this.selectedUuid || loc.uuid === this.hoveredUuid) return 0;
      if (loc.name === "Levski") return 2;
      return {
        Star: 1,
        Planet: 2,
        Anomaly: 3,
        Moon: 4,
        LandingZone: 5,
        Manmade: 5,
        Manmade_VisibleOnInteraction: 6,
      }[loc.type] ?? 7;
    };
    visible.sort((a, b) => priorityOf(a) - priorityOf(b));

    for (const loc of visible) {
      const p = this.project(loc.x, loc.y, loc.z);
      if (p.sx < -80 || p.sx > w + 80 || p.sy < -80 || p.sy > h + 80) continue;
      this._drawBody(ctx, loc, p, timeMs);
      this.projected.push({ loc, sx: p.sx, sy: p.sy });
    }

    // 7. Live Craft Vector & Quantum Beam
    this._drawLiveShip(ctx, timeMs);

    if (!this._lastScalePush || timeMs - this._lastScalePush > 150) {
      this._lastScalePush = timeMs;
      this.onScaleChange(`${formatDistance(this.cam.mpp * 100)} / 100PX`);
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
      // Draw a stippled celestial belt ring
      const dots = Math.min(220, Math.max(72, Math.round(pxRadius * 0.9)));
      ctx.fillStyle = belt.color;
      for (let i = 0; i < dots; i++) {
        const ang = (i / dots) * Math.PI * 2;
        const jitter = (((i * 37) % 19) / 19 - 0.5) * belt.width;
        const r = belt.radius + jitter;
        const pt = this.project(Math.cos(ang) * r, Math.sin(ang) * r, (((i * 13) % 7) - 3) * 2e7);
        ctx.fillRect(pt.sx, pt.sy, 1.5, 1.5);
      }
      // Subtle belt label on the lower-right quadrant
      const lpt = this.project(belt.radius * 0.72, -belt.radius * 0.72, 0);
      ctx.font = '400 9.5px "IBM Plex Mono", monospace';
      ctx.fillStyle = "rgba(141, 178, 210, 0.42)";
      ctx.fillText(belt.name.toUpperCase(), lpt.sx + 6, lpt.sy);
    }
    ctx.restore();
  }

  _drawOrbits(ctx) {
    const mpp = this.cam.mpp;
    for (const loc of this.locations) {
      if (loc.type !== "Planet" && !(loc.type === "Moon" && mpp < 1.2e7)) continue;
      const parent = loc.parent_uuid ? this.byUuid.get(loc.parent_uuid) : null;
      const px = parent ? parent.x : 0;
      const py = parent ? parent.y : 0;
      const pz = parent ? parent.z : 0;
      const radius = Math.hypot(loc.x - px, loc.y - py);
      if (radius < 1000 || radius / mpp < 8) continue;

      ctx.beginPath();
      for (let i = 0; i <= 80; i++) {
        const ang = (i / 80) * Math.PI * 2;
        const pt = this.project(px + Math.cos(ang) * radius, py + Math.sin(ang) * radius, pz);
        if (i === 0) ctx.moveTo(pt.sx, pt.sy);
        else ctx.lineTo(pt.sx, pt.sy);
      }
      ctx.strokeStyle =
        loc.type === "Planet"
          ? "rgba(82, 200, 255, 0.16)"
          : "rgba(165, 205, 235, 0.15)";
      ctx.lineWidth = 1;
      ctx.stroke();
    }
  }

  _drawQuantumArcs(ctx, timeMs) {
    const pulsePhase = (timeMs * 0.00042) % 1;
    for (const arc of this.arcs) {
      if ((arc.system_name || "").toLowerCase() !== this.system) continue;
      const a = this.byUuid.get(arc.origin_uuid);
      const b = this.byUuid.get(arc.dest_uuid);
      if (!a || !b) continue;

      const pa = this.project(a.x, a.y, a.z);
      const pb = this.project(b.x, b.y, b.z);
      const midX = (a.x + b.x) * 0.5;
      const midY = (a.y + b.y) * 0.5;
      const span = Math.hypot(b.x - a.x, b.y - a.y);
      const liftZ = Math.max(span * 0.16, 1.2e6);
      const pc = this.project(midX, midY, (a.z + b.z) * 0.5 + liftZ);

      const weight = Math.min(3.4, 1.4 + Math.log2((arc.count || 1) + 1) * 0.65);

      // Soft outer gold aura
      ctx.beginPath();
      ctx.moveTo(pa.sx, pa.sy);
      ctx.quadraticCurveTo(pc.sx, pc.sy, pb.sx, pb.sy);
      ctx.strokeStyle = "rgba(244, 184, 96, 0.22)";
      ctx.lineWidth = weight + 4;
      ctx.stroke();

      // Core luminous trail
      ctx.beginPath();
      ctx.moveTo(pa.sx, pa.sy);
      ctx.quadraticCurveTo(pc.sx, pc.sy, pb.sx, pb.sy);
      ctx.strokeStyle = "rgba(244, 184, 96, 0.85)";
      ctx.lineWidth = weight;
      ctx.stroke();

      // Traveling starlight pulse bead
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

  _drawBody(ctx, loc, p, timeMs) {
    const t = loc.type;
    const visit = this.visitedMap.get(loc.uuid);
    const isSelected = loc.uuid === this.selectedUuid;
    const isHovered = loc.uuid === this.hoveredUuid;

    let r = 3;
    const color = loc.color || "#8CA8C4";

    if (t === "Star") {
      r = 11;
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
      r = Math.max(6.5, Math.min(22, 1.35e6 / this.cam.mpp + 5.5));
      // Subtle atmospheric halo
      const halo = ctx.createRadialGradient(p.sx, p.sy, r * 0.8, p.sx, p.sy, r * 2.1);
      halo.addColorStop(0, "rgba(82, 200, 255, 0.16)");
      halo.addColorStop(1, "rgba(82, 200, 255, 0)");
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, r * 2.1, 0, Math.PI * 2);
      ctx.fill();
    } else if (t === "Moon") {
      r = Math.max(3.5, Math.min(11, 3.6e5 / this.cam.mpp + 3));
    } else if (t === "Anomaly") {
      r = 5.5;
    } else if (t === "LandingZone" || t === "Manmade" || t === "Manmade_VisibleOnInteraction") {
      r = loc.name === "Levski" ? 4.8 : t === "Manmade" ? 3.4 : 2.7;
    } else {
      r = 2.2;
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
      // 3D-lit sphere shading
      const lit = ctx.createRadialGradient(p.sx - r * 0.35, p.sy - r * 0.35, r * 0.15, p.sx, p.sy, r);
      lit.addColorStop(0, "#FFFFFF");
      lit.addColorStop(0.28, color);
      lit.addColorStop(1, "rgba(7, 15, 24, 0.92)");
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
      ctx.fillStyle = lit;
      ctx.fill();
    } else if (t !== "Star") {
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
      ctx.fillStyle = visit ? "#F4B860" : "rgba(141, 166, 189, 0.75)";
      ctx.fill();
    }

    // Elegant circular holographic selection reticle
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
      (loc.data_source === "uex-ptu" && this.cam.mpp < 1.6e6) ||
      this.cam.mpp < 1.2e5;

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
              : "#7C97B0";
        ctx.fillText(text, lx, ly);
      }
    }
  }

  _drawLiveShip(ctx, timeMs) {
    const pos = this._getLiveShipWorldPos();
    if (!pos) return;
    if (this.liveMeta && this.liveMeta.system && this.liveMeta.system !== this.system) return;

    if (pos.inQt && pos.origin && pos.dest) {
      const pa = this.project(pos.origin.x, pos.origin.y, pos.origin.z);
      const pb = this.project(pos.dest.x, pos.dest.y, pos.dest.z);
      ctx.strokeStyle = "rgba(82, 200, 255, 0.85)";
      ctx.lineWidth = 2;
      ctx.setLineDash([7, 5]);
      ctx.beginPath();
      ctx.moveTo(pa.sx, pa.sy);
      ctx.lineTo(pb.sx, pb.sy);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    const p = this.project(pos.x, pos.y, pos.z);
    const pulse = 10 + Math.sin(timeMs * 0.005) * 3.5;

    ctx.beginPath();
    ctx.arc(p.sx, p.sy, pulse, 0, Math.PI * 2);
    ctx.strokeStyle = pos.inQt ? "rgba(82, 200, 255, 0.8)" : "rgba(77, 224, 165, 0.8)";
    ctx.lineWidth = 1.4;
    ctx.stroke();

    ctx.fillStyle = pos.inQt ? "#52C8FF" : "#4DE0A5";
    ctx.beginPath();
    ctx.moveTo(p.sx, p.sy - 6);
    ctx.lineTo(p.sx + 5, p.sy + 4.5);
    ctx.lineTo(p.sx, p.sy + 2);
    ctx.lineTo(p.sx - 5, p.sy + 4.5);
    ctx.closePath();
    ctx.fill();

    const shipLabel = this.liveFrame?.vehicle?.name || "Pilot";
    ctx.font = '500 10.5px "Exo 2", sans-serif';
    ctx.fillStyle = pos.inQt ? "#52C8FF" : "#4DE0A5";
    ctx.fillText(shipLabel, p.sx + 13, p.sy - 13);
  }
}
