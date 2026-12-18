"""20 Hz Star Citizen telemetry flight simulator for offline development and testing.

Produces realistic TelemetryFrame payloads matching sc.game.telemetry.v1 using real
location names and distances from the starmap catalog.
"""

from __future__ import annotations

import asyncio
import math
import time
from typing import AsyncIterator

from startrail.catalog import StarmapCatalog


SCENARIOS: dict[str, dict[str, str]] = {
    "nyx_ptu_tour": {
        "id": "nyx_ptu_tour",
        "name": "Nyx I PTU Approach & Planetary Patrol",
        "subtitle": "PSS Delta → Nyx I → Shubin FOE-759 → 35 km Atmospheric Loop & GPWS Landing",
        "system": "nyx",
        "ship": "RSI Zeus Mk II ES",
    },
    "stanton_cargo": {
        "id": "stanton_cargo",
        "name": "Stanton Cargo Run",
        "subtitle": "Lorville → Seraphim Station → Daymar Descent & GPWS Touchdown",
        "system": "stanton",
        "ship": "Drake Cutlass Black",
    },
    "pyro_sortie": {
        "id": "pyro_sortie",
        "name": "Pyro Combat & Hazard Landing",
        "subtitle": "Bloom → Pyro IV Dogfight (Missiles/Shields) → Adir Toxic Landing",
        "system": "pyro",
        "ship": "Anvil F7C-M Super Hornet",
    },
    "gpws_lowfly": {
        "id": "gpws_lowfly",
        "name": "microTech GPWS & Low-Fly Stress Test",
        "subtitle": "New Babbage Steep Sink-Rate, Gear Warning, Over-G & Touchdown",
        "system": "stanton",
        "ship": "Aegis Gladius",
    },
}


