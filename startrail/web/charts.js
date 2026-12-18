/**
 * Open-canvas telemetry profile charts for StarTrail Logbook.
 */

export function drawProfileChart(canvas, samples, hoverReadoutEl) {
  const ctx = canvas.getContext("2d");
  const rect = canvas.parentElement.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.max(200, rect.width);
  const h = Math.max(150, rect.height);
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const render = (hoverIdx = null) => {
    ctx.clearRect(0, 0, w, h);

    const pad = { l: 44, r: 42, t: 14, b: 24 };
    const pw = w - pad.l - pad.r;
    const ph = h - pad.t - pad.b;

    if (!samples || samples.length < 2) {
      ctx.fillStyle = "#51687E";
      ctx.font = '12px "Plus Jakarta Sans", sans-serif';
      ctx.fillText("No atmospheric flight samples recorded in this sortie yet.", 6, h / 2);
      return;
    }

    const maxAgl = Math.max(100, ...samples.map((s) => (s.radar_altitude != null ? s.radar_altitude : 0)));
    const maxSpd = Math.max(50, ...samples.map((s) => s.speed || 0));
    const maxG = Math.max(4, ...samples.map((s) => s.g_force || 0));

    ctx.strokeStyle = "rgba(132, 196, 240, 0.08)";
    ctx.lineWidth = 1;
    ctx.font = '9.5px "IBM Plex Mono", monospace';
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + (ph * i) / 4;
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();

      ctx.fillStyle = "rgba(244, 184, 96, 0.78)";
      ctx.fillText(`${Math.round(maxAgl * (1 - i / 4))}m`, 2, y + 3);

      ctx.fillStyle = "rgba(82, 200, 255, 0.72)";
      ctx.fillText(`${Math.round(maxSpd * (1 - i / 4))}`, w - pad.r + 6, y + 3);
    }

    const xOf = (i) => pad.l + (i / (samples.length - 1)) * pw;

    // Soft gradient fill under Radar AGL curve
    const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + ph);
    grad.addColorStop(0, "rgba(244, 184, 96, 0.28)");
    grad.addColorStop(1, "rgba(244, 184, 96, 0.0)");

    ctx.beginPath();
    samples.forEach((s, i) => {
      const val = s.radar_altitude != null ? s.radar_altitude : 0;
      const x = xOf(i);
      const y = pad.t + ph * (1 - val / maxAgl);
      if (i === 0) {
        ctx.moveTo(x, pad.t + ph);
        ctx.lineTo(x, y);
      } else {
        ctx.lineTo(x, y);
      }
    });
    ctx.lineTo(xOf(samples.length - 1), pad.t + ph);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    ctx.beginPath();
    samples.forEach((s, i) => {
      const val = s.radar_altitude != null ? s.radar_altitude : 0;
      const x = xOf(i);
      const y = pad.t + ph * (1 - val / maxAgl);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "#F4B860";
    ctx.lineWidth = 1.8;
    ctx.stroke();

    // Speed line
    ctx.beginPath();
    samples.forEach((s, i) => {
      const x = xOf(i);
      const y = pad.t + ph * (1 - (s.speed || 0) / maxSpd);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "#52C8FF";
    ctx.lineWidth = 1.4;
    ctx.stroke();

    // G-Force dashed line
    ctx.beginPath();
    samples.forEach((s, i) => {
      const x = xOf(i);
      const y = pad.t + ph * (1 - (s.g_force || 0) / maxG);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "rgba(255, 86, 74, 0.6)";
    ctx.setLineDash([3, 3]);
    ctx.lineWidth = 1.1;
    ctx.stroke();
    ctx.setLineDash([]);

    ctx.font = '9.5px "IBM Plex Mono", monospace';
    ctx.fillStyle = "#F4B860";
    ctx.fillText("● Radar AGL", pad.l, h - 5);
    ctx.fillStyle = "#52C8FF";
    ctx.fillText("— Speed (m/s)", pad.l + 94, h - 5);
    ctx.fillStyle = "#FF564A";
    ctx.fillText("--- G-Load", pad.l + 194, h - 5);

    if (hoverIdx !== null && samples[hoverIdx]) {
      const s = samples[hoverIdx];
      const hx = xOf(hoverIdx);
      ctx.strokeStyle = "rgba(236, 244, 250, 0.35)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(hx, pad.t);
      ctx.lineTo(hx, pad.t + ph);
      ctx.stroke();

      if (hoverReadoutEl) {
        const agl = s.radar_altitude != null ? `${Math.round(s.radar_altitude)}m AGL` : "Space";
        hoverReadoutEl.textContent = `${agl} · ${Math.round(s.speed || 0)} m/s · VSI ${(s.vsi || 0).toFixed(1)} · ${(s.g_force || 0).toFixed(1)}G`;
      }
    }
  };

  render(null);

  canvas.onmousemove = (e) => {
    if (!samples || samples.length < 2) return;
    const r = canvas.getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (e.clientX - r.left - 44) / Math.max(1, r.width - 86)));
    render(Math.round(frac * (samples.length - 1)));
  };
  canvas.onmouseleave = () => {
    if (hoverReadoutEl) hoverReadoutEl.textContent = "Hover curve to inspect";
    render(null);
  };
}

export function drawDeadReckonTrack(canvas, samples) {
  const ctx = canvas.getContext("2d");
  const rect = canvas.parentElement.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.max(160, rect.width);
  const h = Math.max(150, rect.height);
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  if (!samples || samples.length < 2) {
    ctx.fillStyle = "#51687E";
    ctx.font = '12px "Plus Jakarta Sans", sans-serif';
    ctx.fillText("No local track yet.", 6, h / 2);
    return;
  }

  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const s of samples) {
    if (s.dx_m < minX) minX = s.dx_m;
    if (s.dx_m > maxX) maxX = s.dx_m;
    if (s.dy_m < minY) minY = s.dy_m;
    if (s.dy_m > maxY) maxY = s.dy_m;
  }
  const span = Math.max(100, maxX - minX, maxY - minY);
  const cx = (minX + maxX) * 0.5;
  const cy = (minY + maxY) * 0.5;
  const pad = 24;
  const scale = Math.min(w - pad * 2, h - pad * 2) / span;

  // Concentric subtle range ring
  ctx.strokeStyle = "rgba(132, 196, 240, 0.08)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.arc(w / 2, h / 2, Math.min(w, h) * 0.38, 0, Math.PI * 2);
  ctx.stroke();

  ctx.fillStyle = "#51687E";
  ctx.font = '9.5px "IBM Plex Mono", monospace';
  ctx.fillText("N", w / 2 - 3, 13);

  ctx.beginPath();
  samples.forEach((s, i) => {
    const px = w / 2 + (s.dx_m - cx) * scale;
    const py = h / 2 - (s.dy_m - cy) * scale;
    if (i === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  });
  ctx.strokeStyle = "#52C8FF";
  ctx.lineWidth = 1.8;
  ctx.stroke();

  const first = samples[0];
  const last = samples[samples.length - 1];
  ctx.fillStyle = "#4DE0A5";
  ctx.beginPath();
  ctx.arc(w / 2 + (first.dx_m - cx) * scale, h / 2 - (first.dy_m - cy) * scale, 3.8, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = "#F4B860";
  ctx.beginPath();
  ctx.arc(w / 2 + (last.dx_m - cx) * scale, h / 2 - (last.dy_m - cy) * scale, 3.8, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = "#7C97B0";
  ctx.fillText(`SPAN ${(span / 1000).toFixed(1)} KM`, 6, h - 6);
}
