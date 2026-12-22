"""Local SQLite flight data recorder for StarTrail.

Stores all flight telemetry strictly on the local device inside user_data/startrail.db
(compliant with RSI Developer Terms Section 5 — local-only telemetry storage with user
export and deletion controls).
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from startrail.catalog import StarmapCatalog
from startrail.config import DB_PATH, USER_DATA_DIR


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at_ms INTEGER NOT NULL,
    ended_at_ms INTEGER NOT NULL,
    source TEXT NOT NULL DEFAULT 'live',
    channel TEXT NOT NULL DEFAULT 'live',
    game_version TEXT NOT NULL DEFAULT '',
    player_name TEXT DEFAULT '',
    primary_ship TEXT DEFAULT '',
    shard_name TEXT DEFAULT '',
    start_uec INTEGER,
    end_uec INTEGER,
    qt_distance_m REAL DEFAULT 0.0,
    sublight_distance_m REAL DEFAULT 0.0,
    landings INTEGER DEFAULT 0,
    peak_g REAL DEFAULT 0.0,
    max_speed REAL DEFAULT 0.0,
    deaths INTEGER DEFAULT 0,
    jumps_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS location_visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    entered_at_ms INTEGER NOT NULL,
    left_at_ms INTEGER,
    location_uuid TEXT,
    location_name TEXT NOT NULL,
    system_name TEXT DEFAULT '',
    hierarchy_json TEXT NOT NULL,
    jurisdiction TEXT,
    armistice INTEGER DEFAULT 0,
    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS quantum_jumps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    started_at_ms INTEGER NOT NULL,
    ended_at_ms INTEGER NOT NULL,
    origin_uuid TEXT,
    origin_name TEXT NOT NULL,
    dest_uuid TEXT,
    dest_name TEXT NOT NULL,
    origin_x REAL,
    origin_y REAL,
    origin_z REAL,
    dest_x REAL,
    dest_y REAL,
    dest_z REAL,
    system_name TEXT DEFAULT '',
    distance_m REAL DEFAULT 0.0,
    duration_s REAL DEFAULT 0.0,
    ship_name TEXT DEFAULT '',
    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS flight_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    ts_ms INTEGER NOT NULL,
    location_name TEXT DEFAULT '',
    anchor_uuid TEXT,
    body_uuid TEXT,
    system_name TEXT DEFAULT '',
    ship_name TEXT DEFAULT '',
    speed REAL DEFAULT 0.0,
    altitude REAL,
    radar_altitude REAL,
    vsi REAL DEFAULT 0.0,
    heading REAL DEFAULT 0.0,
    g_force REAL DEFAULT 0.0,
    shields REAL,
    health REAL,
    dx_m REAL DEFAULT 0.0,
    dy_m REAL DEFAULT 0.0,
    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS timeline_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    ts_ms INTEGER NOT NULL,
    kind TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info',
    title TEXT NOT NULL,
    detail TEXT DEFAULT '',
    location_name TEXT DEFAULT '',
    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_visits_uuid ON location_visits(location_uuid);
CREATE INDEX IF NOT EXISTS idx_jumps_session ON quantum_jumps(session_id);
CREATE INDEX IF NOT EXISTS idx_samples_session ON flight_samples(session_id);
CREATE INDEX IF NOT EXISTS idx_events_session ON timeline_events(session_id);
"""


_JURISDICTION_BODY_HINTS: dict[str, tuple[str, str]] = {
    "hurston": ("Hurston", "stanton"),
    "crusader": ("Crusader", "stanton"),
    "arccorp": ("ArcCorp", "stanton"),
    "microtech": ("microTech", "stanton"),
    "people's alliance": ("Levski", "nyx"),
}


_OM_RE = re.compile(r"\bOM[-\s]?([1-6])\b", re.IGNORECASE)


def _parse_om_label(name: str | None) -> str | None:
    if not name:
        return None
    m = _OM_RE.search(name)
    return f"OM-{m.group(1)}" if m else None


