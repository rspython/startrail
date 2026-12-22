"""Automated verification tests for StarTrail."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from startrail.catalog import StarmapCatalog
from startrail.config import CoPilotConfig
from startrail.copilot import CoPilotEngine
from startrail.models import proto_to_frame
from startrail.proto import api_pb2, types_pb2
from startrail.simulator import (
    _build_gpws_lowfly_frame,
    _build_nyx_ptu_tour_frame,
    _build_pyro_sortie_frame,
    _build_stanton_cargo_frame,
)
from startrail.storage import FlightRecorder


def test_proto_to_frame_conversion() -> None:
    resp = api_pb2.TelemetryStreamResponse(
        header=types_pb2.FrameHeader(sequence=42, game_time_unix_ms=1700000000000),
        actor=types_pb2.ActorFrame(
            state=types_pb2.ActorState(
                player_name="TestPilot",
                locomotion=types_pb2.ACTOR_LOCOMOTION_STATE_SEATED,
                uec_balance=500_000,
                crime_stat=1,
                location=types_pb2.ActorLocation(
                    hierarchy=[
                        types_pb2.LocationName(id="stanton", display_name="Stanton"),
                        types_pb2.LocationName(id="hurston", display_name="Hurston"),
                        types_pb2.LocationName(id="lorville", display_name="Lorville"),
                    ],
                    jurisdiction=types_pb2.LocationName(id="hd", display_name="Hurston Dynamics"),
                    armistice_zone=True,
                ),
            ),
            environment=types_pb2.ActorEnvironment(
                external_temperature=-62.5,
                ambient_radiation_rate=0.45,
                breathable_atmosphere=False,
            ),
        ),
        vehicle=types_pb2.VehicleFrame(
            state=types_pb2.VehicleState(
                name="Drake Cutlass Black",
                class_name="DRAK_Cutlass_Black",
                health=0.91,
                flight=types_pb2.VehicleFlight(
                    state=types_pb2.VehicleFlightState(
                        is_landed=False,
                        gear=types_pb2.VEHICLE_COMPONENT_DEPLOYMENT_STATE_RETRACTED,
                    ),
                    instruments=types_pb2.VehicleFlightInstruments(
                        speed=120.5,
                        hydrogen_fuel=0.82,
                        quantum_fuel=0.65,
                        radar_altitude=140.0,
                        vertical_speed_indicator=-18.0,
                        heading=215.0,
                    ),
                ),
                shields=types_pb2.VehicleShields(level=0.75, faces=[0.2, 0.9, 0.95, 0.95]),
                quantum_travel=types_pb2.VehicleQuantumTravel(
                    state=types_pb2.QUANTUM_TRAVEL_STATE_TRAVELING,
                    destination=types_pb2.LocationName(id="daymar", display_name="Daymar"),
                    eta_seconds=9.0,
                    remaining_distance_m=15_000_000_000.0,
                ),
            )
        ),
    )

    frame = proto_to_frame(resp, source="live")
    assert frame["sequence"] == 42
    assert frame["actor"]["player_name"] == "TestPilot"
    assert frame["actor"]["uec_balance"] == 500_000
    assert frame["actor"]["location"]["armistice_zone"] is True
    assert frame["actor"]["environment"]["breathable"] is False
    assert frame["vehicle"]["name"] == "Drake Cutlass Black"
    assert frame["vehicle"]["radar_altitude"] == 140.0
    assert frame["vehicle"]["shields"]["faces"][0] == 0.2
    assert frame["vehicle"]["quantum"]["destination"]["display_name"] == "Daymar"


def test_starmap_catalog_matching() -> None:
    catalog = StarmapCatalog()
    assert len(catalog.locations) > 500
    assert "stanton" in catalog.systems
    assert "pyro" in catalog.systems

    lorville = catalog.match_hierarchy(
        [
            {"id": "stanton", "display_name": "Stanton"},
            {"id": "hurston", "display_name": "Hurston"},
            {"id": "lorville", "display_name": "Lorville"},
        ]
    )
    assert lorville is not None
    assert lorville["name"] == "Lorville"
    assert lorville["system"] == "stanton"

    seraphim = catalog.match_name("Seraphim Station", system_hint="stanton")
    assert seraphim is not None
    assert seraphim["name"] == "Seraphim Station"

    adir = catalog.match_name("Adir", system_hint="pyro")
    assert adir is not None
    assert adir["system"] == "pyro"


def test_copilot_gpws_and_hazard_alerts() -> None:
    catalog = StarmapCatalog()
    engine = CoPilotEngine(CoPilotConfig())

    # Run through the microTech GPWS stress scenario and collect fired alerts
    fired_badges: set[str] = set()
    for step in range(42 * 5):
        t = step * 0.2
        frame = _build_gpws_lowfly_frame(t, step + 1, catalog)
        for a in engine.evaluate(frame):
            fired_badges.add(a["badge"])

    assert "PULL UP" in fired_badges
    assert "TOO LOW GEAR" in fired_badges
    assert any(b.startswith("OVER-G") for b in fired_badges)
    assert "TOUCHDOWN" in fired_badges

    # Run through Pyro sortie for missiles, quadrant shield, and toxic atmosphere
    engine.reset_state()
    pyro_badges: set[str] = set()
    for step in range(60 * 5):
        t = step * 0.2
        frame = _build_pyro_sortie_frame(t, step + 1, catalog)
        for a in engine.evaluate(frame):
            pyro_badges.add(a["badge"])

    assert "MISSILE" in pyro_badges
    assert "ATMO HAZARD" in pyro_badges
    assert any("FRONT SHIELD" in b for b in pyro_badges)

    # Verify per-message configurability & every descent altitude callout (100, 50, 30, 20, 10)
    cfg = CoPilotConfig()
    cfg.messages["alt_50"] = False  # explicitly disable 50m AGL
    alt_engine = CoPilotEngine(cfg)
    alt_badges: set[str] = set()
    for step in range(38 * 5, 68 * 5):
        frame = _build_stanton_cargo_frame(step * 0.2, step + 1, catalog)
        for a in alt_engine.evaluate(frame):
            alt_badges.add(a["badge"])

    assert "100M AGL" in alt_badges
    assert "50M AGL" not in alt_badges  # respected per-message disable!
    assert "30M AGL" in alt_badges
    assert "20M AGL" in alt_badges
    assert "10M AGL" in alt_badges
    assert "TOUCHDOWN" in alt_badges


def test_flight_recorder_sqlite_persistence(tmp_path: Path) -> None:
    catalog = StarmapCatalog()
    recorder = FlightRecorder(catalog, db_path=tmp_path / "test.db")

    # Simulate a complete Stanton cargo run (75 seconds at 5 Hz steps)
    base_ms = 1_750_000_000_000
    for i in range(75 * 5):
        frame = _build_stanton_cargo_frame(i * 0.2, i + 1, catalog)
        frame["timestamp_ms"] = base_ms + i * 200
        recorder.ingest(frame)

    sessions = recorder.list_sessions()
    assert len(sessions) == 1
    s = sessions[0]
    assert s["primary_ship"] == "Drake Cutlass Black"
    assert s["jumps_count"] >= 1
    assert s["qt_distance_m"] > 1e9
    assert s["landings"] >= 1
    assert s["uec_delta"] == 45_000

    overlay = recorder.get_map_overlay_data()
    assert len(overlay["visited"]) >= 2
    assert len(overlay["arcs"]) >= 1

    passport = recorder.get_passport()
    assert passport["overall"]["visited"] >= 2

    recorder.clear_all_data()
    assert recorder.list_sessions() == []

    # Verify Nyx PTU scenario records planetary aviation track anchored to Shubin Complex FOE-759
    ptu_catalog = StarmapCatalog(channel="ptu")
    ptu_rec = FlightRecorder(ptu_catalog, db_path=tmp_path / "nyx_ptu.db")
    # Confirm WAL mode is active (low-I/O HDD-friendly journaling)
    jm = ptu_rec.conn.execute("PRAGMA journal_mode;").fetchone()[0]
    assert str(jm).lower() == "wal"

    for i in range(74 * 5):
        frame = _build_nyx_ptu_tour_frame(i * 0.2, i + 1, ptu_catalog)
        frame["timestamp_ms"] = base_ms + i * 200
        ptu_rec.ingest(frame)
    nyx_overlay = ptu_rec.get_map_overlay_data()
    assert any(a["dest_name"] == "Nyx I" for a in nyx_overlay["arcs"])
    assert len(nyx_overlay["tracks"]) >= 1
    assert any(tr["location_name"] == "Shubin Complex FOE-759" and len(tr["points"]) > 15 for tr in nyx_overlay["tracks"])
    ptu_rec.close()
    recorder.close()


def test_fastapi_endpoints() -> None:
    from startrail.server import app

    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["name"] == "StarTrail"
        assert r.json()["catalog_count"] > 500

        r_map = client.get("/api/starmap?system=stanton")
        assert r_map.status_code == 200
        assert len(r_map.json()["locations"]) > 100

        r_cfg = client.get("/api/config")
        assert r_cfg.status_code == 200
        assert "copilot" in r_cfg.json()["config"]

        r_test = client.post("/api/copilot/test/pull_up")
        assert r_test.status_code == 200
        assert r_test.json()["alert"]["key"] == "pull_up"

        r_msg = client.post("/api/copilot", json={"messages": {"alt_50": False}, "voice_persona": "ship_ai"})
        assert r_msg.status_code == 200
        assert r_msg.json()["copilot"]["messages"]["alt_50"] is False
        assert r_msg.json()["copilot"]["voice_persona"] == "ship_ai"
        # Restore defaults after test
        client.post("/api/copilot", json={"profile": "standard", "voice_persona": "betty"})

        r_idx = client.get("/")
        assert r_idx.status_code == 200
        assert "StarTrail" in r_idx.text

        # Verify LIVE -> PTU channel switching and Nyx PTU settlements
        r_ptu = client.post("/api/starmap/channel", json={"channel": "ptu"})
        assert r_ptu.status_code == 200
        assert r_ptu.json()["channel"] == "ptu"
        r_nyx_ptu = client.get("/api/starmap?system=nyx")
        nyx_names = {l["name"] for l in r_nyx_ptu.json()["locations"]}
        assert "Levski" in nyx_names
        assert "People's Service Station Delta" in nyx_names
        assert "Shubin Complex FOE-759" in nyx_names
        # Restore LIVE channel
        client.post("/api/starmap/channel", json={"channel": "live"})

        # Verify multi-tab single audio owner: with 3 WS tabs open, ONLY the armed owner gets 'alerts'
        with client.websocket_connect("/ws") as ws1, client.websocket_connect("/ws") as ws2, client.websocket_connect("/ws") as ws3:
            ws1.receive_json()  # hello
            ws2.receive_json()  # hello
            ws3.receive_json()  # hello

            ws1.send_json({"type": "claim_audio"})
            ws3.send_json({"type": "claim_audio"})

            client.post("/api/copilot/test/pull_up")

            def _wait_alert_type(ws):
                for _ in range(12):
                    m = ws.receive_json()
                    if m["type"] in ("alerts", "alerts_visual"):
                        return m["type"]
                return None

            assert _wait_alert_type(ws1) == "alerts_visual"
            assert _wait_alert_type(ws2) == "alerts_visual"
            assert _wait_alert_type(ws3) == "alerts"


def test_respawn_and_deep_space_nav_fixes(tmp_path: Path) -> None:
    catalog = StarmapCatalog()
    rec = FlightRecorder(catalog, db_path=tmp_path / "navfix.db")
    base_ms = 1_760_000_000_000

    # 1. Bed-log in lawless deep space (hierarchy is Star-only): NEVER snap inside the sun!
    m1 = rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms,
            "actor": {
                "player_name": "Pilot",
                "location": {
                    "hierarchy": [{"id": "stanton", "display_name": "Stanton"}],
                    "jurisdiction": None,
                    "armistice_zone": False,
                },
            },
            "vehicle": {"name": "Zeus ES", "speed": 0.0, "heading": 90.0},
            "events": [],
        }
    )
    assert m1["position_fix"] == "deep_space"
    assert m1["location_uuid"] is None
    assert m1["system"] == "stanton"

    # 2. Starting mid-Quantum-Jump from deep space -> honest inbound closing fix (no Star origin!)
    m2 = rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 500,
            "actor": {
                "player_name": "Pilot",
                "location": {
                    "hierarchy": [{"id": "stanton", "display_name": "Stanton"}],
                    "jurisdiction": None,
                    "armistice_zone": False,
                },
            },
            "vehicle": {
                "name": "Zeus ES",
                "speed": 0.0,
                "heading": 120.0,
                "quantum": {
                    "state": "TRAVELING",
                    "destination": {"id": "daymar", "display_name": "Daymar"},
                    "remaining_distance_m": 14_000_000_000.0,
                    "eta_seconds": 30.0,
                },
            },
            "events": [],
        }
    )
    assert m2["position_fix"] == "qt_inbound"
    assert m2["qt_origin_uuid"] is None
    assert m2["qt_dest_uuid"] is not None
    assert m2["qt_remaining_m"] == 14_000_000_000.0
    seq_after_qt = m2["recenter_seq"]
    assert seq_after_qt >= 1

    # 3. Death -> Respawn at Lorville: clears QT/DR and triggers immediate auto-recenter!
    rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 1500,
            "actor": {
                "player_name": "Pilot",
                "location": {
                    "hierarchy": [{"id": "stanton", "display_name": "Stanton"}],
                    "jurisdiction": None,
                    "armistice_zone": False,
                },
            },
            "vehicle": None,
            "events": ["ACTOR_DEAD"],
        }
    )
    m4 = rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 5000,
            "actor": {
                "player_name": "Pilot",
                "location": {
                    "hierarchy": [
                        {"id": "stanton", "display_name": "Stanton"},
                        {"id": "hurston", "display_name": "Hurston"},
                        {"id": "lorville", "display_name": "Lorville"},
                    ],
                    "jurisdiction": "Hurston Dynamics",
                    "armistice_zone": True,
                },
            },
            "vehicle": None,
            "events": ["ACTOR_RESPAWN"],
        }
    )
    assert m4["qt_active"] is False
    assert m4["location_name"] == "Lorville"
    assert m4["recenter_seq"] > seq_after_qt
    assert m4["recenter_reason"] == "respawn"
    rec.close()


def test_logbook_env_version_separation_and_passport_aging(tmp_path: Path) -> None:
    import time
    from startrail.catalog import _version_tuple, extract_major_version

    assert extract_major_version("4.10.3-LIVE.13165946") == "4.10.3"
    assert extract_major_version("5.0.0-PTU.1320999") == "5.0.0"
    assert extract_major_version("5.0.0-PTU") == "5.0.0"
    assert _version_tuple("5.0.0") > _version_tuple("4.10.3-LIVE.13165946")

    catalog = StarmapCatalog(channel="live")
    rec = FlightRecorder(catalog, db_path=tmp_path / "env_sep.db")
    live_ver = catalog.current_major_version("live")
    ptu_ver = catalog.current_major_version("ptu")
    now_ms = int(time.time() * 1000)

    # Seed current LIVE, 2 historic LIVE patches, current PTU, and 1 historic PTU patch
    rec.conn.executemany(
        """
        INSERT INTO sessions (started_at_ms, ended_at_ms, source, channel, game_version, primary_ship)
        VALUES (?, ?, 'live', ?, ?, ?)
        """,
        [
            (now_ms - 1_000, now_ms, "live", live_ver, "LIVE Current Ship"),
            (now_ms - 50_000, now_ms - 40_000, "live", "4.9.0", "LIVE Historic Newer"),
            (now_ms - 90_000, now_ms - 80_000, "live", "4.5.0", "LIVE Historic Older"),
            (now_ms - 2_000, now_ms - 1_000, "ptu", ptu_ver, "PTU Current Ship"),
            (now_ms - 60_000, now_ms - 55_000, "ptu", "4.11.0", "PTU Historic Ship"),
        ],
    )
    rec.conn.commit()

    live_cur = rec.list_sessions(channel="live", scope="current")
    assert [s["primary_ship"] for s in live_cur] == ["LIVE Current Ship"]

    live_hist = rec.list_sessions(channel="live", scope="historic")
    # Most recent to oldest across earlier LIVE versions only
    assert [s["primary_ship"] for s in live_hist] == ["LIVE Historic Newer", "LIVE Historic Older"]

    ptu_cur = rec.list_sessions(channel="ptu", scope="current")
    assert [s["primary_ship"] for s in ptu_cur] == ["PTU Current Ship"]

    ptu_hist = rec.list_sessions(channel="ptu", scope="historic")
    assert [s["primary_ship"] for s in ptu_hist] == ["PTU Historic Ship"]

    # Verify Passport aging vibrancy tiers (radiant vs fresh vs active vs fading vs dormant)
    assert FlightRecorder._compute_vibrancy(5, now_ms - 2 * 3_600_000, now_ms)[0] == "radiant"
    assert FlightRecorder._compute_vibrancy(1, now_ms - 10 * 3_600_000, now_ms)[0] == "fresh"
    assert FlightRecorder._compute_vibrancy(1, now_ms - 4 * 86_400_000, now_ms)[0] == "active"
    assert FlightRecorder._compute_vibrancy(1, now_ms - 15 * 86_400_000, now_ms)[0] == "fading"
    assert FlightRecorder._compute_vibrancy(2, now_ms - 45 * 86_400_000, now_ms)[0] == "dormant"
    assert FlightRecorder._compute_vibrancy(0, None, now_ms)[0] == "uncharted"

    # Verify Passport environment isolation + vibrancy field present
    lorville = catalog.match_name("Lorville", system_hint="stanton")
    assert lorville is not None
    sid_live = live_cur[0]["id"]
    for _ in range(4):
        rec.conn.execute(
            """
            INSERT INTO location_visits (session_id, entered_at_ms, location_uuid, location_name, system_name, hierarchy_json)
            VALUES (?, ?, ?, 'Lorville', 'stanton', '["Stanton","Hurston","Lorville"]')
            """,
            (sid_live, now_ms - 60_000, lorville["uuid"]),
        )
    rec.conn.commit()

    pass_live = rec.get_passport(channel="live")
    lor_entry = next(l for l in pass_live["systems"]["stanton"]["locations"] if l["name"] == "Lorville")
    assert lor_entry["visited"] is True
    assert lor_entry["visits"] == 4
    assert lor_entry["vibrancy"] == "radiant"
    assert lor_entry["age_hours"] is not None and lor_entry["age_hours"] < 1.0

    # PTU passport should NOT see LIVE visits
    pass_ptu = rec.get_passport(channel="ptu")
    lor_ptu = next(l for l in pass_ptu["systems"]["stanton"]["locations"] if l["name"] == "Lorville")
    assert lor_ptu["visited"] is False
    assert lor_ptu["vibrancy"] == "uncharted"
    rec.close()


def test_hurston_om_jump_does_not_snap_back_to_takeoff_and_radar_alt_filtering(tmp_path: Path) -> None:
    # Verify protobuf airborne radar_altitude=0.0 at 25km MSL is treated as None (not 0m AGL!)
    resp = api_pb2.TelemetryStreamResponse(
        header=types_pb2.FrameHeader(sequence=10, game_time_unix_ms=1700000000000),
        vehicle=types_pb2.VehicleFrame(
            state=types_pb2.VehicleState(
                name="RSI Zeus Mk II ES",
                flight=types_pb2.VehicleFlight(
                    state=types_pb2.VehicleFlightState(is_landed=False),
                    instruments=types_pb2.VehicleFlightInstruments(
                        altitude=25_000.0,
                        radar_altitude=0.0,
                        speed=220.0,
                    ),
                ),
            )
        ),
    )
    frame = proto_to_frame(resp, source="live")
    assert frame["vehicle"]["altitude"] == 25_000.0
    assert frame["vehicle"]["radar_altitude"] is None

    # Simulate: takeoff from Lorville (Hurston) -> climb -> QT to OM-1 -> arrive at OM-1 -> QT to Area18
    catalog = StarmapCatalog(channel="live")
    rec = FlightRecorder(catalog, db_path=tmp_path / "om_test.db")
    base_ms = 1_761_000_000_000
    hurston = catalog.match_name("Hurston", system_hint="stanton")
    assert hurston is not None

    # 1. Start on Lorville surface (sets dr_anchor_uuid = Lorville)
    m_surf = rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms,
            "actor": {
                "player_name": "Pilot",
                "location": {
                    "hierarchy": [
                        {"id": "stanton", "display_name": "Stanton"},
                        {"id": "hurston", "display_name": "Hurston"},
                        {"id": "lorville", "display_name": "Lorville"},
                    ],
                    "jurisdiction": "Hurston Dynamics",
                    "armistice_zone": True,
                },
            },
            "vehicle": {"name": "Zeus ES", "speed": 60.0, "altitude": 800.0, "radar_altitude": 120.0, "heading": 90.0},
            "events": [],
        }
    )
    assert m_surf["position_fix"] == "dead_reckoning"
    assert m_surf["dr_anchor_uuid"] is not None

    # 2. Climb & engage QT to OM-1 around Hurston -> MUST clear takeoff dead-reckoning & track OM-1!
    m_qt_om = rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 4000,
            "actor": {
                "player_name": "Pilot",
                "location": {
                    "hierarchy": [
                        {"id": "stanton", "display_name": "Stanton"},
                        {"id": "hurston", "display_name": "Hurston"},
                    ],
                    "jurisdiction": "Hurston Dynamics",
                    "armistice_zone": False,
                },
            },
            "vehicle": {
                "name": "Zeus ES",
                "speed": 0.0,
                "altitude": 45_000.0,
                "radar_altitude": None,
                "quantum": {
                    "state": "TRAVELING",
                    "destination": {"id": "om_1", "display_name": "OM-1"},
                    "remaining_distance_m": 1_200_000.0,
                },
            },
            "events": [],
        }
    )
    assert m_qt_om["position_fix"] == "qt_orbital"
    assert m_qt_om["dr_anchor_uuid"] is None
    assert m_qt_om["qt_dest_om"] == "OM-1"
    assert m_qt_om["qt_dest_body_uuid"] == hurston["uuid"]

    # 3. Drop out at OM-1 in Hurston orbit -> MUST hold at OM-1 (NOT snap back to Lorville takeoff!)
    m_at_om = rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 8000,
            "actor": {
                "player_name": "Pilot",
                "location": {
                    "hierarchy": [
                        {"id": "stanton", "display_name": "Stanton"},
                        {"id": "hurston", "display_name": "Hurston"},
                    ],
                    "jurisdiction": "Hurston Dynamics",
                    "armistice_zone": False,
                },
            },
            "vehicle": {
                "name": "Zeus ES",
                "speed": 0.0,
                "altitude": 420_000.0,
                "radar_altitude": None,
                "quantum": {"state": "COOLDOWN", "destination": None},
            },
            "events": [],
        }
    )
    assert m_at_om["position_fix"] == "orbital_marker"
    assert m_at_om["om_label"] == "OM-1"
    assert m_at_om["om_body_uuid"] == hurston["uuid"]
    assert m_at_om["dr_anchor_uuid"] is None

    # 4. Verify Starmap overlay 'session' (default) vs 'all' time scoping
    ov_before = rec.get_map_overlay_data(scope="session")
    assert len(ov_before["visited"]) >= 1
    rec.start_new_session()
    assert rec.get_map_overlay_data(scope="session")["visited"] == []
    assert len(rec.get_map_overlay_data(scope="all")["visited"]) >= 1
    rec.close()


def test_dogleg_qt_waypoint_and_ctd_session_grace(tmp_path: Path) -> None:
    catalog = StarmapCatalog(channel="live")
    rec = FlightRecorder(catalog, db_path=tmp_path / "dogleg.db")
    base_ms = 1_762_000_000_000

    gw = catalog.match_name("Stanton Gateway", system_hint="nyx")
    nyx1 = catalog.match_name("Nyx I", system_hint="nyx")
    levski = catalog.match_name("Levski", system_hint="nyx")
    assert gw and nyx1 and levski

    # 1. Start at Stanton Gateway in Nyx
    rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms,
            "actor": {
                "player_name": "Pilot",
                "location": {
                    "hierarchy": [
                        {"id": "nyx", "display_name": "Nyx"},
                        {"id": "stanton_gw", "display_name": "Stanton Gateway"},
                    ],
                },
            },
            "vehicle": {"name": "Zeus ES", "speed": 10.0, "quantum": {"state": "IDLE"}},
            "events": [],
        }
    )
    orig_sid = rec.active_session_id
    assert orig_sid is not None

    # 2. Begin QT toward Levski (20 Gm total), advance to 8 Gm remaining (60% traveled)
    rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 2_000,
            "actor": {"player_name": "Pilot", "location": {"hierarchy": [{"id": "nyx", "display_name": "Nyx"}]}},
            "vehicle": {
                "name": "Zeus ES",
                "speed": 0.0,
                "quantum": {
                    "state": "TRAVELING",
                    "destination": {"id": "levski", "display_name": "Levski"},
                    "remaining_distance_m": 20_000_000_000.0,
                },
            },
            "events": [],
        }
    )
    rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 32_000,
            "actor": {"player_name": "Pilot", "location": {"hierarchy": [{"id": "nyx", "display_name": "Nyx"}]}},
            "vehicle": {
                "name": "Zeus ES",
                "speed": 0.0,
                "quantum": {
                    "state": "TRAVELING",
                    "destination": {"id": "levski", "display_name": "Levski"},
                    "remaining_distance_m": 8_000_000_000.0,
                },
            },
            "events": [],
        }
    )

    # 3. Simulate a 6-minute CTD recovery gap (360s < 15 min grace window!) and drop out mid-QT to dog-leg!
    m_drop = rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 392_000,
            "actor": {"player_name": "Pilot", "location": {"hierarchy": [{"id": "nyx", "display_name": "Nyx"}]}},
            "vehicle": {"name": "Zeus ES", "speed": 0.0, "quantum": {"state": "COOLDOWN"}},
            "events": [],
        }
    )
    # Same session preserved across 6-minute CTD!
    assert rec.active_session_id == orig_sid
    assert m_drop["position_fix"] == "deep_space_waypoint"
    assert m_drop["waypoint_xyz"] is not None
    wx, wy, wz = m_drop["waypoint_xyz"]
    # Exact 60% interpolated point between Stanton Gateway and Levski
    assert abs(wx - (gw["x"] + (levski["x"] - gw["x"]) * 0.6)) < 1.0
    assert abs(wy - (gw["y"] + (levski["y"] - gw["y"]) * 0.6)) < 1.0

    # 4. Now dog-leg from the drop-out waypoint to Nyx I
    m_leg2 = rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 400_000,
            "actor": {"player_name": "Pilot", "location": {"hierarchy": [{"id": "nyx", "display_name": "Nyx"}]}},
            "vehicle": {
                "name": "Zeus ES",
                "speed": 0.0,
                "quantum": {
                    "state": "TRAVELING",
                    "destination": {"id": "nyx_i", "display_name": "Nyx I"},
                    "remaining_distance_m": 15_000_000_000.0,
                },
            },
            "events": [],
        }
    )
    assert m_leg2["position_fix"] == "qt_interpolated"
    assert m_leg2["qt_origin_xyz"] is not None
    assert abs(m_leg2["qt_origin_xyz"][0] - wx) < 1.0

    rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 430_000,
            "actor": {"player_name": "Pilot", "location": {"hierarchy": [{"id": "nyx", "display_name": "Nyx"}]}},
            "vehicle": {
                "name": "Zeus ES",
                "speed": 0.0,
                "quantum": {
                    "state": "TRAVELING",
                    "destination": {"id": "nyx_i", "display_name": "Nyx I"},
                    "remaining_distance_m": 100_000.0,
                },
            },
            "events": [],
        }
    )
    rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 432_000,
            "actor": {
                "player_name": "Pilot",
                "location": {
                    "hierarchy": [
                        {"id": "nyx", "display_name": "Nyx"},
                        {"id": "nyx_i", "display_name": "Nyx I"},
                    ],
                },
            },
            "vehicle": {"name": "Zeus ES", "speed": 50.0, "quantum": {"state": "COOLDOWN"}},
            "events": [],
        }
    )

    ov = rec.get_map_overlay_data(scope="session")
    assert len(ov["arcs"]) == 2
    # Most recent first: leg2 (Dog-Leg -> Nyx I) starts right where leg1 (Stanton Gateway -> Dog-Leg) ended!
    leg2, leg1 = ov["arcs"][0], ov["arcs"][1]
    assert leg1["dest_uuid"] is None
    assert abs(leg1["dest_x"] - wx) < 1.0
    assert leg2["origin_uuid"] is None
    assert abs(leg2["origin_x"] - wx) < 1.0
    assert leg2["dest_uuid"] == nyx1["uuid"]
    rec.close()


def test_jump_point_and_gateway_qt_matching_from_area18(tmp_path: Path) -> None:
    catalog = StarmapCatalog(channel="live")
    # Every Stanton -> Nyx jump marker variant must resolve to Nyx Gateway (NEVER None or Stanton Star!)
    for label in (
        "Nyx Gateway",
        "Nyx Jump Point",
        "Stanton - Nyx Jump Point",
        "Stanton-Nyx Jump Point",
        "Nyx Gateway Station",
        "Nyx Jump Gate",
    ):
        hit = catalog.match_name(label, system_hint="stanton")
        assert hit is not None, f"Failed to match {label}"
        assert hit["type"] != "Star", f"Wrongly matched Star for {label}"
        assert hit["name"] == "Nyx Gateway"
        assert hit["system"] == "stanton"

    # Also test Area18 -> Nyx Jump Point with destination arriving 1 frame after TRAVELING starts
    rec = FlightRecorder(catalog, db_path=tmp_path / "a18_nyxgw.db")
    base_ms = 1_763_000_000_000
    rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms,
            "actor": {
                "player_name": "Pilot",
                "location": {
                    "hierarchy": [
                        {"id": "stanton", "display_name": "Stanton"},
                        {"id": "arccorp", "display_name": "ArcCorp"},
                        {"id": "area18", "display_name": "Area18"},
                    ],
                },
            },
            "vehicle": {"name": "ARGO MOLE", "speed": 150.0, "altitude": 14_000.0, "quantum": {"state": "ALIGNING", "destination": {"id": "stanton_nyx_jp", "display_name": "Stanton - Nyx Jump Point"}}},
            "events": [],
        }
    )
    m_qt = rec.ingest(
        {
            "source": "live",
            "timestamp_ms": base_ms + 2000,
            "actor": {"player_name": "Pilot", "location": {"hierarchy": [{"id": "stanton", "display_name": "Stanton"}]}},
            "vehicle": {
                "name": "ARGO MOLE",
                "speed": 0.0,
                "quantum": {
                    "state": "TRAVELING",
                    "destination": None,  # momentarily unset on frame 1 -> falls back to ALIGNING target!
                    "remaining_distance_m": 65_000_000_000.0,
                },
            },
            "events": [],
        }
    )
    assert m_qt["qt_active"] is True
    assert m_qt["position_fix"] == "qt_interpolated"
    assert m_qt["qt_dest_name"] == "Nyx Gateway"
    assert m_qt["qt_dest_uuid"] is not None
    rec.close()