def _hier(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [{"id": i, "display_name": n} for i, n in pairs]


def _base_frame(
    seq: int,
    *,
    ship_name: str,
    ship_class: str,
    manufacturer: str,
    hierarchy: list[dict[str, str]],
    jurisdiction: str | None,
    armistice: bool,
    uec: int,
    shard: str = "EU-WEST-04B",
) -> dict:
    now_ms = int(time.time() * 1000)
    return {
        "source": "simulator",
        "timestamp_ms": now_ms,
        "sequence": seq,
        "game_time_unix_ms": now_ms,
        "game": {
            "state": "IN_GAME",
            "menu_open": False,
            "game_mode": "SC_Default",
            "debug": {
                "fps": 74.2 + math.sin(seq * 0.08) * 3.1,
                "frame_time_ms": 13.5,
                "gpu_ms": 11.2,
                "vram_used_mb": 10420,
                "ping_ms": 28.0,
                "packet_loss_pct": 0.0,
                "server_fps": 29.4 + math.cos(seq * 0.05) * 0.6,
                "server_hitches": 0,
                "shard_id": "pub-eu-04b",
                "shard_name": shard,
            },
        },
        "actor": {
            "player_name": "CMD_DEMO",
            "locomotion": "SEATED",
            "crew_role": "PILOT",
            "seat_name": "Pilot Seat",
            "uec_balance": uec,
            "crime_stat": 0,
            "location": {
                "hierarchy": hierarchy,
                "jurisdiction": jurisdiction,
                "armistice_zone": armistice,
            },
            "contract": None,
            "vitals": {
                "health": 1.0,
                "oxygen": 0.99,
                "hunger": 0.84,
                "thirst": 0.78,
                "body_temp_c": 37.0,
                "heart_rate": 72.0,
                "gravity": 1.0,
                "pressure_atm": 1.0,
                "intoxication_level": 0,
            },
            "environment": {
                "external_temp_c": 22.0,
                "radiation_rate": 0.0,
                "breathable": True,
            },
        },
        "vehicle": {
            "name": ship_name,
            "class_name": ship_class,
            "manufacturer": manufacturer,
            "lights_enabled": True,
            "health": 1.0,
            "master_mode": "NAV",
            "is_landed": False,
            "gear": "RETRACTED",
            "vtol": "RETRACTED",
            "speed": 0.0,
            "hydrogen_fuel": 0.92,
            "quantum_fuel": 0.88,
            "g_force": 1.0,
            "g_peak": 1.0,
            "boost_reserves": 1.0,
            "boost_engaged": False,
            "altitude": None,
            "radar_altitude": None,
            "vsi": 0.0,
            "atmospheric_density": 0.0,
            "heading": 45.0,
            "shields": {"level": 1.0, "faces": [1.0, 1.0, 1.0, 1.0]},
            "annunciators": {
                "pwr": "NOMINAL",
                "wpn": "NOMINAL",
                "thr": "NOMINAL",
                "shld": "NOMINAL",
                "cool": "NOMINAL",
                "qdrv": "NOMINAL",
                "radr": "NOMINAL",
                "prox": "NOMINAL",
                "hit": "NOMINAL",
                "misl": "NOMINAL",
            },
            "quantum": {
                "state": "IDLE",
                "spool_ratio": 0.0,
                "calibration_ratio": 0.0,
                "destination": None,
                "eta_seconds": None,
                "remaining_distance_m": None,
            },
        },
        "weapons": {
            "preset_name": "All Weapons",
            "countermeasures": [
                {"type": "DECOY", "amount": 24},
                {"type": "NOISE", "amount": 6},
            ],
        },
        "force_feedback": {"gunfire": 0.0, "stick_shaker": 0.0},
        "events": [],
    }


def _build_stanton_cargo_frame(t: float, seq: int, catalog: StarmapCatalog) -> dict:
    """75-second looping cargo tour: Lorville -> Seraphim -> Daymar Shubin SCD-1."""
    phase_t = t % 76.0
    uec = 1_248_500
    contract = {
        "revision": 1,
        "contract_id": "hauling_cov_410",
        "title": "Covalex Priority Freight: Hurston → Daymar",
        "giver_name": "Covalex Independent Contractors",
        "objective": "Deliver 12 SCU Medical Supplies to Shubin Mining Facility SCD-1",
        "objectives_completed": 1,
        "objectives_total": 3,
        "ends_at_unix_ms": None,
    }

    if phase_t < 10.0:
        # Phase 1: Takeoff and climb out of Lorville
        p = phase_t / 10.0
        alt = 12.0 + p * 4200.0
        ragl = max(0.0, p * 4100.0)
        f = _base_frame(
            seq,
            ship_name="Drake Cutlass Black",
            ship_class="DRAK_Cutlass_Black",
            manufacturer="Drake Interplanetary",
            hierarchy=_hier(("stanton", "Stanton"), ("hurston", "Hurston"), ("lorville", "Lorville")),
            jurisdiction="Hurston Dynamics",
            armistice=phase_t < 6.0,
            uec=uec,
        )
        v = f["vehicle"]
        v["is_landed"] = phase_t < 1.5
        v["gear"] = "DEPLOYED" if phase_t < 3.5 else "RETRACTED"
        v["vtol"] = "DEPLOYED" if phase_t < 4.5 else "RETRACTED"
        v["speed"] = 0.0 if phase_t < 1.5 else 65.0 + p * 340.0
        v["altitude"] = round(alt, 1)
        v["radar_altitude"] = round(ragl, 1)
        v["vsi"] = 0.0 if phase_t < 1.5 else round(45.0 + p * 220.0, 1)
        v["atmospheric_density"] = round(max(0.0, 1.15 * (1.0 - p)), 3)
        v["heading"] = round((118.0 + p * 22.0) % 360.0, 1)
        v["g_force"] = round(1.0 + p * 1.4, 2)
        v["g_peak"] = 2.4
        f["actor"]["contract"] = contract
        f["actor"]["environment"]["external_temp_c"] = 34.5
        return f

    if phase_t < 15.0:
        # Phase 2: Aligning Quantum to Seraphim Station
        p = (phase_t - 10.0) / 5.0
        f = _base_frame(
            seq,
            ship_name="Drake Cutlass Black",
            ship_class="DRAK_Cutlass_Black",
            manufacturer="Drake Interplanetary",
            hierarchy=_hier(("stanton", "Stanton"), ("hurston", "Hurston")),
            jurisdiction="Hurston Dynamics",
            armistice=False,
            uec=uec,
        )
        v = f["vehicle"]
        v["speed"] = 215.0
        v["heading"] = 264.0
        v["quantum"] = {
            "state": "ALIGNING",
            "spool_ratio": round(min(1.0, p * 1.3), 3),
            "calibration_ratio": round(min(1.0, p), 3),
            "destination": {"id": "seraphim_station", "display_name": "Seraphim Station"},
            "eta_seconds": None,
            "remaining_distance_m": 31_920_000_000.0,
        }
        f["actor"]["contract"] = contract
        return f

    if phase_t < 31.0:
        # Phase 3: Quantum Jump Hurston -> Seraphim Station (31.9 Gm)
        p = (phase_t - 15.0) / 16.0
        total_m = 31_920_000_000.0
        rem_m = max(0.0, total_m * (1.0 - p))
        eta = max(0.0, 16.0 * (1.0 - p))
        f = _base_frame(
            seq,
            ship_name="Drake Cutlass Black",
            ship_class="DRAK_Cutlass_Black",
            manufacturer="Drake Interplanetary",
            hierarchy=_hier(("stanton", "Stanton")),
            jurisdiction=None,
            armistice=False,
            uec=uec,
        )
        v = f["vehicle"]
        v["speed"] = 185_000_000.0
        v["quantum_fuel"] = round(0.88 - p * 0.14, 4)
        v["heading"] = 264.0
        v["quantum"] = {
            "state": "TRAVELING",
            "spool_ratio": 1.0,
            "calibration_ratio": 1.0,
            "destination": {"id": "seraphim_station", "display_name": "Seraphim Station"},
            "eta_seconds": round(eta, 1),
            "remaining_distance_m": round(rem_m, 1),
        }
        f["actor"]["contract"] = contract
        return f

    if phase_t < 39.0:
        # Phase 4: Arrive Seraphim Station, brief orbit & jump to Daymar
        p = (phase_t - 31.0) / 8.0
        in_qt = p > 0.45
        qt_p = max(0.0, (p - 0.45) / 0.55)
        f = _base_frame(
            seq,
            ship_name="Drake Cutlass Black",
            ship_class="DRAK_Cutlass_Black",
            manufacturer="Drake Interplanetary",
            hierarchy=_hier(("stanton", "Stanton"), ("crusader", "Crusader"), ("seraphim_station", "Seraphim Station"))
            if not in_qt
            else _hier(("stanton", "Stanton"), ("crusader", "Crusader")),
            jurisdiction="Crusader Industries",
            armistice=not in_qt,
            uec=uec,
        )
        v = f["vehicle"]
        v["quantum_fuel"] = round(0.74 - qt_p * 0.03, 4)
        v["speed"] = 140.0 if not in_qt else 42_000_000.0
        v["heading"] = 38.0
        if in_qt:
            v["quantum"] = {
                "state": "TRAVELING",
                "spool_ratio": 1.0,
                "calibration_ratio": 1.0,
                "destination": {"id": "daymar", "display_name": "Daymar"},
                "eta_seconds": round((1.0 - qt_p) * 4.4, 1),
                "remaining_distance_m": round((1.0 - qt_p) * 63_400_000.0, 1),
            }
        else:
            v["quantum"]["state"] = "COOLDOWN" if p < 0.25 else "ALIGNING"
            v["quantum"]["destination"] = {"id": "daymar", "display_name": "Daymar"}
        f["actor"]["contract"] = contract
        return f

    if phase_t < 66.0:
        # Phase 5: Controlled atmospheric descent & smooth flare at Shubin SCD-1 (Daymar)
        # Paced so 500, 200, 100, 50, 30, 20, 10m AGL each have clean ~1.5-2.5s spacing
        dt = phase_t - 39.0  # 0 .. 27s
        p = dt / 27.0
        if dt < 12.0:
            # 1200m -> 150m at moderate controlled descent (no false sink-rate spam!)
            f_p = dt / 12.0
            ragl = 1200.0 * ((1.0 - f_p) ** 1.35) + 150.0 * f_p
            vsi = -34.0 * (1.0 - f_p * 0.55)
        elif dt < 25.0:
            # Final approach flare: 150m -> 0m over 13 seconds (clean 100, 50, 30, 20, 10 callouts!)
            f_p = (dt - 12.0) / 13.0
            ragl = max(0.0, 150.0 * ((1.0 - f_p) ** 1.45))
            vsi = -150.0 * 1.45 * (max(0.01, 1.0 - f_p) ** 0.45) / 13.0
        else:
            ragl = 0.0
            vsi = 0.0
        alt = ragl + 145.0
        spd = max(0.0, 190.0 * (1.0 - p) + 10.0 * math.sin(p * math.pi))
        gear_down = ragl < 320.0
        landed = ragl < 1.0
        f = _base_frame(
            seq,
            ship_name="Drake Cutlass Black",
            ship_class="DRAK_Cutlass_Black",
            manufacturer="Drake Interplanetary",
            hierarchy=_hier(
                ("stanton", "Stanton"),
                ("crusader", "Crusader"),
                ("daymar", "Daymar"),
                ("shubin_scd1", "Shubin Mining Facility SCD-1"),
            ),
            jurisdiction="Crusader Industries",
            armistice=ragl < 600.0,
            uec=uec,
        )
        v = f["vehicle"]
        v["master_mode"] = "SCM"
        v["is_landed"] = landed
        v["gear"] = "DEPLOYED" if gear_down else "RETRACTED"
        v["vtol"] = "DEPLOYED" if ragl < 250.0 else "RETRACTED"
        v["speed"] = 0.0 if landed else round(spd, 1)
        v["altitude"] = round(alt, 1)
        v["radar_altitude"] = 0.0 if landed else round(ragl, 1)
        v["vsi"] = 0.0 if landed else round(vsi, 1)
        v["atmospheric_density"] = round(0.42 + p * 0.35, 3)
        v["heading"] = round((204.0 + math.sin(p * 4.0) * 14.0) % 360.0, 1)
        v["hydrogen_fuel"] = round(0.90 - p * 0.06, 4)
        v["quantum_fuel"] = 0.71
        v["g_force"] = round(0.35 + abs(vsi) * 0.015, 2)
        v["g_peak"] = 2.4
        f["actor"]["vitals"]["gravity"] = 0.34
        f["actor"]["environment"] = {
            "external_temp_c": 41.2,
            "radiation_rate": 0.02,
            "breathable": False,
        }
        f["actor"]["contract"] = contract
        return f

    # Phase 6: Landed at Shubin SCD-1, contract delivered (+45,000 aUEC!), disembark check
    disembarked = phase_t > 70.0
    f = _base_frame(
        seq,
        ship_name="Drake Cutlass Black",
        ship_class="DRAK_Cutlass_Black",
        manufacturer="Drake Interplanetary",
        hierarchy=_hier(
            ("stanton", "Stanton"),
            ("crusader", "Crusader"),
            ("daymar", "Daymar"),
            ("shubin_scd1", "Shubin Mining Facility SCD-1"),
        ),
        jurisdiction="Crusader Industries",
        armistice=True,
        uec=uec + 45_000,
    )
    f["actor"]["locomotion"] = "ON_FOOT" if disembarked else "SEATED"
    f["actor"]["vitals"]["gravity"] = 0.34
    f["actor"]["environment"] = {
        "external_temp_c": 41.2,
        "radiation_rate": 0.02,
        "breathable": False,
    }
    if 70.0 <= phase_t < 70.1:
        f["events"] = ["ACTOR_LEAVE_SEAT"]
    v = f["vehicle"]
    v["is_landed"] = True
    v["gear"] = "DEPLOYED"
    v["vtol"] = "DEPLOYED"
    v["altitude"] = 145.0
    v["radar_altitude"] = 0.0
    v["hydrogen_fuel"] = 0.84
    v["quantum_fuel"] = 0.71
    if disembarked:
        f["vehicle"] = None
    return f


def _build_pyro_sortie_frame(t: float, seq: int, catalog: StarmapCatalog) -> dict:
    """60-second Pyro combat & toxic moon landing sortie."""
    phase_t = t % 60.0
    uec = 892_400

    if phase_t < 14.0:
        # Quantum from Bloom to Pyro IV
        p = phase_t / 14.0
        f = _base_frame(
            seq,
            ship_name="Anvil F7C-M Super Hornet",
            ship_class="ANVL_Hornet_F7CM",
            manufacturer="Anvil Aerospace",
            hierarchy=_hier(("pyro", "Pyro"), ("bloom", "Bloom")) if p < 0.2 else _hier(("pyro", "Pyro")),
            jurisdiction=None,
            armistice=False,
            uec=uec,
            shard="US-EAST-PYRO-02",
        )
        v = f["vehicle"]
        v["speed"] = 210_000_000.0
        v["heading"] = 112.0
        v["quantum"] = {
            "state": "TRAVELING",
            "spool_ratio": 1.0,
            "calibration_ratio": 1.0,
            "destination": {"id": "pyro_iv", "display_name": "Pyro IV"},
            "eta_seconds": round((1.0 - p) * 14.0, 1),
            "remaining_distance_m": round((1.0 - p) * 52_150_000_000.0, 1),
        }
        return f

    if phase_t < 36.0:
        # Combat encounter around Pyro IV: missile lock, hull hits, quadrant shield drop, over-G
        p = (phase_t - 14.0) / 22.0
        f = _base_frame(
            seq,
            ship_name="Anvil F7C-M Super Hornet",
            ship_class="ANVL_Hornet_F7CM",
            manufacturer="Anvil Aerospace",
            hierarchy=_hier(("pyro", "Pyro"), ("pyro_v", "Pyro V"), ("pyro_iv", "Pyro IV")),
            jurisdiction=None,
            armistice=False,
            uec=uec,
            shard="US-EAST-PYRO-02",
        )
        v = f["vehicle"]
        v["master_mode"] = "SCM"
        v["speed"] = round(235.0 + math.sin(p * 12.0) * 65.0, 1)
        v["heading"] = round((112.0 + p * 540.0) % 360.0, 1)
        v["g_force"] = round(3.2 + abs(math.sin(p * 8.0)) * 4.6, 2)
        v["g_peak"] = 7.8
        v["boost_engaged"] = math.sin(p * 10.0) > 0.3
        v["boost_reserves"] = round(max(0.18, 0.95 - p * 0.65), 3)

        front_sh = max(0.12, 1.0 - p * 1.35) if p < 0.72 else 0.45
        back_sh = max(0.35, 1.0 - p * 0.5)
        v["shields"] = {
            "level": round((front_sh + back_sh + 0.85 + 0.80) / 4.0, 3),
            "faces": [round(front_sh, 3), round(back_sh, 3), 0.85, 0.80],
        }
        v["health"] = round(max(0.68, 1.0 - max(0.0, p - 0.35) * 0.5), 3)
        if 0.18 < p < 0.34:
            v["annunciators"]["misl"] = "MAJOR_FLASHING"
        if 0.42 < p < 0.56:
            v["annunciators"]["hit"] = "MAJOR_FLASHING"
            v["annunciators"]["shld"] = "MINOR_FLASHING"
        if p > 0.65:
            v["annunciators"]["cool"] = "MINOR_ON"
        f["weapons"]["countermeasures"][0]["amount"] = max(2, int(24 - p * 22))
        f["force_feedback"]["gunfire"] = 0.75 if (0.35 < p < 0.48) else 0.0
        f["actor"]["vitals"]["heart_rate"] = round(108.0 + p * 34.0, 0)
        return f

    # Descent & harsh landing on Adir (extreme cold + radiation + non-breathable)
    p = (phase_t - 36.0) / 24.0
    ragl = max(0.0, 950.0 * ((1.0 - min(1.0, p / 0.72)) ** 1.4)) if p < 0.72 else 0.0
    vsi = -58.0 * (1.0 - min(1.0, p / 0.72)) if ragl > 2.0 else 0.0
    on_foot = p > 0.80
    f = _base_frame(
        seq,
        ship_name="Anvil F7C-M Super Hornet",
        ship_class="ANVL_Hornet_F7CM",
        manufacturer="Anvil Aerospace",
        hierarchy=_hier(("pyro", "Pyro"), ("pyro_v", "Pyro V"), ("adir", "Adir")),
        jurisdiction=None,
        armistice=False,
        uec=uec + (28_000 if p > 0.5 else 0),
        shard="US-EAST-PYRO-02",
    )
    f["actor"]["locomotion"] = "ON_FOOT" if on_foot else "SEATED"
    f["actor"]["environment"] = {
        "external_temp_c": -84.6,
        "radiation_rate": 0.68,
        "breathable": False,
    }
    f["actor"]["vitals"]["gravity"] = 0.41
    f["actor"]["vitals"]["oxygen"] = 0.64 if on_foot else 0.92
    if 0.795 <= p < 0.805:
        f["events"] = ["ACTOR_LEAVE_SEAT"]
    v = f["vehicle"]
    v["master_mode"] = "SCM"
    v["is_landed"] = ragl <= 1.0
    v["gear"] = "DEPLOYED" if ragl < 220.0 else "RETRACTED"
    v["speed"] = 0.0 if ragl <= 1.0 else round(155.0 * (1.0 - min(1.0, p / 0.72)), 1)
    v["altitude"] = round(ragl + 410.0, 1)
    v["radar_altitude"] = round(ragl, 1)
    v["vsi"] = round(vsi, 1)
    v["atmospheric_density"] = 0.52
    v["heading"] = 318.0
    v["health"] = 0.74
    if on_foot:
        f["vehicle"] = None
    return f


def _build_gpws_lowfly_frame(t: float, seq: int, catalog: StarmapCatalog) -> dict:
    """42-second microTech GPWS stress test: steep dive, Pull Up, Too Low Gear, Over-G, touchdown."""
    phase_t = t % 42.0
    uec = 2_104_000

    f = _base_frame(
        seq,
        ship_name="Aegis Gladius",
        ship_class="AEGS_Gladius",
        manufacturer="Aegis Dynamics",
        hierarchy=_hier(
            ("stanton", "Stanton"),
            ("microtech", "microTech"),
            ("new_babbage", "New Babbage"),
        ),
        jurisdiction="microTech",
        armistice=phase_t > 32.0,
        uec=uec,
    )
    f["actor"]["environment"] = {
        "external_temp_c": -56.4,
        "radiation_rate": 0.01,
        "breathable": True,
    }
    v = f["vehicle"]
    v["master_mode"] = "SCM"
    v["atmospheric_density"] = 0.94

    if phase_t < 12.0:
        # Steep dive triggering SINK RATE / PULL UP
        p = phase_t / 12.0
        ragl = 1200.0 - p * 1120.0  # drops from 1200m to 80m fast
        v["radar_altitude"] = round(ragl, 1)
        v["altitude"] = round(ragl + 620.0, 1)
        v["vsi"] = round(-93.0, 1)
        v["speed"] = round(290.0 + p * 60.0, 1)
        v["heading"] = round((28.0 + p * 16.0) % 360.0, 1)
        v["g_force"] = 1.8
        v["gear"] = "RETRACTED"
        if ragl < 220.0:
            v["annunciators"]["prox"] = "MAJOR_FLASHING"
            f["force_feedback"]["stick_shaker"] = 0.85
    elif phase_t < 20.0:
        # High-G canyon pullout
        p = (phase_t - 12.0) / 8.0
        ragl = 80.0 + math.sin(p * math.pi) * 260.0
        v["radar_altitude"] = round(ragl, 1)
        v["altitude"] = round(ragl + 620.0, 1)
        v["vsi"] = round(math.cos(p * math.pi) * 85.0, 1)
        v["speed"] = round(310.0 - p * 120.0, 1)
        v["heading"] = round((44.0 + p * 110.0) % 360.0, 1)
        v["g_force"] = round(2.5 + math.sin(p * math.pi) * 5.1, 2)
        v["g_peak"] = 7.6
        v["gear"] = "RETRACTED"
    elif phase_t < 36.0:
        # Slow final approach (initially forgets gear -> TOO LOW GEAR, then drops gear & touches down)
        p = (phase_t - 20.0) / 16.0
        ragl = max(0.0, 220.0 * (1.0 - p))
        v["radar_altitude"] = round(ragl, 1)
        v["altitude"] = round(ragl + 620.0, 1)
        v["vsi"] = round(-13.8 if ragl > 0.5 else 0.0, 1)
        v["speed"] = round(max(0.0, 72.0 * (1.0 - p)), 1)
        v["heading"] = 154.0
        v["g_force"] = 1.0
        v["gear"] = "RETRACTED" if ragl > 95.0 else "DEPLOYED"
        v["is_landed"] = ragl <= 1.0
    else:
        # Resting on the ice outside New Babbage
        v["radar_altitude"] = 0.0
        v["altitude"] = 620.0
        v["vsi"] = 0.0
        v["speed"] = 0.0
        v["heading"] = 154.0
        v["gear"] = "DEPLOYED"
        v["is_landed"] = True

    return f


def _build_nyx_ptu_tour_frame(t: float, seq: int, catalog: StarmapCatalog) -> dict:
    """76-second Nyx PTU exploration loop:
    PSS Delta (Keeger Belt) -> QT to Nyx I -> Spline Jump to Shubin Complex FOE-759 ->
    35 km curved atmospheric flight around Nyx I -> smooth GPWS touchdown.
    """
    phase_t = t % 76.0
    uec = 1_640_200
    contract = {
        "revision": 1,
        "contract_id": "nyx_survey_500",
        "title": "Nyx I Atmospheric Survey & Outpost Recon",
        "giver_name": "People's Alliance Logistics",
        "objective": "Survey ridge corridor from Shubin Complex FOE-759 toward Nam's Hub",
        "objectives_completed": 1 if phase_t < 62.0 else 2,
        "objectives_total": 2,
        "ends_at_unix_ms": None,
    }

    if phase_t < 7.0:
        # Phase 1: Undock from People's Service Station Delta in Keeger Belt & spool QT
        p = phase_t / 7.0
        f = _base_frame(
            seq,
            ship_name="RSI Zeus Mk II ES",
            ship_class="RSI_Zeus_ES",
            manufacturer="Roberts Space Industries",
            hierarchy=_hier(("nyx", "Nyx"), ("pss_delta", "People's Service Station Delta")),
            jurisdiction="People's Alliance",
            armistice=p < 0.55,
            uec=uec,
            shard="EU-PTU-500-01",
        )
        v = f["vehicle"]
        v["is_landed"] = p < 0.2
        v["gear"] = "DEPLOYED" if p < 0.35 else "RETRACTED"
        v["speed"] = 0.0 if p < 0.2 else round(80.0 + p * 180.0, 1)
        v["heading"] = 18.0
        v["quantum"] = {
            "state": "ALIGNING" if p > 0.35 else "IDLE",
            "spool_ratio": round(min(1.0, max(0.0, (p - 0.3) * 1.6)), 3),
            "calibration_ratio": round(min(1.0, max(0.0, (p - 0.35) * 1.55)), 3),
            "destination": {"id": "nyx_i", "display_name": "Nyx I"},
            "eta_seconds": None,
            "remaining_distance_m": 45_700_000_000.0,
        }
        f["actor"]["contract"] = contract
        return f

    if phase_t < 19.0:
        # Phase 2: Quantum Jump PSS Delta -> Nyx I (45.7 Gm across Keeger Belt & Glaciem Ring)
        p = (phase_t - 7.0) / 12.0
        total_m = 45_700_000_000.0
        f = _base_frame(
            seq,
            ship_name="RSI Zeus Mk II ES",
            ship_class="RSI_Zeus_ES",
            manufacturer="Roberts Space Industries",
            hierarchy=_hier(("nyx", "Nyx")),
            jurisdiction=None,
            armistice=False,
            uec=uec,
            shard="EU-PTU-500-01",
        )
        v = f["vehicle"]
        v["speed"] = 240_000_000.0
        v["quantum_fuel"] = round(0.92 - p * 0.16, 4)
        v["heading"] = 18.0
        v["quantum"] = {
            "state": "TRAVELING",
            "spool_ratio": 1.0,
            "calibration_ratio": 1.0,
            "destination": {"id": "nyx_i", "display_name": "Nyx I"},
            "eta_seconds": round(max(0.0, 12.0 * (1.0 - p)), 1),
            "remaining_distance_m": round(max(0.0, total_m * (1.0 - p)), 1),
        }
        f["actor"]["contract"] = contract
        return f

    if phase_t < 27.0:
        # Phase 3: Arrive in Nyx I orbit & Orbital Spline Jump down to Shubin Complex FOE-759
        p = (phase_t - 19.0) / 8.0
        in_spline = p > 0.35
        sp = max(0.0, (p - 0.35) / 0.65)
        f = _base_frame(
            seq,
            ship_name="RSI Zeus Mk II ES",
            ship_class="RSI_Zeus_ES",
            manufacturer="Roberts Space Industries",
            hierarchy=_hier(("nyx", "Nyx"), ("nyx_i", "Nyx I")),
            jurisdiction=None,
            armistice=False,
            uec=uec,
            shard="EU-PTU-500-01",
        )
        v = f["vehicle"]
        v["quantum_fuel"] = round(0.76 - sp * 0.02, 4)
        v["speed"] = 160.0 if not in_spline else 18_000_000.0
        v["heading"] = 142.0
        v["quantum"] = {
            "state": "TRAVELING" if in_spline else "ALIGNING",
            "spool_ratio": 1.0,
            "calibration_ratio": 1.0 if in_spline else round(min(1.0, p * 2.8), 3),
            "destination": {"id": "shubin_foe_759", "display_name": "Shubin Complex FOE-759"},
            "eta_seconds": round((1.0 - sp) * 5.2, 1) if in_spline else None,
            "remaining_distance_m": round((1.0 - sp) * 1_450_000.0, 1) if in_spline else 1_450_000.0,
        }
        f["actor"]["contract"] = contract
        return f

    if phase_t < 64.0:
        # Phase 4: Extended planetary atmospheric flight around Nyx I (37s, ~35 km curved aviation path!)
        # Curves gracefully East -> South-East -> West -> North-West loop, climbs & descends cleanly
        dt = phase_t - 27.0  # 0 .. 37s
        p = dt / 37.0

        # Smooth sweeping S-curve aviation patrol (~12 km span across Nyx I ridges, START -> LDG well separated!)
        if dt < 24.0:
            lp = dt / 24.0
            hdg = (42.0 + math.sin(lp * math.pi * 1.65) * 78.0 + lp * 48.0) % 360.0
            # Altitude profile: descends from 3400m -> low canyon pass at 320m -> climbs to 2600m -> approach 900m
            ragl = 320.0 + 2600.0 * ((1.0 - lp) ** 1.9) + 1950.0 * math.sin(lp * math.pi * 1.5) ** 2
            vsi = -32.0 * (1.0 - lp) + math.cos(lp * math.pi * 3.0) * 32.0
            spd = 420.0 - lp * 90.0 + math.sin(lp * math.pi * 2.0) * 55.0
            gear_down = False
            landed = False
        else:
            # Final 13s smooth GPWS landing flare: 900m -> 0m (clean 500, 200, 100, 50, 30, 20, 10!)
            fp = (dt - 24.0) / 13.0
            hdg = (112.0 + fp * 35.0) % 360.0
            ragl = max(0.0, 900.0 * ((1.0 - fp) ** 1.85))
            vsi = -900.0 * 1.85 * (max(0.01, 1.0 - fp) ** 0.85) / 13.0 if ragl > 1.0 else 0.0
            spd = max(0.0, 185.0 * (1.0 - fp))
            gear_down = ragl < 260.0
            landed = ragl < 1.2

        f = _base_frame(
            seq,
            ship_name="RSI Zeus Mk II ES",
            ship_class="RSI_Zeus_ES",
            manufacturer="Roberts Space Industries",
            hierarchy=_hier(
                ("nyx", "Nyx"),
                ("nyx_i", "Nyx I"),
                ("shubin_foe_759", "Shubin Complex FOE-759"),
            ),
            jurisdiction=None,
            armistice=False,
            uec=uec,
            shard="EU-PTU-500-01",
        )
        v = f["vehicle"]
        v["master_mode"] = "SCM"
        v["is_landed"] = landed
        v["gear"] = "DEPLOYED" if gear_down else "RETRACTED"
        v["vtol"] = "DEPLOYED" if ragl < 220.0 else "RETRACTED"
        v["speed"] = 0.0 if landed else round(spd, 1)
        v["altitude"] = round(ragl + 380.0, 1)
        v["radar_altitude"] = 0.0 if landed else round(ragl, 1)
        v["vsi"] = 0.0 if landed else round(vsi, 1)
        v["atmospheric_density"] = round(0.78 + (1.0 - min(1.0, ragl / 5000.0)) * 0.42, 3)
        v["heading"] = round(hdg, 1)
        v["hydrogen_fuel"] = round(0.91 - p * 0.08, 4)
        v["quantum_fuel"] = 0.74
        v["g_force"] = round(1.0 + abs(math.sin(p * 6.0)) * 1.8, 2)
        v["g_peak"] = 3.1
        f["actor"]["vitals"]["gravity"] = 0.86
        f["actor"]["environment"] = {
            "external_temp_c": -48.5,
            "radiation_rate": 0.04,
            "breathable": False,
        }
        f["actor"]["contract"] = contract
        return f

    # Phase 5: Landed at Shubin Complex FOE-759 on Nyx I (+62,000 aUEC survey payout!)
    on_foot = phase_t > 69.0
    f = _base_frame(
        seq,
        ship_name="RSI Zeus Mk II ES",
        ship_class="RSI_Zeus_ES",
        manufacturer="Roberts Space Industries",
        hierarchy=_hier(
            ("nyx", "Nyx"),
            ("nyx_i", "Nyx I"),
            ("shubin_foe_759", "Shubin Complex FOE-759"),
        ),
        jurisdiction=None,
        armistice=False,
        uec=uec + 62_000,
        shard="EU-PTU-500-01",
    )
    f["actor"]["locomotion"] = "ON_FOOT" if on_foot else "SEATED"
    f["actor"]["vitals"]["gravity"] = 0.86
    f["actor"]["environment"] = {
        "external_temp_c": -48.5,
        "radiation_rate": 0.04,
        "breathable": False,
    }
    if 69.0 <= phase_t < 69.1:
        f["events"] = ["ACTOR_LEAVE_SEAT"]
    v = f["vehicle"]
    v["is_landed"] = True
    v["gear"] = "DEPLOYED"
    v["vtol"] = "DEPLOYED"
    v["altitude"] = 380.0
    v["radar_altitude"] = 0.0
    v["hydrogen_fuel"] = 0.83
    v["quantum_fuel"] = 0.74
    if on_foot:
        f["vehicle"] = None
    return f


async def stream_simulated_telemetry(
    get_scenario: callable,
    catalog: StarmapCatalog,
    stop_event: asyncio.Event,
) -> AsyncIterator[dict]:
    """Yield realistic 20 Hz telemetry frames for the currently selected scenario."""
    seq = 1
    start_t = time.monotonic()
    last_scenario = get_scenario()

    while not stop_event.is_set():
        scenario = get_scenario()
        if scenario != last_scenario:
            start_t = time.monotonic()
            last_scenario = scenario
        elapsed = time.monotonic() - start_t

        if scenario == "nyx_ptu_tour":
            frame = _build_nyx_ptu_tour_frame(elapsed, seq, catalog)
        elif scenario == "pyro_sortie":
            frame = _build_pyro_sortie_frame(elapsed, seq, catalog)
        elif scenario == "gpws_lowfly":
            frame = _build_gpws_lowfly_frame(elapsed, seq, catalog)
        else:
            frame = _build_stanton_cargo_frame(elapsed, seq, catalog)

        seq += 1
        yield frame
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=0.05)  # 20 Hz
        except asyncio.TimeoutError:
            pass