class FlightRecorder:
    """Ingests 20 Hz telemetry frames and persists structured flight logs to SQLite."""

    FLUSH_INTERVAL_MS = 20_000  # Batch disk writes every 20s to avoid HDD seek/fsync chatter
    SESSION_IDLE_TIMEOUT_MS = 15 * 60 * 1000  # 15-minute grace window so CTD + game reload keeps same sortie

    def __init__(self, catalog: StarmapCatalog, db_path: Path = DB_PATH) -> None:
        self.catalog = catalog
        self.db_path = db_path
        USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        # WAL + NORMAL sync eliminates per-commit HDD fsyncs and rollback journal churn
        self.conn.execute("PRAGMA journal_mode = WAL;")
        self.conn.execute("PRAGMA synchronous = NORMAL;")
        self.conn.execute("PRAGMA temp_store = MEMORY;")
        self.conn.execute("PRAGMA cache_size = -4000;")
        self.conn.execute("PRAGMA wal_autocheckpoint = 2000;")
        self.conn.executescript(SCHEMA_SQL)
        # Lightweight forward-compatible schema migration for existing user DBs
        existing_sample_cols = {
            r["name"] for r in self.conn.execute("PRAGMA table_info(flight_samples)").fetchall()
        }
        for col, ddl in (
            ("anchor_uuid", "TEXT"),
            ("body_uuid", "TEXT"),
            ("system_name", "TEXT DEFAULT ''"),
        ):
            if col not in existing_sample_cols:
                self.conn.execute(f"ALTER TABLE flight_samples ADD COLUMN {col} {ddl}")

        existing_jump_cols = {
            r["name"] for r in self.conn.execute("PRAGMA table_info(quantum_jumps)").fetchall()
        }
        for col, ddl in (
            ("origin_x", "REAL"),
            ("origin_y", "REAL"),
            ("origin_z", "REAL"),
            ("dest_x", "REAL"),
            ("dest_y", "REAL"),
            ("dest_z", "REAL"),
        ):
            if col not in existing_jump_cols:
                self.conn.execute(f"ALTER TABLE quantum_jumps ADD COLUMN {col} {ddl}")

        existing_sess_cols = {
            r["name"] for r in self.conn.execute("PRAGMA table_info(sessions)").fetchall()
        }
        migrated_sessions = False
        for col, ddl in (
            ("channel", "TEXT NOT NULL DEFAULT 'live'"),
            ("game_version", "TEXT NOT NULL DEFAULT ''"),
        ):
            if col not in existing_sess_cols:
                self.conn.execute(f"ALTER TABLE sessions ADD COLUMN {col} {ddl}")
                migrated_sessions = True
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_env ON sessions(channel, game_version, started_at_ms DESC)"
        )
        # Backfill legacy pre-migration sessions to active environment/major version so they stay visible
        if migrated_sessions:
            cur_ch = self.catalog.channel
            cur_ver = self.catalog.current_major_version(cur_ch)
            self.conn.execute(
                "UPDATE sessions SET channel = ?, game_version = ? WHERE game_version = ''",
                (cur_ch, cur_ver),
            )
        self.conn.commit()

        # Live runtime state
        self.active_session_id: int | None = None
        self._last_source: str | None = None
        self._last_channel: str | None = None
        self._last_game_version: str | None = None
        self._last_frame_ms: int = 0
        self._last_sample_ms: int = 0
        self._last_flush_ms: int = 0

        # Location debouncing & smart navigation fix state
        self._current_loc_key: str | None = None
        self._current_visit_id: int | None = None
        self._current_loc_node: dict[str, Any] | None = None
        self._last_anchor_node: dict[str, Any] | None = None  # Last non-Star anchor in current system
        self._jurisdiction_node: dict[str, Any] | None = None  # Sector fallback when in deep space
        self._current_loc_name: str = ""
        self._current_system: str = ""
        self._pending_loc_key: str | None = None
        self._pending_loc_count: int = 0
        self._respawn_pending: bool = False
        self._qt_recently_ended_ms: int = 0
        self._recenter_seq: int = 0
        self._recenter_reason: str = ""
        self._overlay_version: int = 0

        # Quantum jump & dog-leg mid-QT waypoint tracking
        self._qt_active: bool = False
        self._qt_started_ms: int = 0
        self._qt_last_active_ms: int = 0
        self._qt_origin_uuid: str | None = None
        self._qt_origin_name: str = ""
        self._qt_origin_xyz: tuple[float, float, float] | None = None
        self._qt_origin_om: str | None = None
        self._qt_origin_body_uuid: str | None = None
        self._qt_dest_uuid: str | None = None
        self._qt_dest_name: str = ""
        self._qt_dest_xyz: tuple[float, float, float] | None = None
        self._qt_dest_om: str | None = None
        self._qt_dest_body_uuid: str | None = None
        self._qt_system: str = ""
        self._qt_start_dist_m: float = 0.0
        self._qt_last_rem_m: float = 0.0
        self._qt_start_eta_s: float = 0.0
        self._qt_last_eta_s: float = 0.0
        self._qt_ship: str = ""
        self._last_align_dest: dict[str, Any] | None = None
        self._current_om_label: str | None = None
        self._current_om_body_uuid: str | None = None
        self._deep_space_wp: dict[str, Any] | None = None  # Exact interpolated 3D dog-leg drop-out point

        # Flight & dead-reckoning state
        self._was_landed: bool | None = None
        self._last_uec: int | None = None
        self._last_crime_stat: int = 0
        self._dr_x: float = 0.0
        self._dr_y: float = 0.0
        self._dr_anchor_uuid: str | None = None
        self._dr_body_uuid: str | None = None
        self._live_track: list[dict[str, Any]] = []

        # Accumulated session deltas & write buffers flushed in batches (low disk I/O)
        self._pending_sublight_m: float = 0.0
        self._pending_peak_g: float = 0.0
        self._pending_max_speed: float = 0.0
        self._pending_ship_name: str = ""
        self._flushed_uec: int | None = None
        self._last_sample_stationary: bool = False
        self._sample_buffer: list[tuple[Any, ...]] = []
        self._event_buffer: list[tuple[Any, ...]] = []
        self._dirty: bool = False

    def flush(self, force_session: bool = False) -> None:
        """Flush buffered samples, events, and session counters in a single SQLite commit."""
        has_work = (
            self._dirty
            or bool(self._sample_buffer)
            or bool(self._event_buffer)
            or self._pending_sublight_m >= 1.0
            or (self._last_uec is not None and self._last_uec != self._flushed_uec)
        )
        if not has_work and not (force_session and self.active_session_id is not None):
            return

        if self._sample_buffer:
            self.conn.executemany(
                """
                INSERT INTO flight_samples (
                    session_id, ts_ms, location_name, anchor_uuid, body_uuid, system_name,
                    ship_name, speed, altitude, radar_altitude, vsi, heading, g_force,
                    shields, health, dx_m, dy_m
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._sample_buffer,
            )
            self._sample_buffer.clear()

        if self._event_buffer:
            self.conn.executemany(
                """
                INSERT INTO timeline_events (
                    session_id, ts_ms, kind, severity, title, detail, location_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                self._event_buffer,
            )
            self._event_buffer.clear()

        if self.active_session_id is not None and (has_work or force_session):
            self.conn.execute(
                """
                UPDATE sessions
                SET ended_at_ms = MAX(ended_at_ms, ?),
                    end_uec = COALESCE(?, end_uec),
                    primary_ship = CASE WHEN primary_ship = '' THEN ? ELSE primary_ship END,
                    sublight_distance_m = sublight_distance_m + ?,
                    peak_g = MAX(peak_g, ?),
                    max_speed = MAX(max_speed, ?)
                WHERE id = ?
                """,
                (
                    self._last_frame_ms or int(time.time() * 1000),
                    self._last_uec,
                    self._pending_ship_name,
                    self._pending_sublight_m,
                    self._pending_peak_g,
                    self._pending_max_speed,
                    self.active_session_id,
                ),
            )
            self._pending_sublight_m = 0.0
            self._flushed_uec = self._last_uec

        self._dirty = False
        self.conn.commit()

    def close(self) -> None:
        self.flush(force_session=True)
        self.conn.close()

    def _ensure_session(self, frame: dict[str, Any]) -> int:
        source = frame.get("source", "live")
        channel = self.catalog.channel
        major_ver = self.catalog.current_major_version(channel)
        now_ms = frame["timestamp_ms"]
        if (
            self.active_session_id is not None
            and self._last_source == source
            and self._last_channel == channel
            and self._last_game_version == major_ver
            and (now_ms - self._last_frame_ms) < self.SESSION_IDLE_TIMEOUT_MS
        ):
            return self.active_session_id

        actor = frame.get("actor") or {}
        vehicle = frame.get("vehicle") or {}
        game = frame.get("game") or {}
        debug = game.get("debug") or {}
        cur = self.conn.execute(
            """
            INSERT INTO sessions (
                started_at_ms, ended_at_ms, source, channel, game_version,
                player_name, primary_ship, shard_name, start_uec, end_uec
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now_ms,
                now_ms,
                source,
                channel,
                major_ver,
                actor.get("player_name", ""),
                vehicle.get("name", ""),
                debug.get("shard_name", "") or "",
                actor.get("uec_balance"),
                actor.get("uec_balance"),
            ),
        )
        self.conn.commit()
        self.active_session_id = int(cur.lastrowid)
        self._last_source = source
        self._last_channel = channel
        self._last_game_version = major_ver
        self._current_loc_key = None
        self._current_visit_id = None
        self._current_loc_node = None
        self._last_anchor_node = None
        self._jurisdiction_node = None
        self._qt_active = False
        self._current_om_label = None
        self._current_om_body_uuid = None
        self._deep_space_wp = None
        self._respawn_pending = False
        self._was_landed = None
        self._last_uec = actor.get("uec_balance")
        self._dr_x = 0.0
        self._dr_y = 0.0
        self._pending_sublight_m = 0.0
        self._pending_peak_g = 0.0
        self._pending_max_speed = 0.0
        self._pending_ship_name = vehicle.get("name", "")
        self._flushed_uec = actor.get("uec_balance")
        self._last_sample_stationary = False
        self._last_flush_ms = now_ms
        self._overlay_version += 1
        return self.active_session_id

    def start_new_session(self) -> None:
        self.flush(force_session=True)
        self.active_session_id = None

    def record_event(
        self,
        kind: str,
        title: str,
        detail: str = "",
        severity: str = "info",
        ts_ms: int | None = None,
    ) -> None:
        if self.active_session_id is None:
            return
        self._event_buffer.append(
            (
                self.active_session_id,
                ts_ms or int(time.time() * 1000),
                kind,
                severity,
                title,
                detail,
                self._current_loc_name,
            )
        )
        self._dirty = True

    def ingest(self, frame: dict[str, Any]) -> dict[str, Any]:
        """Process one 20 Hz frame and return live enriched map metadata."""
        now_ms = frame["timestamp_ms"]
        dt_s = max(0.0, min(1.0, (now_ms - self._last_frame_ms) / 1000.0)) if self._last_frame_ms else 0.05
        sid = self._ensure_session(frame)
        self._last_frame_ms = now_ms

        actor = frame.get("actor") or {}
        vehicle = frame.get("vehicle") or {}
        qt = vehicle.get("quantum") or {}

        # 0. Discrete life-cycle events FIRST (death / respawn / spawn must clear stale position & QT)
        for ev in frame.get("events") or []:
            if ev == "ACTOR_DEAD":
                self.conn.execute(
                    "UPDATE sessions SET deaths = deaths + 1 WHERE id = ?", (sid,)
                )
                self.record_event("death", "Pilot KIA", self._current_loc_name, "critical", now_ms)
                self._qt_active = False
                self._current_om_label = None
                self._current_om_body_uuid = None
                self._deep_space_wp = None
                self._dr_anchor_uuid = None
                self._dr_body_uuid = None
                self._live_track = []
                self._last_anchor_node = None
                self._jurisdiction_node = None
                self._respawn_pending = True
                self._dirty = True
            elif ev == "ACTOR_RESPAWN":
                self.record_event("respawn", "Pilot Regenerated", self._current_loc_name, "info", now_ms)
                self._qt_active = False
                self._current_om_label = None
                self._current_om_body_uuid = None
                self._deep_space_wp = None
                self._dr_anchor_uuid = None
                self._dr_body_uuid = None
                self._live_track = []
                self._last_anchor_node = None
                self._jurisdiction_node = None
                self._current_loc_key = None
                self._pending_loc_key = None
                self._pending_loc_count = 0
                self._respawn_pending = True
            elif ev == "ACTOR_SPAWN":
                self._dr_anchor_uuid = None
                self._dr_body_uuid = None
                self._live_track = []
                self._current_loc_key = None
                self._pending_loc_key = None
                self._pending_loc_count = 0
                self._respawn_pending = True
            elif ev == "ACTOR_DOWNED":
                self.record_event("downed", "Pilot Incapacitated", self._current_loc_name, "warning", now_ms)

        # 1. Location hierarchy tracking (instant on spawn/respawn, debounced ~5 frames otherwise)
        loc_info = actor.get("location") or {}
        hierarchy = loc_info.get("hierarchy") or []
        if hierarchy:
            loc_key = "|".join(
                (h.get("id") or h.get("display_name") or "").lower() for h in hierarchy
            )
            if loc_key != self._current_loc_key:
                if loc_key == self._pending_loc_key:
                    self._pending_loc_count += 1
                else:
                    self._pending_loc_key = loc_key
                    self._pending_loc_count = 1
                needed = 1 if (self._respawn_pending or self._current_loc_key is None) else 5
                if self._pending_loc_count >= needed:
                    self._commit_location_change(sid, now_ms, hierarchy, loc_info)
                    self._current_loc_key = loc_key
                    self._pending_loc_key = None
                    self._pending_loc_count = 0

        # 2. Quantum Jump tracking
        qt_state = qt.get("state")
        dest_obj = qt.get("destination")
        if dest_obj and (dest_obj.get("display_name") or dest_obj.get("id")):
            self._last_align_dest = dest_obj
        if qt_state == "TRAVELING":
            rem = float(qt.get("remaining_distance_m") or 0.0)
            eta = float(qt.get("eta_seconds") or 0.0)
            eff_dest = dest_obj if (dest_obj and (dest_obj.get("display_name") or dest_obj.get("id"))) else self._last_align_dest

            def _resolve_dest(d_obj: dict[str, Any] | None, sys_h: str | None) -> tuple[str | None, dict[str, Any] | None, str]:
                d_name = (d_obj.get("display_name") or d_obj.get("id") or "") if d_obj else ""
                d_id = (d_obj.get("id") or "") if d_obj else ""
                om_l = _parse_om_label(d_name) or _parse_om_label(d_id)
                if om_l:
                    return om_l, None, d_name or om_l
                d_node = None
                for cand_str in (d_name, d_id):
                    if cand_str:
                        hit = self.catalog.match_name(cand_str, system_hint=sys_h)
                        if hit and hit.get("type") != "Star":
                            d_node = hit
                            break
                return None, d_node, (d_node["name"] if d_node else (d_name or "Unknown Destination"))

            if not self._qt_active:
                self._qt_active = True
                self._qt_started_ms = now_ms
                self._qt_last_active_ms = now_ms
                # Engaging Quantum Travel ALWAYS ends surface dead-reckoning from the takeoff pad!
                prev_body_uid = (
                    self._current_om_body_uuid
                    or self._dr_body_uuid
                    or self._find_body_uuid(self._last_anchor_node or self._current_loc_node)
                )
                self._dr_anchor_uuid = None
                self._dr_body_uuid = None
                self._live_track = []
                self._dr_x = 0.0
                self._dr_y = 0.0

                # Never treat the Star (0,0,0) as a QT origin — prefer dog-leg waypoint, then last real anchor
                origin_node = self._last_anchor_node
                wp = self._deep_space_wp
                if wp and (not self._current_system or wp.get("system") == self._current_system):
                    self._qt_origin_uuid = None
                    self._qt_origin_name = wp["name"]
                    self._qt_origin_xyz = (float(wp["x"]), float(wp["y"]), float(wp["z"]))
                    self._deep_space_wp = None
                else:
                    self._qt_origin_uuid = origin_node["uuid"] if origin_node else None
                    self._qt_origin_name = (
                        f"{origin_node['name']} {self._current_om_label}"
                        if origin_node and self._current_om_label
                        else (origin_node["name"] if origin_node else "Deep Space")
                    )
                    self._qt_origin_xyz = (
                        (float(origin_node["x"]), float(origin_node["y"]), float(origin_node["z"]))
                        if origin_node
                        else None
                    )
                self._qt_origin_om = self._current_om_label
                self._qt_origin_body_uuid = self._current_om_body_uuid or prev_body_uid
                self._current_om_label = None
                self._current_om_body_uuid = None

                sys_hint = (
                    (wp.get("system") if wp else None)
                    or (origin_node.get("system") if origin_node else None)
                    or self._current_system
                    or None
                )
                om_label, dest_node, resolved_name = _resolve_dest(eff_dest, sys_hint)
                self._qt_dest_om = om_label
                self._qt_dest_body_uuid = prev_body_uid if om_label else None
                self._qt_dest_uuid = dest_node["uuid"] if dest_node else None
                self._qt_dest_xyz = (
                    (float(dest_node["x"]), float(dest_node["y"]), float(dest_node["z"]))
                    if dest_node
                    else None
                )
                if om_label and prev_body_uid:
                    body_node = self.catalog.by_uuid.get(prev_body_uid)
                    self._qt_dest_name = f"{body_node['name']} {om_label}" if body_node else om_label
                else:
                    self._qt_dest_name = resolved_name
                self._qt_system = (
                    (dest_node.get("system") if dest_node else None)
                    or (
                        self.catalog.by_uuid.get(prev_body_uid, {}).get("system")
                        if prev_body_uid
                        else None
                    )
                    or (sys_hint or "stanton")
                )
                self._qt_start_dist_m = rem
                self._qt_last_rem_m = rem
                self._qt_start_eta_s = eta
                self._qt_last_eta_s = eta
                self._qt_ship = vehicle.get("name") or ""
                if self._qt_origin_xyz and self._qt_dest_xyz:
                    cat_d = math.sqrt(
                        (self._qt_dest_xyz[0] - self._qt_origin_xyz[0]) ** 2
                        + (self._qt_dest_xyz[1] - self._qt_origin_xyz[1]) ** 2
                        + (self._qt_dest_xyz[2] - self._qt_origin_xyz[2]) ** 2
                    )
                    if self._qt_start_dist_m <= 0:
                        self._qt_start_dist_m = cat_d
                # If we started mid-jump from deep space, recenter onto the inbound QT fix
                if self._qt_origin_xyz is None and dest_node is not None:
                    self._recenter_seq += 1
                    self._recenter_reason = "qt_inbound"
            else:
                self._qt_last_active_ms = now_ms
                # If destination arrived a frame or two after TRAVELING started, resolve it now!
                if not self._qt_dest_uuid and not self._qt_dest_om and eff_dest:
                    om_label, dest_node, resolved_name = _resolve_dest(eff_dest, self._qt_system or self._current_system)
                    if om_label and self._qt_origin_body_uuid:
                        self._qt_dest_om = om_label
                        self._qt_dest_body_uuid = self._qt_origin_body_uuid
                        body_node = self.catalog.by_uuid.get(self._qt_origin_body_uuid)
                        self._qt_dest_name = f"{body_node['name']} {om_label}" if body_node else om_label
                    elif dest_node:
                        self._qt_dest_uuid = dest_node["uuid"]
                        self._qt_dest_name = dest_node["name"]
                        self._qt_dest_xyz = (float(dest_node["x"]), float(dest_node["y"]), float(dest_node["z"]))
                        if dest_node.get("system"):
                            self._qt_system = dest_node["system"]
                if rem > self._qt_start_dist_m:
                    self._qt_start_dist_m = rem
                if rem > 0:
                    self._qt_last_rem_m = rem
                if eta > self._qt_start_eta_s:
                    self._qt_start_eta_s = eta
                if eta > 0:
                    self._qt_last_eta_s = eta
        elif self._qt_active:
            # Quantum jump completed (or cut short for a dog-leg / interdiction / CTD)!
            end_ms = self._qt_last_active_ms or now_ms
            self._qt_recently_ended_ms = now_ms
            duration_s = max(0.5, (end_ms - self._qt_started_ms) / 1000.0)
            traveled_m = max(0.0, self._qt_start_dist_m - self._qt_last_rem_m)
            if traveled_m <= 0:
                traveled_m = self._qt_start_dist_m
            progress = (
                max(0.0, min(1.0, traveled_m / self._qt_start_dist_m))
                if self._qt_start_dist_m > 0
                else 1.0
            )

            # Detect mid-QT dog-leg / early drop-out (> 1,000 km short of destination)
            is_dogleg_dropout = (
                not self._qt_dest_om
                and self._qt_last_rem_m > 1_000_000.0
                and self._qt_origin_xyz is not None
                and self._qt_dest_xyz is not None
                and 0.02 <= progress <= 0.98
            )

            rec_dest_uuid = self._qt_dest_uuid
            rec_dest_name = self._qt_dest_name
            rec_dest_xyz = self._qt_dest_xyz

            if is_dogleg_dropout:
                ox, oy, oz = self._qt_origin_xyz
                dx, dy, dz = self._qt_dest_xyz
                wx = ox + (dx - ox) * progress
                wy = oy + (dy - oy) * progress
                wz = oz + (dz - oz) * progress
                rec_dest_uuid = None
                rec_dest_name = f"Dog-Leg (→ {self._qt_dest_name})"
                rec_dest_xyz = (wx, wy, wz)
                # Anchor live ship & next dog-leg jump origin right at this exact 3D drop-out point!
                self._deep_space_wp = {
                    "x": wx,
                    "y": wy,
                    "z": wz,
                    "system": self._qt_system,
                    "name": rec_dest_name,
                }
                self._last_anchor_node = None
                self._jurisdiction_node = None

            if traveled_m > 10_000.0:
                ox_v, oy_v, oz_v = self._qt_origin_xyz if self._qt_origin_xyz else (None, None, None)
                dx_v, dy_v, dz_v = rec_dest_xyz if rec_dest_xyz else (None, None, None)
                self.conn.execute(
                    """
                    INSERT INTO quantum_jumps (
                        session_id, started_at_ms, ended_at_ms,
                        origin_uuid, origin_name, dest_uuid, dest_name,
                        origin_x, origin_y, origin_z, dest_x, dest_y, dest_z,
                        system_name, distance_m, duration_s, ship_name
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        self._qt_started_ms,
                        end_ms,
                        self._qt_origin_uuid,
                        self._qt_origin_name,
                        rec_dest_uuid,
                        rec_dest_name,
                        ox_v,
                        oy_v,
                        oz_v,
                        dx_v,
                        dy_v,
                        dz_v,
                        self._qt_system,
                        traveled_m,
                        round(duration_s, 1),
                        self._qt_ship,
                    ),
                )
                self.conn.execute(
                    """
                    UPDATE sessions
                    SET qt_distance_m = qt_distance_m + ?, jumps_count = jumps_count + 1
                    WHERE id = ?
                    """,
                    (traveled_m, sid),
                )
                self.record_event(
                    "quantum_jump",
                    f"QT {self._qt_origin_name} → {rec_dest_name}",
                    f"{traveled_m / 1e9:.2f} Gm in {duration_s:.1f}s ({self._qt_ship})",
                    severity="info",
                    ts_ms=now_ms,
                )
                self._dirty = True
                self._overlay_version += 1
            # Arriving at an Orbital Marker (OM-1..OM-6): park anchor in planet orbit, NEVER snap back to takeoff pad!
            if self._qt_dest_om and self._qt_dest_body_uuid:
                body_node = self.catalog.by_uuid.get(self._qt_dest_body_uuid)
                self._current_om_label = self._qt_dest_om
                self._current_om_body_uuid = self._qt_dest_body_uuid
                self._deep_space_wp = None
                if body_node and body_node.get("type") != "Star":
                    self._last_anchor_node = body_node
                    self._jurisdiction_node = None
            # Anchor at QT destination if we arrived close so dropping to system-only hierarchy never puts us in the sun
            elif not is_dogleg_dropout and self._qt_dest_uuid and self._qt_last_rem_m < 5_000_000.0:
                dest_node = self.catalog.by_uuid.get(self._qt_dest_uuid)
                self._deep_space_wp = None
                if dest_node and dest_node.get("type") != "Star":
                    self._last_anchor_node = dest_node
                    self._jurisdiction_node = None
            self._qt_active = False
            self._qt_origin_xyz = None
            self._qt_dest_xyz = None
            self._qt_dest_om = None
            self._qt_dest_body_uuid = None
            self._qt_origin_om = None
            self._qt_origin_body_uuid = None

        # 3. Sub-light flight distance, landing/takeoff & dead-reckoning samples
        if vehicle:
            speed = float(vehicle.get("speed") or 0.0)
            g_force = abs(float(vehicle.get("g_force") or 0.0))
            is_landed = bool(vehicle.get("is_landed"))
            v_name = vehicle.get("name") or ""
            if v_name and not self._pending_ship_name:
                self._pending_ship_name = v_name

            if qt_state != "TRAVELING" and speed < 2000.0:
                dist = speed * dt_s
                self._pending_sublight_m += dist
                if speed > self._pending_max_speed:
                    self._pending_max_speed = speed
                heading_rad = math.radians(float(vehicle.get("heading") or 0.0))
                self._dr_x += math.sin(heading_rad) * dist
                self._dr_y += math.cos(heading_rad) * dist

            if g_force > self._pending_peak_g:
                self._pending_peak_g = g_force

            if self._was_landed is not None and is_landed != self._was_landed:
                self._last_sample_stationary = False
                if is_landed:
                    self.conn.execute(
                        "UPDATE sessions SET landings = landings + 1 WHERE id = ?", (sid,)
                    )
                    self.record_event(
                        "landing",
                        f"Touchdown — {self._current_loc_name or 'Surface'}",
                        f"{vehicle.get('name', 'Ship')}",
                        severity="nominal",
                        ts_ms=now_ms,
                    )
                    self._dirty = True
                else:
                    self._dr_x = 0.0
                    self._dr_y = 0.0
                    self.record_event(
                        "takeoff",
                        f"Liftoff — {self._current_loc_name or 'Surface'}",
                        f"{vehicle.get('name', 'Ship')}",
                        severity="info",
                        ts_ms=now_ms,
                    )
                    self._dirty = True
            self._was_landed = is_landed

            # Sample flight profile at 2 Hz when airborne/moving (skip redundant parked samples)
            is_stationary_landed = is_landed and speed < 0.5
            should_sample = (not is_stationary_landed) or (not self._last_sample_stationary)
            if (
                should_sample
                and (now_ms - self._last_sample_ms) >= 500
                and (not is_landed or vehicle.get("radar_altitude") is not None)
            ):
                self._last_sample_ms = now_ms
                self._last_sample_stationary = is_stationary_landed
                sh = vehicle.get("shields") or {}
                anchor_uid = self._dr_anchor_uuid or (
                    self._current_loc_node["uuid"] if self._current_loc_node else None
                )
                body_uid = self._dr_body_uuid or self._find_body_uuid(self._current_loc_node)
                sys_nm = (
                    self._current_loc_node.get("system", "")
                    if self._current_loc_node
                    else self._current_system
                )
                self._sample_buffer.append(
                    (
                        sid,
                        now_ms,
                        self._current_loc_name,
                        anchor_uid,
                        body_uid,
                        sys_nm,
                        v_name,
                        speed if qt_state != "TRAVELING" else 0.0,
                        vehicle.get("altitude"),
                        vehicle.get("radar_altitude"),
                        float(vehicle.get("vsi") or 0.0),
                        float(vehicle.get("heading") or 0.0),
                        g_force,
                        sh.get("level"),
                        vehicle.get("health"),
                        round(self._dr_x, 1),
                        round(self._dr_y, 1),
                    )
                )
                self._dirty = True
                if (
                    qt_state != "TRAVELING"
                    and self._dr_anchor_uuid
                    and (
                        vehicle.get("radar_altitude") is not None
                        or (vehicle.get("altitude") is not None and float(vehicle["altitude"]) < 25_000.0)
                    )
                ):
                    self._live_track.append(
                        {
                            "ts_ms": now_ms,
                            "dx_m": round(self._dr_x, 1),
                            "dy_m": round(self._dr_y, 1),
                            "alt": vehicle.get("altitude"),
                            "ragl": vehicle.get("radar_altitude"),
                            "spd": round(speed, 1),
                            "hdg": round(float(vehicle.get("heading") or 0.0), 1),
                        }
                    )
                    if len(self._live_track) > 360:
                        self._live_track = self._live_track[-360:]

        # 4. Economy (aUEC), CrimeStat & Discrete Events
        uec = actor.get("uec_balance")
        if uec is not None and self._last_uec is not None and uec != self._last_uec:
            delta = int(uec) - int(self._last_uec)
            sign = "+" if delta > 0 else ""
            self.record_event(
                "economy",
                f"{sign}{delta:,} aUEC",
                f"Balance: {int(uec):,} aUEC",
                severity="nominal" if delta > 0 else "caution",
                ts_ms=now_ms,
            )
        if uec is not None:
            self._last_uec = int(uec)

        cs = int(actor.get("crime_stat") or 0)
        if cs != self._last_crime_stat:
            self.record_event(
                "crimestat",
                f"CrimeStat {cs}" if cs > 0 else "CrimeStat Cleared",
                f"Jurisdiction: {loc_info.get('jurisdiction') or 'Lawless'}",
                severity="warning" if cs > 0 else "nominal",
                ts_ms=now_ms,
            )
            self._last_crime_stat = cs

        # 5. Batched disk flush (every 20s only when dirty, keeping HDD silent during gameplay)
        if (now_ms - self._last_flush_ms) >= self.FLUSH_INTERVAL_MS:
            self._last_flush_ms = now_ms
            self.flush(force_session=False)

        # Return live map interpolation metadata for the UI (never snaps deep-space pilot into the star!)
        qt_progress = None
        if self._qt_active:
            if self._qt_start_dist_m > 0 and self._qt_last_rem_m > 0:
                qt_progress = max(
                    0.0, min(1.0, 1.0 - (self._qt_last_rem_m / self._qt_start_dist_m))
                )
            elif self._qt_start_eta_s > 0:
                qt_progress = max(
                    0.0, min(1.0, 1.0 - (self._qt_last_eta_s / self._qt_start_eta_s))
                )
            else:
                qt_progress = 0.0

        effective_system = (
            (self._qt_system if self._qt_active and self._qt_system else None)
            or (self._current_loc_node.get("system") if self._current_loc_node else None)
            or (self._last_anchor_node.get("system") if self._last_anchor_node else None)
            or (self._current_system or None)
        )

        # Classify nav fix honestly so deep-space / mid-QT / jurisdiction-only states never draw in the sun
        anchor = (
            self._last_anchor_node
            if self._last_anchor_node and self._last_anchor_node.get("system") == effective_system
            else None
        )
        if self._qt_active and self._qt_dest_om and self._qt_dest_body_uuid:
            position_fix = "qt_orbital"
            loc_uuid = self._qt_dest_body_uuid
            loc_label = self._qt_dest_name or self._qt_dest_om
        elif self._qt_active and self._qt_dest_uuid:
            position_fix = "qt_interpolated" if (self._qt_origin_uuid or self._qt_origin_xyz) else "qt_inbound"
            loc_uuid = anchor["uuid"] if anchor else None
            loc_label = self._current_loc_name or "Quantum Travel"
        elif self._qt_active:
            position_fix = "qt_unknown_dest"
            loc_uuid = anchor["uuid"] if anchor else None
            loc_label = self._qt_dest_name or "Quantum Travel"
        elif self._current_om_label and self._current_om_body_uuid:
            position_fix = "orbital_marker"
            loc_uuid = self._current_om_body_uuid
            body_node = self.catalog.by_uuid.get(self._current_om_body_uuid)
            loc_label = f"{body_node['name']} {self._current_om_label}" if body_node else self._current_om_label
        elif self._deep_space_wp and self._deep_space_wp.get("system") == effective_system:
            position_fix = "deep_space_waypoint"
            loc_uuid = None
            loc_label = self._deep_space_wp["name"]
        elif self._dr_anchor_uuid:
            position_fix = "dead_reckoning"
            loc_uuid = self._dr_anchor_uuid
            loc_label = self._current_loc_name or (anchor["name"] if anchor else "Surface")
        elif anchor:
            position_fix = (
                "departed"
                if (self._current_loc_node and self._current_loc_node.get("type") == "Star")
                else "exact"
            )
            loc_uuid = anchor["uuid"]
            loc_label = anchor["name"] if position_fix == "departed" else self._current_loc_name
        elif self._jurisdiction_node:
            position_fix = "jurisdiction_region"
            loc_uuid = self._jurisdiction_node["uuid"]
            loc_label = f"{self._jurisdiction_node['name']} Sector"
        else:
            position_fix = "deep_space"
            loc_uuid = None
            loc_label = f"{(effective_system or 'Deep').title()} Deep Space"

        return {
            "session_id": sid,
            "position_fix": position_fix,
            "location_uuid": loc_uuid,
            "location_name": loc_label,
            "system": effective_system,
            "qt_active": self._qt_active,
            "qt_origin_uuid": self._qt_origin_uuid,
            "qt_origin_xyz": list(self._qt_origin_xyz) if (self._qt_active and self._qt_origin_xyz) else None,
            "qt_origin_om": self._qt_origin_om if self._qt_active else None,
            "qt_origin_body_uuid": self._qt_origin_body_uuid if self._qt_active else None,
            "qt_dest_uuid": self._qt_dest_uuid,
            "qt_dest_om": self._qt_dest_om if self._qt_active else None,
            "qt_dest_body_uuid": self._qt_dest_body_uuid if self._qt_active else None,
            "om_label": self._current_om_label,
            "om_body_uuid": self._current_om_body_uuid,
            "waypoint_xyz": (
                [self._deep_space_wp["x"], self._deep_space_wp["y"], self._deep_space_wp["z"]]
                if self._deep_space_wp and self._deep_space_wp.get("system") == effective_system
                else None
            ),
            "qt_progress": qt_progress,
            "qt_remaining_m": self._qt_last_rem_m if self._qt_active else None,
            "qt_traveled_m": (
                max(0.0, self._qt_start_dist_m - self._qt_last_rem_m)
                if self._qt_active and self._qt_start_dist_m > 0
                else None
            ),
            "qt_dest_name": self._qt_dest_name if self._qt_active else None,
            "dr_anchor_uuid": self._dr_anchor_uuid,
            "dr_body_uuid": self._dr_body_uuid,
            "dr_dx_m": round(self._dr_x, 1),
            "dr_dy_m": round(self._dr_y, 1),
            "live_track": self._live_track[-120:],
            "recenter_seq": self._recenter_seq,
            "recenter_reason": self._recenter_reason,
            "overlay_version": self._overlay_version,
        }

    def _match_jurisdiction_node(
        self, jurisdiction: str | None, system_name: str
    ) -> dict[str, Any] | None:
        if not jurisdiction:
            return None
        low = jurisdiction.lower()
        for hint, (body_name, sys_hint) in _JURISDICTION_BODY_HINTS.items():
            if hint in low:
                node = self.catalog.match_name(body_name, system_hint=system_name or sys_hint)
                if node and node.get("type") != "Star":
                    return node
        return None

    def _find_body_uuid(self, node: dict[str, Any] | None) -> str | None:
        cur = node
        while cur:
            if cur.get("type") in ("Planet", "Moon"):
                return cur["uuid"]
            p = cur.get("parent_uuid")
            cur = self.catalog.by_uuid.get(p) if p else None
        return None

    def _commit_location_change(
        self,
        sid: int,
        now_ms: int,
        hierarchy: list[dict[str, str]],
        loc_info: dict[str, Any],
    ) -> None:
        if self._current_visit_id is not None:
            self.conn.execute(
                "UPDATE location_visits SET left_at_ms = ? WHERE id = ?",
                (now_ms, self._current_visit_id),
            )
        node = self.catalog.match_hierarchy(hierarchy)
        display_name = (
            node["name"]
            if node
            else (hierarchy[-1].get("display_name") or hierarchy[-1].get("id") or "Unknown")
        )
        system_name = (
            node["system"]
            if node
            else (hierarchy[0].get("display_name") or "").lower()
        )
        cur = self.conn.execute(
            """
            INSERT INTO location_visits (
                session_id, entered_at_ms, location_uuid, location_name,
                system_name, hierarchy_json, jurisdiction, armistice
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                now_ms,
                node["uuid"] if node else None,
                display_name,
                system_name,
                json.dumps([h.get("display_name") or h.get("id") for h in hierarchy]),
                loc_info.get("jurisdiction"),
                1 if loc_info.get("armistice_zone") else 0,
            ),
        )
        prev_system = self._current_system
        prev_anchor = self._last_anchor_node
        prev_uid = self._current_loc_node["uuid"] if self._current_loc_node else None
        self._current_visit_id = int(cur.lastrowid)
        self._current_loc_node = node
        self._current_loc_name = display_name

        is_star = bool(node and node.get("type") == "Star")

        if node and not is_star:
            # Real non-Star location fix acquired!
            recenter_reason = ""
            if self._respawn_pending:
                recenter_reason = "respawn"
            elif prev_system and system_name and prev_system != system_name:
                recenter_reason = "system_transit"
            elif prev_anchor is None:
                recenter_reason = "initial_fix"
            elif (now_ms - self._qt_recently_ended_ms) > 10_000 and prev_anchor["uuid"] != node["uuid"]:
                # Detect sudden >500 km jumps outside QT (respawn, prison transfer, bed-log relog)
                dist = math.sqrt(
                    (node["x"] - prev_anchor["x"]) ** 2
                    + (node["y"] - prev_anchor["y"]) ** 2
                    + (node["z"] - prev_anchor["z"]) ** 2
                )
                if dist > 500_000.0:
                    recenter_reason = "relocated"

            if recenter_reason:
                self._recenter_seq += 1
                self._recenter_reason = recenter_reason

            self._last_anchor_node = node
            self._jurisdiction_node = None
            self._deep_space_wp = None
            self._respawn_pending = False
            # Clear orbital marker hold once we enter a different body/station/outpost
            if node["uuid"] != self._current_om_body_uuid:
                self._current_om_label = None
                self._current_om_body_uuid = None

            # Reset local dead-reckoning origin whenever arriving at a new planetary POI/outpost
            if node["uuid"] != prev_uid:
                body_uid = self._find_body_uuid(node)
                if body_uid:
                    self._dr_anchor_uuid = node["uuid"]
                    self._dr_body_uuid = body_uid
                    self._dr_x = 0.0
                    self._dr_y = 0.0
                    self._live_track = []
                else:
                    self._dr_anchor_uuid = None
                    self._dr_body_uuid = None
                    self._live_track = []
        else:
            # Hierarchy only resolved to a Star (deep space / bed-log / departed station zone)
            same_sys_anchor = (
                self._last_anchor_node is not None
                and self._last_anchor_node.get("system") == system_name
                and not self._respawn_pending
            )
            if not same_sys_anchor:
                self._last_anchor_node = None
                self._dr_anchor_uuid = None
                self._dr_body_uuid = None
                self._live_track = []
                self._jurisdiction_node = self._match_jurisdiction_node(
                    loc_info.get("jurisdiction"), system_name
                )
                if prev_system and system_name and prev_system != system_name:
                    self._recenter_seq += 1
                    self._recenter_reason = "system_transit"

        if system_name:
            self._current_system = system_name
            if prev_system and prev_system != system_name:
                self.record_event(
                    "system_transit",
                    f"Entered {system_name.upper()} System",
                    f"Transit from {prev_system.upper()} → {system_name.upper()} ({display_name})",
                    severity="info",
                    ts_ms=now_ms,
                )
        self._overlay_version += 1
        self._dirty = True

    # ── Read Queries for REST API ──────────────────────────────────────────

    def get_map_overlay_data(
        self,
        channel: str | None = None,
        scope: str = "session",
    ) -> dict[str, Any]:
        """Return visited locations, quantum arcs & planetary tracks for current session or all time."""
        self.flush(force_session=False)
        ch = (channel or self.catalog.channel or "live").lower()
        sc = "all" if scope == "all" else "session"

        if sc == "session":
            sid = self.active_session_id
            if sid is None:
                return {"visited": [], "arcs": [], "tracks": [], "scope": "session", "session_id": None}
            visits = self.conn.execute(
                """
                SELECT lv.location_uuid, lv.location_name, lv.system_name,
                       COUNT(*) AS visit_count, MAX(lv.entered_at_ms) AS last_visit_ms
                FROM location_visits lv
                WHERE lv.location_uuid IS NOT NULL AND lv.session_id = ?
                GROUP BY lv.location_uuid
                """,
                (sid,),
            ).fetchall()

            jumps = self.conn.execute(
                """
                SELECT qj.origin_uuid, qj.origin_name, qj.dest_uuid, qj.dest_name,
                       qj.origin_x, qj.origin_y, qj.origin_z, qj.dest_x, qj.dest_y, qj.dest_z,
                       qj.system_name,
                       COUNT(*) AS count, SUM(qj.distance_m) AS total_distance_m,
                       MAX(qj.ended_at_ms) AS last_jump_ms
                FROM quantum_jumps qj
                WHERE ((qj.origin_uuid IS NOT NULL AND qj.dest_uuid IS NOT NULL)
                       OR (qj.origin_x IS NOT NULL AND qj.dest_x IS NOT NULL))
                  AND qj.session_id = ?
                GROUP BY COALESCE(qj.origin_uuid, CAST(qj.id AS TEXT)), COALESCE(qj.dest_uuid, CAST(qj.id AS TEXT))
                ORDER BY last_jump_ms DESC
                """,
                (sid,),
            ).fetchall()

            sample_rows = self.conn.execute(
                """
                SELECT fs.session_id, fs.ts_ms, fs.anchor_uuid, fs.body_uuid, fs.system_name,
                       fs.location_name, fs.ship_name, fs.dx_m, fs.dy_m, fs.altitude,
                       fs.radar_altitude, fs.speed, fs.heading
                FROM flight_samples fs
                WHERE fs.anchor_uuid IS NOT NULL
                  AND (fs.radar_altitude IS NOT NULL OR (fs.altitude IS NOT NULL AND fs.altitude < 25000))
                  AND fs.session_id = ?
                ORDER BY fs.id DESC
                LIMIT 1200
                """,
                (sid,),
            ).fetchall()
        else:
            visits = self.conn.execute(
                """
                SELECT lv.location_uuid, lv.location_name, lv.system_name,
                       COUNT(*) AS visit_count, MAX(lv.entered_at_ms) AS last_visit_ms
                FROM location_visits lv
                JOIN sessions s ON s.id = lv.session_id
                WHERE lv.location_uuid IS NOT NULL AND s.channel = ?
                GROUP BY lv.location_uuid
                """,
                (ch,),
            ).fetchall()

            jumps = self.conn.execute(
                """
                SELECT qj.origin_uuid, qj.origin_name, qj.dest_uuid, qj.dest_name,
                       qj.origin_x, qj.origin_y, qj.origin_z, qj.dest_x, qj.dest_y, qj.dest_z,
                       qj.system_name,
                       COUNT(*) AS count, SUM(qj.distance_m) AS total_distance_m,
                       MAX(qj.ended_at_ms) AS last_jump_ms
                FROM quantum_jumps qj
                JOIN sessions s ON s.id = qj.session_id
                WHERE ((qj.origin_uuid IS NOT NULL AND qj.dest_uuid IS NOT NULL)
                       OR (qj.origin_x IS NOT NULL AND qj.dest_x IS NOT NULL))
                  AND s.channel = ?
                GROUP BY COALESCE(qj.origin_uuid, CAST(qj.id AS TEXT)), COALESCE(qj.dest_uuid, CAST(qj.id AS TEXT))
                ORDER BY last_jump_ms DESC
                """,
                (ch,),
            ).fetchall()

            sample_rows = self.conn.execute(
                """
                SELECT fs.session_id, fs.ts_ms, fs.anchor_uuid, fs.body_uuid, fs.system_name,
                       fs.location_name, fs.ship_name, fs.dx_m, fs.dy_m, fs.altitude,
                       fs.radar_altitude, fs.speed, fs.heading
                FROM flight_samples fs
                JOIN sessions s ON s.id = fs.session_id
                WHERE fs.anchor_uuid IS NOT NULL
                  AND (fs.radar_altitude IS NOT NULL OR (fs.altitude IS NOT NULL AND fs.altitude < 25000))
                  AND s.channel = ?
                ORDER BY fs.id DESC
                LIMIT 1200
                """,
                (ch,),
            ).fetchall()

        tracks_by_key: dict[tuple[int, str], dict[str, Any]] = {}
        for r in reversed(sample_rows):
            key = (r["session_id"], r["anchor_uuid"])
            tr = tracks_by_key.get(key)
            if not tr:
                tr = {
                    "session_id": r["session_id"],
                    "anchor_uuid": r["anchor_uuid"],
                    "body_uuid": r["body_uuid"],
                    "system_name": (r["system_name"] or "").lower(),
                    "location_name": r["location_name"],
                    "ship_name": r["ship_name"],
                    "points": [],
                }
                tracks_by_key[key] = tr
            tr["points"].append(
                {
                    "ts_ms": r["ts_ms"],
                    "dx_m": r["dx_m"],
                    "dy_m": r["dy_m"],
                    "alt": r["altitude"],
                    "ragl": r["radar_altitude"],
                    "spd": r["speed"],
                    "hdg": r["heading"],
                }
            )

        tracks = [t for t in tracks_by_key.values() if len(t["points"]) >= 2]

        return {
            "visited": [dict(r) for r in visits],
            "arcs": [dict(r) for r in jumps],
            "tracks": tracks[-20:],
            "scope": sc,
            "session_id": self.active_session_id if sc == "session" else None,
        }

    def count_sessions_by_scope(self, channel: str | None = None) -> dict[str, Any]:
        """Return current vs historic sortie counts for an environment at major-version level."""
        self.flush(force_session=False)
        ch = (channel or self.catalog.channel or "live").lower()
        cur_ver = self.catalog.current_major_version(ch)
        cur_count = self.conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE channel = ? AND game_version = ?",
            (ch, cur_ver),
        ).fetchone()[0]
        hist_count = self.conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE channel = ? AND game_version != ?",
            (ch, cur_ver),
        ).fetchone()[0]
        return {
            "channel": ch,
            "current_version": cur_ver,
            "current_count": int(cur_count),
            "historic_count": int(hist_count),
        }

    def list_sessions(
        self,
        limit: int = 40,
        channel: str | None = None,
        scope: str = "current",
    ) -> list[dict[str, Any]]:
        """List sorties filtered by environment ('live'|'ptu') and scope ('current'|'historic'|'all')."""
        self.flush(force_session=True)
        ch = (channel or self.catalog.channel or "live").lower() if scope != "all_envs" else None
        cur_ver = self.catalog.current_major_version(ch) if ch else ""

        if scope == "all_envs":
            rows = self.conn.execute(
                "SELECT * FROM sessions ORDER BY started_at_ms DESC LIMIT ?",
                (limit,),
            ).fetchall()
        elif scope == "historic":
            rows = self.conn.execute(
                """
                SELECT * FROM sessions
                WHERE channel = ? AND game_version != ?
                ORDER BY started_at_ms DESC
                LIMIT ?
                """,
                (ch, cur_ver, limit),
            ).fetchall()
        elif scope == "all":
            rows = self.conn.execute(
                """
                SELECT * FROM sessions
                WHERE channel = ?
                ORDER BY started_at_ms DESC
                LIMIT ?
                """,
                (ch, limit),
            ).fetchall()
        else:
            # Default 'current': active environment + active major version (e.g. 4.10.3 or 5.0.0)
            rows = self.conn.execute(
                """
                SELECT * FROM sessions
                WHERE channel = ? AND game_version = ?
                ORDER BY started_at_ms DESC
                LIMIT ?
                """,
                (ch, cur_ver, limit),
            ).fetchall()

        out = []
        for r in rows:
            d = dict(r)
            d["duration_s"] = max(1, int((d["ended_at_ms"] - d["started_at_ms"]) / 1000))
            if d["start_uec"] is not None and d["end_uec"] is not None:
                d["uec_delta"] = d["end_uec"] - d["start_uec"]
            else:
                d["uec_delta"] = 0
            # Attach distinct place names visited in this session
            places = self.conn.execute(
                """
                SELECT DISTINCT location_name FROM location_visits
                WHERE session_id = ? ORDER BY id ASC LIMIT 8
                """,
                (d["id"],),
            ).fetchall()
            d["places"] = [p["location_name"] for p in places]
            out.append(d)
        return out

    def get_session_detail(self, session_id: int) -> dict[str, Any] | None:
        self.flush(force_session=True)
        row = self.conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            return None
        session = dict(row)
        session["duration_s"] = max(
            1, int((session["ended_at_ms"] - session["started_at_ms"]) / 1000)
        )
        session["uec_delta"] = (
            (session["end_uec"] - session["start_uec"])
            if session["start_uec"] is not None and session["end_uec"] is not None
            else 0
        )
        visits = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM location_visits WHERE session_id = ? ORDER BY entered_at_ms ASC",
                (session_id,),
            ).fetchall()
        ]
        jumps = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM quantum_jumps WHERE session_id = ? ORDER BY started_at_ms ASC",
                (session_id,),
            ).fetchall()
        ]
        samples = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM flight_samples WHERE session_id = ? ORDER BY ts_ms ASC LIMIT 600",
                (session_id,),
            ).fetchall()
        ]
        events = [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM timeline_events WHERE session_id = ? ORDER BY ts_ms DESC LIMIT 100",
                (session_id,),
            ).fetchall()
        ]
        return {
            "session": session,
            "visits": visits,
            "jumps": jumps,
            "samples": samples,
            "events": events,
        }

    @staticmethod
    def _compute_vibrancy(visits: int, last_visit_ms: int | None, now_ms: int) -> tuple[str, float | None]:
        """Classify passport recency + visit frequency into a vibrancy tier."""
        if not visits or not last_visit_ms:
            return "uncharted", None
        age_hours = max(0.0, (now_ms - last_visit_ms) / 3_600_000.0)
        if (age_hours <= 24.0 and visits >= 3) or (age_hours <= 168.0 and visits >= 8):
            return "radiant", round(age_hours, 2)
        if age_hours <= 48.0 or (age_hours <= 336.0 and visits >= 4):
            return "fresh", round(age_hours, 2)
        if age_hours <= 168.0 or (age_hours <= 720.0 and visits >= 6):
            return "active", round(age_hours, 2)
        if age_hours <= 720.0:
            return "fading", round(age_hours, 2)
        return "dormant", round(age_hours, 2)

    def get_passport(self, channel: str | None = None) -> dict[str, Any]:
        """Compute Exploration Passport completion & recency aging for the active environment."""
        self.flush(force_session=True)
        ch = (channel or self.catalog.channel or "live").lower()
        now_ms = int(time.time() * 1000)
        visited_rows = self.conn.execute(
            """
            SELECT lv.location_uuid, COUNT(*) AS visits, MAX(lv.entered_at_ms) AS last_visit_ms
            FROM location_visits lv
            JOIN sessions s ON s.id = lv.session_id
            WHERE lv.location_uuid IS NOT NULL AND s.channel = ?
            GROUP BY lv.location_uuid
            """,
            (ch,),
        ).fetchall()
        visited_map = {r["location_uuid"]: dict(r) for r in visited_rows}

        # Roll up visits & most recent timestamp onto parent planets/moons
        expanded: dict[str, dict[str, Any]] = {
            uid: dict(info) for uid, info in visited_map.items()
        }
        for uid, info in visited_map.items():
            loc = self.catalog.by_uuid.get(uid)
            while loc and loc.get("parent_uuid"):
                p_uid = loc["parent_uuid"]
                if p_uid not in expanded:
                    expanded[p_uid] = {
                        "location_uuid": p_uid,
                        "visits": int(info["visits"]),
                        "last_visit_ms": info["last_visit_ms"],
                    }
                else:
                    expanded[p_uid]["visits"] = int(expanded[p_uid]["visits"]) + int(info["visits"])
                    if info["last_visit_ms"] and (
                        not expanded[p_uid]["last_visit_ms"]
                        or info["last_visit_ms"] > expanded[p_uid]["last_visit_ms"]
                    ):
                        expanded[p_uid]["last_visit_ms"] = info["last_visit_ms"]
                loc = self.catalog.by_uuid.get(p_uid)

        targets = self.catalog.get_passport_targets()
        systems_out = {}
        total_targets = 0
        total_visited = 0

        for sys_name, locs in targets.items():
            entries = []
            sys_visited = 0
            for loc in locs:
                v = expanded.get(loc["uuid"])
                is_v = v is not None
                if is_v:
                    sys_visited += 1
                v_count = int(v["visits"]) if v else 0
                last_ms = v["last_visit_ms"] if v else None
                vibrancy, age_hours = self._compute_vibrancy(v_count, last_ms, now_ms)
                entries.append(
                    {
                        "uuid": loc["uuid"],
                        "name": loc["name"],
                        "type": loc["type"],
                        "parent_name": self.catalog.by_uuid.get(loc.get("parent_uuid") or "", {}).get(
                            "name", ""
                        ),
                        "visited": is_v,
                        "visits": v_count,
                        "last_visit_ms": last_ms,
                        "age_hours": age_hours,
                        "vibrancy": vibrancy,
                    }
                )
            total_targets += len(locs)
            total_visited += sys_visited
            systems_out[sys_name] = {
                "visited": sys_visited,
                "total": len(locs),
                "pct": round((sys_visited / len(locs)) * 100.0, 1) if locs else 0.0,
                "locations": entries,
            }

        totals_row = self.conn.execute(
            """
            SELECT COUNT(*) AS sessions,
                   COALESCE(SUM(qt_distance_m), 0) AS total_qt_m,
                   COALESCE(SUM(sublight_distance_m), 0) AS total_sublight_m,
                   COALESCE(SUM(landings), 0) AS total_landings,
                   COALESCE(SUM(jumps_count), 0) AS total_jumps,
                   COALESCE(MAX(peak_g), 0) AS record_g
            FROM sessions
            WHERE channel = ?
            """,
            (ch,),
        ).fetchone()

        return {
            "channel": ch,
            "major_version": self.catalog.current_major_version(ch),
            "overall": {
                "visited": total_visited,
                "total": total_targets,
                "pct": round((total_visited / total_targets) * 100.0, 1) if total_targets else 0.0,
            },
            "career": dict(totals_row) if totals_row else {},
            "systems": systems_out,
        }

    def export_all(self) -> dict[str, Any]:
        return {
            "exported_at_ms": int(time.time() * 1000),
            "sessions": self.list_sessions(limit=500, scope="all_envs"),
            "map_overlay": self.get_map_overlay_data(scope="all"),
            "passport": self.get_passport(),
        }

    def clear_all_data(self) -> None:
        self._sample_buffer.clear()
        self._event_buffer.clear()
        self._dirty = False
        self.conn.executescript(
            """
            DELETE FROM timeline_events;
            DELETE FROM flight_samples;
            DELETE FROM quantum_jumps;
            DELETE FROM location_visits;
            DELETE FROM sessions;
            """
        )
        self.conn.commit()
        self.active_session_id = None
        self._current_loc_key = None
        self._current_visit_id = None
        self._qt_active = False
        self._was_landed = None
