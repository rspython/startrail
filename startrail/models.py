"""Normalized telemetry frame conversion from CIG's official protobuf messages."""

from __future__ import annotations

import time
from typing import Any

from startrail.proto import types_pb2


_DEPLOYMENT_MAP = {
    types_pb2.VEHICLE_COMPONENT_DEPLOYMENT_STATE_RETRACTED: "RETRACTED",
    types_pb2.VEHICLE_COMPONENT_DEPLOYMENT_STATE_DEPLOYING: "DEPLOYING",
    types_pb2.VEHICLE_COMPONENT_DEPLOYMENT_STATE_DEPLOYED: "DEPLOYED",
    types_pb2.VEHICLE_COMPONENT_DEPLOYMENT_STATE_RETRACTING: "RETRACTING",
}

_MASTER_MODE_MAP = {
    types_pb2.VEHICLE_MASTER_MODE_NAVIGATION: "NAV",
    types_pb2.VEHICLE_MASTER_MODE_SCM: "SCM",
    types_pb2.VEHICLE_MASTER_MODE_STEALTH: "STEALTH",
}

_QT_STATE_MAP = {
    types_pb2.QUANTUM_TRAVEL_STATE_OFF: "OFF",
    types_pb2.QUANTUM_TRAVEL_STATE_IDLE: "IDLE",
    types_pb2.QUANTUM_TRAVEL_STATE_ALIGNING: "ALIGNING",
    types_pb2.QUANTUM_TRAVEL_STATE_TRAVELING: "TRAVELING",
    types_pb2.QUANTUM_TRAVEL_STATE_COOLDOWN: "COOLDOWN",
}

_LOCOMOTION_MAP = {
    types_pb2.ACTOR_LOCOMOTION_STATE_ON_FOOT: "ON_FOOT",
    types_pb2.ACTOR_LOCOMOTION_STATE_EVA: "EVA",
    types_pb2.ACTOR_LOCOMOTION_STATE_SEATED: "SEATED",
}

_CREW_ROLE_MAP = {
    types_pb2.ACTOR_CREW_ROLE_PILOT: "PILOT",
    types_pb2.ACTOR_CREW_ROLE_GUNNER: "GUNNER",
    types_pb2.ACTOR_CREW_ROLE_CREW: "CREW",
}

_ANNUNCIATOR_MAP = {
    types_pb2.VehicleAnnunciator.ANNUNCIATOR_STATE_NOMINAL: "NOMINAL",
    types_pb2.VehicleAnnunciator.ANNUNCIATOR_STATE_OFF: "OFF",
    types_pb2.VehicleAnnunciator.ANNUNCIATOR_STATE_MINOR_FLASHING: "MINOR_FLASHING",
    types_pb2.VehicleAnnunciator.ANNUNCIATOR_STATE_MINOR_ON: "MINOR_ON",
    types_pb2.VehicleAnnunciator.ANNUNCIATOR_STATE_MAJOR_FLASHING: "MAJOR_FLASHING",
    types_pb2.VehicleAnnunciator.ANNUNCIATOR_STATE_MAJOR_ON: "MAJOR_ON",
}

_EVENT_MAP = {
    types_pb2.GameEvent.GAME_EVENT_TYPE_ACTOR_SPAWN: "ACTOR_SPAWN",
    types_pb2.GameEvent.GAME_EVENT_TYPE_ACTOR_DEAD: "ACTOR_DEAD",
    types_pb2.GameEvent.GAME_EVENT_TYPE_ACTOR_ENTER_SEAT: "ACTOR_ENTER_SEAT",
    types_pb2.GameEvent.GAME_EVENT_TYPE_ACTOR_LEAVE_SEAT: "ACTOR_LEAVE_SEAT",
    types_pb2.GameEvent.GAME_EVENT_TYPE_ACTOR_RESPAWN: "ACTOR_RESPAWN",
    types_pb2.GameEvent.GAME_EVENT_TYPE_ACTOR_DOWNED: "ACTOR_DOWNED",
}

