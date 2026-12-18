"""GPWS and aviation-style voice co-pilot alert engine for StarTrail.

Evaluates 20 Hz telemetry frames and emits prioritized, debounced advisory audio/visual
callouts with per-message configurability. Strictly read-only per RSI Developer Terms
Section 4: never triggers gameplay actions automatically in response to telemetry.
"""

from __future__ import annotations

import time
from typing import Any

from startrail.config import CoPilotConfig, MESSAGE_CATALOG

PRIORITY_RANK = {
    "critical": 4,
    "warning": 3,
    "caution": 2,
    "info": 1,
}

GPWS_ALTITUDE_CALLOUTS = [
    (1000, "alt_1000", "One thousand."),
    (500, "alt_500", "Five hundred."),
    (200, "alt_200", "Two hundred."),
    (100, "alt_100", "One hundred."),
    (50, "alt_50", "Fifty."),
    (30, "alt_30", "Thirty."),
    (20, "alt_20", "Twenty."),
    (10, "alt_10", "Ten."),
]

SHIELD_FACE_NAMES = ["Front", "Rear", "Left", "Right"]

MESSAGE_BY_KEY: dict[str, dict[str, Any]] = {m["key"]: m for m in MESSAGE_CATALOG}


class CoPilotEngine:
    """Stateful GPWS and Bitching Betty alert evaluator."""

    def __init__(self, config: CoPilotConfig) -> None:
        self.config = config
        self._cooldowns: dict[str, float] = {}
        self._armed_altitudes: set[int] = {th for th, _, _ in GPWS_ALTITUDE_CALLOUTS}
        self._prev_ragl: float | None = None
        self._prev_landed: bool | None = None
        self._prev_locomotion: str | None = None
        self._prev_armistice: bool | None = None
        self._prev_jurisdiction: str | None = None
        self._prev_crime_stat: int = 0
        self._qt_eta_fired: bool = False
        self._qt_aligned_fired: bool = False
        self._prev_shield_warn: set[int] = set()
        self._prev_cm_low: bool = False
        self._prev_env_warned: bool = False
        # Edge-trigger latches: every warning fires ONCE when entered and only re-arms after clearing
        self._active_latches: set[str] = set()

    def update_config(self, config: CoPilotConfig) -> None:
        self.config = config

    def reset_state(self) -> None:
        self._cooldowns.clear()
        self._armed_altitudes = {th for th, _, _ in GPWS_ALTITUDE_CALLOUTS}
        self._prev_ragl = None
        self._prev_landed = None
        self._prev_locomotion = None
        self._prev_armistice = None
        self._prev_jurisdiction = None
        self._qt_eta_fired = False
        self._qt_aligned_fired = False
        self._prev_shield_warn.clear()
        self._prev_cm_low = False
        self._prev_env_warned = False
        self._active_latches.clear()

    def _edge_trigger(self, key: str, condition: bool, cooldown_s: float, now: float) -> bool:
        """Return True strictly ONCE on the rising edge (False -> True) of a condition."""
        if not condition:
            self._active_latches.discard(key)
            return False
        if key in self._active_latches:
            return False
        self._active_latches.add(key)
        return self._ready(key, cooldown_s, now)

    def _ready(self, key: str, cooldown_s: float, now: float) -> bool:
        last = self._cooldowns.get(key, 0.0)
        if (now - last) < cooldown_s:
            return False
        self._cooldowns[key] = now
        return True

    def _make_alert(
        self,
        msg_key: str,
        category: str,
        severity: str,
        tone: str,
        text: str,
        badge: str,
        *,
        priority_override: int | None = None,
    ) -> dict[str, Any]:
        return {
            "id": msg_key,
            "key": msg_key,
            "category": category,
            "severity": severity,
            "priority": priority_override if priority_override is not None else PRIORITY_RANK.get(severity, 1),
            "tone": tone,
            "text": text,
            "badge": badge,
            "ts_ms": int(time.time() * 1000),
        }

    def evaluate(self, frame: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.config.enabled:
            return []

        now = time.monotonic()
        alerts: list[dict[str, Any]] = []
        cfg = self.config

        actor = frame.get("actor") or {}
        vehicle = frame.get("vehicle") or {}
        weapons = frame.get("weapons") or {}
        ff = frame.get("force_feedback") or {}
        events = frame.get("events") or []

        # ── 1. GPWS: Terrain, Sink Rate, Gear, Radar Altimeter ─────────────
        if vehicle:
            ragl = vehicle.get("radar_altitude")
            vsi = float(vehicle.get("vsi") or 0.0)
            speed = float(vehicle.get("speed") or 0.0)
            is_landed = bool(vehicle.get("is_landed"))
            gear = vehicle.get("gear")
            qt = vehicle.get("quantum") or {}
            in_qt = qt.get("state") == "TRAVELING"
            ann = vehicle.get("annunciators") or {}

            if is_landed and self._prev_landed is False and cfg.msg_enabled("touchdown"):
                if self._ready("touchdown", 4.0, now):
                    alerts.append(
                        self._make_alert(
                            "touchdown",
                            "gpws_alt",
                            "info",
                            "info_pip",
                            "Touchdown.",
                            "TOUCHDOWN",
                            priority_override=2,
                        )
                    )
            elif not is_landed and self._prev_landed is True:
                self._armed_altitudes = {th for th, _, _ in GPWS_ALTITUDE_CALLOUTS}

            if ragl is not None and not is_landed and not in_qt:
                # Re-arm altitude callouts once back above +25%
                for th, _, _ in GPWS_ALTITUDE_CALLOUTS:
                    if ragl > th * 1.25:
                        self._armed_altitudes.add(th)

                # Critical PULL UP (fires once per dive event, re-arms once climb/recovery clears)
                pull_up = (
                    (ragl < 260.0 and vsi < -45.0)
                    or (ragl < 120.0 and vsi < -26.0)
                    or (float(ff.get("stick_shaker") or 0.0) > 0.5 and ragl < 250.0)
                )
                if self._edge_trigger("pull_up", pull_up and cfg.msg_enabled("pull_up"), 4.0, now):
                    alerts.append(
                        self._make_alert(
                            "pull_up",
                            "terrain",
                            "critical",
                            "whoop_pullup",
                            "Pull up.",
                            "PULL UP",
                        )
                    )

                sink_rate = (not pull_up) and ragl < 480.0 and vsi < -38.0
                if self._edge_trigger("sink_rate", sink_rate and cfg.msg_enabled("sink_rate"), 6.0, now):
                    alerts.append(
                        self._make_alert(
                            "sink_rate",
                            "terrain",
                            "warning",
                            "sink_rate",
                            "Sink rate.",
                            "SINK RATE",
                        )
                    )

                # TOO LOW, GEAR (fires once per approach until gear deployed or climbed out)
                gear_warn = (
                    cfg.msg_enabled("too_low_gear")
                    and ragl < cfg.gear_warn_agl_m
                    and ragl > 6.0
                    and vsi < -2.0
                    and speed < 140.0
                    and gear in ("RETRACTED", "RETRACTING")
                )
                if self._edge_trigger("too_low_gear", gear_warn, 8.0, now):
                    alerts.append(
                        self._make_alert(
                            "too_low_gear",
                            "terrain",
                            "warning",
                            "master_warning",
                            "Too low, gear.",
                            "TOO LOW GEAR",
                        )
                    )

                # Descending Radar Altitude Callouts (each individually configurable!)
                if self._prev_ragl is not None and vsi < -1.0:
                    # Pick the lowest crossed threshold if multiple were crossed in one fast frame
                    crossed = [
                        (th, key, spoken)
                        for th, key, spoken in GPWS_ALTITUDE_CALLOUTS
                        if th in self._armed_altitudes
                        and self._prev_ragl > th
                        and ragl <= th
                    ]
                    if crossed:
                        for th, _, _ in crossed:
                            self._armed_altitudes.discard(th)
                        th, key, spoken = crossed[-1]
                        if cfg.msg_enabled(key) and self._ready(key, 1.0, now):
                            alerts.append(
                                self._make_alert(
                                    key,
                                    "gpws_alt",
                                    "info",
                                    "gpws_tick",
                                    spoken,
                                    f"{th}M AGL",
                                    priority_override=2,
                                )
                            )

            self._prev_ragl = ragl
            self._prev_landed = is_landed

            # ── 2. Combat, Missiles, Over-G, Subsystems (strict edge-triggered) ─
            misl_active = ann.get("misl") in ("MAJOR_FLASHING", "MINOR_FLASHING", "MAJOR_ON")
            if self._edge_trigger("missile", cfg.msg_enabled("missile") and misl_active, 4.0, now):
                alerts.append(
                    self._make_alert("missile", "combat", "critical", "missile", "Missile.", "MISSILE")
                )

            hit_active = ann.get("hit") in ("MAJOR_FLASHING", "MINOR_FLASHING")
            if self._edge_trigger("hull_hit", cfg.msg_enabled("hull_hit") and hit_active, 5.0, now):
                alerts.append(
                    self._make_alert("hull_hit", "combat", "warning", "master_caution", "Hull impact.", "HULL HIT")
                )

            cool_active = ann.get("cool") in ("MAJOR_FLASHING", "MAJOR_ON", "MINOR_FLASHING")
            if self._edge_trigger("thermal", cfg.msg_enabled("thermal") and cool_active, 12.0, now):
                alerts.append(
                    self._make_alert("thermal", "combat", "caution", "master_caution", "Thermal warning.", "COOLER")
                )

            pwr_active = ann.get("pwr") in ("MAJOR_FLASHING", "MAJOR_ON")
            if self._edge_trigger("powerplant", cfg.msg_enabled("powerplant") and pwr_active, 12.0, now):
                alerts.append(
                    self._make_alert("powerplant", "combat", "warning", "master_warning", "Powerplant warning.", "POWER")
                )

            g_now = abs(float(vehicle.get("g_force") or 0.0))
            if self._edge_trigger("over_g", cfg.msg_enabled("over_g") and g_now >= cfg.over_g_threshold, 6.0, now):
                alerts.append(
                    self._make_alert("over_g", "combat", "warning", "master_caution", "Over G.", f"OVER-G {g_now:.1f}")
                )

            if cfg.msg_enabled("countermeasures"):
                cms = weapons.get("countermeasures") or []
                decoy = next((c for c in cms if c.get("type") == "DECOY"), None)
                if decoy is not None:
                    amt = int(decoy.get("amount", 0))
                    if amt <= 3 and not self._prev_cm_low:
                        self._prev_cm_low = True
                        if self._ready("countermeasures", 15.0, now):
                            txt = "Countermeasures empty." if amt == 0 else "Countermeasures low."
                            alerts.append(
                                self._make_alert("countermeasures", "combat", "caution", "master_caution", txt, f"CM {amt}")
                            )
                    elif amt > 5:
                        self._prev_cm_low = False

            # ── 3. Quadrant Shield Warnings ────────────────────────────────
            if cfg.msg_enabled("shield_quadrant"):
                sh = vehicle.get("shields") or {}
                faces = sh.get("faces") or []
                for idx, val in enumerate(faces[:4]):
                    if val <= 0.22 and idx not in self._prev_shield_warn:
                        self._prev_shield_warn.add(idx)
                        if self._ready(f"shield_face_{idx}", 7.0, now):
                            face_label = (
                                "Shield" if len(faces) == 1 else f"{SHIELD_FACE_NAMES[idx]} shield"
                            )
                            state_word = "down" if val <= 0.03 else "critical"
                            alerts.append(
                                self._make_alert(
                                    "shield_quadrant",
                                    "combat",
                                    "warning",
                                    "master_caution",
                                    f"{face_label} {state_word}.",
                                    f"{face_label.upper()} {int(val * 100)}%",
                                )
                            )
                    elif val >= 0.45:
                        self._prev_shield_warn.discard(idx)

            # ── 4. Quantum Travel Alerts ───────────────────────────────────
            if qt:
                qt_state = qt.get("state")
                if qt_state == "ALIGNING":
                    if (
                        cfg.msg_enabled("qt_aligned")
                        and float(qt.get("spool_ratio") or 0) >= 0.98
                        and float(qt.get("calibration_ratio") or 0) >= 0.98
                        and not self._qt_aligned_fired
                    ):
                        self._qt_aligned_fired = True
                        if self._ready("qt_aligned", 8.0, now):
                            alerts.append(
                                self._make_alert("qt_aligned", "navigation", "info", "info_pip", "Quantum drive aligned.", "QT ALIGNED")
                            )
                else:
                    self._qt_aligned_fired = False

                if qt_state == "TRAVELING":
                    eta = qt.get("eta_seconds")
                    if (
                        cfg.msg_enabled("qt_eta")
                        and eta is not None
                        and 0.5 < float(eta) <= cfg.qt_eta_warn_s
                        and not self._qt_eta_fired
                    ):
                        self._qt_eta_fired = True
                        if self._ready("qt_eta", 10.0, now):
                            dest = (qt.get("destination") or {}).get("display_name")
                            secs = int(round(float(eta)))
                            msg = (
                                f"Exiting Quantum at {dest} in {secs} seconds."
                                if dest
                                else f"Exiting Quantum in {secs} seconds."
                            )
                            alerts.append(
                                self._make_alert("qt_eta", "navigation", "info", "qt_chime", msg, f"QT ETA {secs}S")
                            )
                else:
                    self._qt_eta_fired = False

        # ── 5. Atmosphere & Environmental Hazards ──────────────────────────
        loco = actor.get("locomotion")
        env = actor.get("environment") or {}
        vitals = actor.get("vitals") or {}
        left_seat = (
            "ACTOR_LEAVE_SEAT" in events
            or (self._prev_locomotion == "SEATED" and loco in ("ON_FOOT", "EVA"))
        )

        if env:
            breathable = env.get("breathable", True)
            ext_temp = float(env.get("external_temp_c") or 20.0)
            rad = float(env.get("radiation_rate") or 0.0)

            hazardous = (
                (not breathable and cfg.msg_enabled("atmo_breathable"))
                or ((ext_temp <= -40.0 or ext_temp >= 55.0) and cfg.msg_enabled("atmo_temp"))
                or (rad >= 0.25 and cfg.msg_enabled("atmo_radiation"))
            )
            should_announce = left_seat or (loco in ("ON_FOOT", "EVA") and hazardous and not self._prev_env_warned)

            if should_announce and hazardous:
                parts: list[str] = []
                if not breathable and cfg.msg_enabled("atmo_breathable"):
                    parts.append("Non-breathable atmosphere.")
                if ext_temp <= -40.0 and cfg.msg_enabled("atmo_temp"):
                    parts.append(f"Extreme cold, minus {abs(int(round(ext_temp)))} degrees.")
                elif ext_temp >= 55.0 and cfg.msg_enabled("atmo_temp"):
                    parts.append(f"Extreme heat, {int(round(ext_temp))} degrees.")
                if rad >= 0.25 and cfg.msg_enabled("atmo_radiation"):
                    parts.append("Elevated ambient radiation.")
                if parts and self._ready("env_hazard", 15.0, now):
                    self._prev_env_warned = True
                    alerts.append(
                        self._make_alert(
                            "atmo_breathable",
                            "atmosphere",
                            "warning",
                            "master_caution",
                            "Warning. " + " ".join(parts),
                            "ATMO HAZARD",
                        )
                    )
            elif not hazardous:
                self._prev_env_warned = False

        self._prev_locomotion = loco

        # ── 6. Pilot Vitals (strict edge-triggered) ────────────────────────
        if vitals:
            o2 = vitals.get("oxygen")
            if self._edge_trigger("vitals_o2", cfg.msg_enabled("vitals_o2") and o2 is not None and o2 < 0.35, 20.0, now):
                alerts.append(
                    self._make_alert("vitals_o2", "atmosphere", "warning", "master_warning", f"Oxygen low, {int(o2 * 100)} percent.", f"O2 {int(o2 * 100)}%")
                )
            thirst = vitals.get("thirst")
            if self._edge_trigger("vitals_thirst", cfg.msg_enabled("vitals_thirst") and thirst is not None and thirst < 0.20, 60.0, now):
                alerts.append(
                    self._make_alert("vitals_thirst", "atmosphere", "caution", "info_pip", "Hydration low.", "THIRST LOW")
                )
            intox = int(vitals.get("intoxication_level") or 0)
            if self._edge_trigger("vitals_intox", cfg.msg_enabled("vitals_intox") and intox >= 2, 30.0, now):
                alerts.append(
                    self._make_alert("vitals_intox", "atmosphere", "caution", "master_caution", "Blood toxicity elevated.", "INTOX")
                )

        # ── 7. Jurisdiction, Armistice & CrimeStat ─────────────────────────
        loc_info = actor.get("location") or {}
        arm = loc_info.get("armistice_zone")
        jur = loc_info.get("jurisdiction")
        if cfg.msg_enabled("armistice") and self._prev_armistice is not None and arm is not None and arm != self._prev_armistice:
            if self._ready("armistice", 8.0, now):
                txt = "Entering armistice zone." if arm else "Leaving armistice zone."
                alerts.append(
                    self._make_alert("armistice", "navigation", "info", "info_pip", txt, "ARMISTICE" if arm else "WEAPONS FREE")
                )
        if arm is not None:
            self._prev_armistice = arm

        if cfg.msg_enabled("jurisdiction") and self._prev_jurisdiction is not None and jur != self._prev_jurisdiction and jur:
            if self._ready("jurisdiction", 12.0, now):
                alerts.append(
                    self._make_alert("jurisdiction", "navigation", "info", "info_pip", f"Entering {jur} jurisdiction.", jur.upper()[:16])
                )
        self._prev_jurisdiction = jur

        cs = int(actor.get("crime_stat") or 0)
        if cfg.msg_enabled("crime_stat") and cs > self._prev_crime_stat and self._ready("crime_stat", 10.0, now):
            alerts.append(
                self._make_alert("crime_stat", "navigation", "warning", "master_caution", f"CrimeStat level {cs}.", f"CS-{cs}")
            )
        self._prev_crime_stat = cs

        alerts.sort(key=lambda a: -a["priority"])
        return alerts