_GAME_STATE_MAP = {
    types_pb2.GAME_STATE_FRONT_END: "FRONT_END",
    types_pb2.GAME_STATE_LOADING: "LOADING",
    types_pb2.GAME_STATE_IN_GAME: "IN_GAME",
}


def _gauge_ratio(g: Any) -> float | None:
    if not g or g.max <= 0:
        return None
    return max(0.0, min(1.0, float(g.current) / float(g.max)))


def proto_to_frame(resp: Any, source: str = "live") -> dict[str, Any]:
    """Convert a sc.game.telemetry.v1.TelemetryStreamResponse protobuf to a normalized dict."""
    now_ms = int(time.time() * 1000)
    header = resp.header if resp.HasField("header") else None

    frame: dict[str, Any] = {
        "source": source,
        "timestamp_ms": now_ms,
        "sequence": int(header.sequence) if header else 0,
        "game_time_unix_ms": int(header.game_time_unix_ms) if header else now_ms,
        "game": None,
        "actor": None,
        "vehicle": None,
        "weapons": None,
        "force_feedback": None,
        "events": [],
    }

    if resp.HasField("game"):
        g = resp.game
        debug = None
        if g.HasField("debug"):
            dbg = g.debug
            debug = {
                "fps": round(float(dbg.fps), 1),
                "frame_time_ms": round(float(dbg.frame_time_ms), 1),
                "gpu_ms": round(float(dbg.gpu_ms), 1) if dbg.HasField("gpu_ms") else None,
                "vram_used_mb": int(dbg.vram.used_mb) if dbg.HasField("vram") else None,
                "ping_ms": round(float(dbg.network.ping_ms), 0) if dbg.HasField("network") else None,
                "packet_loss_pct": round(float(dbg.network.packet_loss_percent), 1)
                if dbg.HasField("network")
                else None,
                "server_fps": round(float(dbg.server.fps), 1) if dbg.HasField("server") else None,
                "server_hitches": int(dbg.server.hitch_count) if dbg.HasField("server") else None,
                "shard_id": dbg.shard_id if dbg.HasField("shard_id") else None,
                "shard_name": dbg.shard_name if dbg.HasField("shard_name") else None,
            }
        frame["game"] = {
            "state": _GAME_STATE_MAP.get(g.state, "UNSPECIFIED"),
            "menu_open": bool(g.menu_open),
            "game_mode": g.game_mode,
            "debug": debug,
        }

    if resp.HasField("actor"):
        a = resp.actor
        st = a.state if a.HasField("state") else None
        vt = a.vitals if a.HasField("vitals") else None
        env = a.environment if a.HasField("environment") else None

        location = None
        if st and st.HasField("location"):
            loc = st.location
            location = {
                "hierarchy": [
                    {"id": n.id, "display_name": n.display_name} for n in loc.hierarchy
                ],
                "jurisdiction": loc.jurisdiction.display_name
                if loc.HasField("jurisdiction") and loc.jurisdiction.display_name
                else None,
                "armistice_zone": bool(loc.armistice_zone),
            }

        contract = None
        if st and st.HasField("tracked_contract"):
            tc = st.tracked_contract
            if tc.HasField("details"):
                cd = tc.details
                contract = {
                    "revision": int(tc.revision),
                    "contract_id": cd.contract_id,
                    "title": cd.title,
                    "giver_name": cd.giver_name,
                    "objective": cd.current_objective.text
                    if cd.HasField("current_objective")
                    else None,
                    "objectives_completed": int(cd.objectives_completed),
                    "objectives_total": int(cd.objectives_total),
                    "ends_at_unix_ms": int(cd.ends_at_unix_ms)
                    if cd.HasField("ends_at_unix_ms")
                    else None,
                }
            else:
                contract = {"revision": int(tc.revision), "delta_only": True}

        frame["actor"] = {
            "player_name": st.player_name if st else "",
            "locomotion": _LOCOMOTION_MAP.get(st.locomotion, "UNSPECIFIED") if st else "UNSPECIFIED",
            "crew_role": _CREW_ROLE_MAP.get(st.crew_role, "UNSPECIFIED") if st else "UNSPECIFIED",
            "seat_name": st.seat_name if st else "",
            "uec_balance": int(st.uec_balance) if st else 0,
            "crime_stat": int(st.crime_stat) if st else 0,
            "location": location,
            "contract": contract,
            "vitals": {
                "health": _gauge_ratio(vt.health) if vt and vt.HasField("health") else None,
                "oxygen": _gauge_ratio(vt.oxygen) if vt and vt.HasField("oxygen") else None,
                "hunger": _gauge_ratio(vt.hunger) if vt and vt.HasField("hunger") else None,
                "thirst": _gauge_ratio(vt.thirst) if vt and vt.HasField("thirst") else None,
                "body_temp_c": round(float(vt.body_temperature.current), 1)
                if vt and vt.HasField("body_temperature")
                else None,
                "heart_rate": round(float(vt.heart_rate), 0) if vt else None,
                "gravity": round(float(vt.gravity), 2) if vt else None,
                "pressure_atm": round(float(vt.pressure), 2) if vt else None,
                "intoxication_level": int(vt.intoxication_level) if vt else 0,
            }
            if vt
            else None,
            "environment": {
                "external_temp_c": round(float(env.external_temperature), 1),
                "radiation_rate": round(float(env.ambient_radiation_rate), 3),
                "breathable": bool(env.breathable_atmosphere),
            }
            if env
            else None,
        }

    if resp.HasField("vehicle") and resp.vehicle.HasField("state"):
        vs = resp.vehicle.state
        fl = vs.flight if vs.HasField("flight") else None
        fl_st = fl.state if fl and fl.HasField("state") else None
        fl_in = fl.instruments if fl and fl.HasField("instruments") else None
        ann = vs.annunciators if vs.HasField("annunciators") else None
        sh = vs.shields if vs.HasField("shields") else None
        qt = vs.quantum_travel if vs.HasField("quantum_travel") else None
        mm = vs.master_mode if vs.HasField("master_mode") else None

        is_landed_val = bool(fl_st.is_landed) if fl_st else False

        alt_val = None
        if fl_in and fl_in.HasField("altitude"):
            raw_alt = float(fl_in.altitude)
            if raw_alt < 999_999.0 and raw_alt > -50_000.0:
                alt_val = round(raw_alt, 1)

        radar_alt = None
        if fl_in:
            raw_ragl = float(fl_in.radar_altitude)
            # In live SC telemetry, radar_altitude defaults to 0.0 above ~500m AGL or in space
            # when the radar altimeter has no ground return — ignore 0.0 when airborne!
            if 0.0 <= raw_ragl < 999_999.0:
                if raw_ragl > 0.05 or is_landed_val or (alt_val is not None and alt_val <= 60.0):
                    radar_alt = round(raw_ragl, 1)

        frame["vehicle"] = {
            "name": vs.name or vs.class_name,
            "class_name": vs.class_name,
            "manufacturer": vs.manufacturer,
            "lights_enabled": bool(vs.lights_enabled),
            "health": round(float(vs.health), 3) if vs.HasField("health") else None,
            "master_mode": _MASTER_MODE_MAP.get(mm.mode, "UNSPECIFIED") if mm else None,
            "is_landed": is_landed_val,
            "gear": _DEPLOYMENT_MAP.get(fl_st.gear, "UNSPECIFIED")
            if fl_st and fl_st.HasField("gear")
            else None,
            "vtol": _DEPLOYMENT_MAP.get(fl_st.vtol, "UNSPECIFIED")
            if fl_st and fl_st.HasField("vtol")
            else None,
            "speed": round(float(fl_in.speed), 1) if fl_in else 0.0,
            "hydrogen_fuel": round(float(fl_in.hydrogen_fuel), 4) if fl_in else None,
            "quantum_fuel": round(float(fl_in.quantum_fuel), 4)
            if fl_in and fl_in.HasField("quantum_fuel")
            else None,
            "g_force": round(float(fl_in.g_meter.current), 2)
            if fl_in and fl_in.HasField("g_meter")
            else 0.0,
            "g_peak": round(float(fl_in.g_meter.max), 2)
            if fl_in and fl_in.HasField("g_meter")
            else 0.0,
            "boost_reserves": round(float(fl_in.boost.reserves), 3)
            if fl_in and fl_in.HasField("boost")
            else None,
            "boost_engaged": bool(fl_in.boost.engaged)
            if fl_in and fl_in.HasField("boost")
            else False,
            "altitude": alt_val,
            "radar_altitude": radar_alt,
            "vsi": round(float(fl_in.vertical_speed_indicator), 1) if fl_in else 0.0,
            "atmospheric_density": round(float(fl_in.atmospheric_density), 3) if fl_in else 0.0,
            "heading": round(float(fl_in.heading), 1) if fl_in else 0.0,
            "shields": {
                "level": round(float(sh.level), 3),
                "faces": [round(float(f), 3) for f in sh.faces],
            }
            if sh
            else None,
            "annunciators": {
                "pwr": _ANNUNCIATOR_MAP.get(ann.pwr, "NOMINAL"),
                "wpn": _ANNUNCIATOR_MAP.get(ann.wpn, "NOMINAL"),
                "thr": _ANNUNCIATOR_MAP.get(ann.thr, "NOMINAL"),
                "shld": _ANNUNCIATOR_MAP.get(ann.shld, "NOMINAL"),
                "cool": _ANNUNCIATOR_MAP.get(ann.cool, "NOMINAL"),
                "qdrv": _ANNUNCIATOR_MAP.get(ann.qdrv, "NOMINAL"),
                "radr": _ANNUNCIATOR_MAP.get(ann.radr, "NOMINAL"),
                "prox": _ANNUNCIATOR_MAP.get(ann.prox, "NOMINAL"),
                "hit": _ANNUNCIATOR_MAP.get(ann.hit, "NOMINAL"),
                "misl": _ANNUNCIATOR_MAP.get(ann.misl, "NOMINAL"),
            }
            if ann
            else None,
            "quantum": {
                "state": _QT_STATE_MAP.get(qt.state, "OFF"),
                "spool_ratio": round(float(qt.spool_ratio), 3),
                "calibration_ratio": round(float(qt.calibration_ratio), 3),
                "destination": {
                    "id": qt.destination.id,
                    "display_name": qt.destination.display_name,
                }
                if qt.HasField("destination") and qt.destination.display_name
                else None,
                "eta_seconds": round(float(qt.eta_seconds), 1)
                if qt.HasField("eta_seconds")
                else None,
                "remaining_distance_m": float(qt.remaining_distance_m)
                if qt.HasField("remaining_distance_m")
                else None,
            }
            if qt
            else None,
        }

    if resp.HasField("weapons"):
        wf = resp.weapons
        frame["weapons"] = {
            "preset_name": wf.preset_name,
            "countermeasures": [
                {
                    "type": "DECOY"
                    if cm.type == types_pb2.Countermeasures.COUNTERMEASURE_TYPE_DECOY
                    else "NOISE",
                    "amount": int(cm.amount),
                }
                for cm in wf.countermeasures
            ],
        }

    if resp.HasField("force_feedback"):
        ff = resp.force_feedback
        frame["force_feedback"] = {
            "gunfire": round(float(ff.gunfire), 3),
            "stick_shaker": round(float(ff.stick_shaker), 3),
        }

    if resp.HasField("events"):
        frame["events"] = [
            _EVENT_MAP.get(ev.type, "UNSPECIFIED") for ev in resp.events.events
        ]

    return frame
