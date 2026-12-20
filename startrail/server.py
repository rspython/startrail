"""FastAPI local web server and WebSocket telemetry hub for StarTrail."""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from startrail import __version__
from startrail.catalog import StarmapCatalog
from startrail.config import (
    AppConfig,
    CoPilotConfig,
    MESSAGE_CATALOG,
    PROFILE_PRESETS,
    load_config,
    public_config_dict,
    save_config,
)
from startrail.copilot import CoPilotEngine, MESSAGE_BY_KEY, PRIORITY_RANK
from startrail.grpc_client import TelemetryConnectionState, stream_live_telemetry
from startrail.simulator import SCENARIOS, stream_simulated_telemetry
from startrail.storage import FlightRecorder

WEB_DIR = Path(__file__).resolve().parent / "web"


class RuntimeState:
    def __init__(self) -> None:
        self.config: AppConfig = load_config()
        self.catalog = StarmapCatalog(channel=self.config.starmap_channel)
        self.recorder = FlightRecorder(self.catalog)
        self.copilot = CoPilotEngine(self.config.copilot)
        self.conn = TelemetryConnectionState()
        self.latest_frame: dict[str, Any] | None = None
        self.latest_map_meta: dict[str, Any] | None = None
        self.recent_alerts: list[dict[str, Any]] = []
        self.clients: set[WebSocket] = set()
        self.audio_owner: WebSocket | None = None
        self.startup_version_info: dict[str, Any] | None = None
        self._stop_worker: asyncio.Event | None = None
        self._worker_task: asyncio.Task | None = None
        self._version_task: asyncio.Task | None = None

    async def broadcast(self, payload: dict[str, Any]) -> None:
        if not self.clients:
            return
        dead: list[WebSocket] = []
        for ws in list(self.clients):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)
            if self.audio_owner is ws:
                self.audio_owner = None

    async def broadcast_alerts(self, alerts: list[dict[str, Any]]) -> None:
        """Send audible 'alerts' strictly to the SINGLE audio_owner tab; all other tabs get visual-only."""
        if not self.clients or not alerts:
            return
        dead: list[WebSocket] = []
        for ws in list(self.clients):
            msg_type = "alerts" if ws is self.audio_owner else "alerts_visual"
            try:
                await ws.send_json({"type": msg_type, "alerts": alerts})
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)
            if self.audio_owner is ws:
                self.audio_owner = None

    async def claim_audio_owner(self, ws: WebSocket) -> None:
        """Grant sole voice-output ownership to one WebSocket and disarm all other open tabs."""
        prev = self.audio_owner
        self.audio_owner = ws
        for other in list(self.clients):
            if other is not ws:
                try:
                    await other.send_json({"type": "audio_disarmed"})
                except Exception:
                    self.clients.discard(other)
        if prev is not None and prev not in self.clients:
            pass

    def _emit_status_sync(self) -> None:
        asyncio.create_task(
            self.broadcast(
                {
                    "type": "status",
                    "connection": {
                        "mode": self.config.mode,
                        "status": self.conn.status,
                        "detail": self.conn.detail,
                        "frames_received": self.conn.frames_received,
                    },
                }
            )
        )

    async def run_startup_version_check(self) -> None:
        """Check upstream LIVE/PTU versions on service startup and notify UI if data is out of date."""
        try:
            info = await self.catalog.check_upstream_versions()
            self.startup_version_info = info
            up = info.get("upstream") or {}
            loc = info.get("local") or {}
            live_needs = bool(up.get("live_version") and not (loc.get("live") or {}).get("aligned"))
            ptu_needs = bool(up.get("ptu_active") and not (loc.get("ptu") or {}).get("aligned"))
            if live_needs or ptu_needs:
                await self.broadcast({"type": "version_update", "versions": info})
        except Exception:
            pass

    async def start_worker(self) -> None:
        await self.stop_worker()
        self._stop_worker = asyncio.Event()
        self._worker_task = asyncio.create_task(self._run_loop(self._stop_worker))

    async def stop_worker(self) -> None:
        if self._stop_worker:
            self._stop_worker.set()
        if self._worker_task:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except (asyncio.CancelledError, Exception):
                pass
            self._worker_task = None

    async def _run_loop(self, stop_event: asyncio.Event) -> None:
        self.copilot.reset_state()
        if self.config.mode == "live":
            stream = stream_live_telemetry(
                host=self.config.grpc_host,
                port=self.config.grpc_port,
                passphrase=self.config.passphrase,
                state=self.conn,
                stop_event=stop_event,
                on_status=self._emit_status_sync,
            )
        else:
            self.conn.status = "SIMULATOR"
            sc_meta = SCENARIOS.get(self.config.simulator_scenario, SCENARIOS["stanton_cargo"])
            self.conn.detail = f"Simulator active: {sc_meta['name']}"
            self._emit_status_sync()
            stream = stream_simulated_telemetry(
                get_scenario=lambda: self.config.simulator_scenario,
                catalog=self.catalog,
                stop_event=stop_event,
            )

        frame_counter = 0
        async for frame in stream:
            if stop_event.is_set():
                break
            self.latest_frame = frame
            self.latest_map_meta = self.recorder.ingest(frame)
            alerts = self.copilot.evaluate(frame)

            if alerts:
                for a in alerts:
                    self.recent_alerts.insert(0, a)
                    self.recorder.record_event(
                        "copilot",
                        a["badge"],
                        a["text"],
                        severity=a["severity"],
                        ts_ms=a["ts_ms"],
                    )
                self.recent_alerts = self.recent_alerts[:40]
                await self.broadcast_alerts(alerts)

            frame_counter += 1
            # Broadcast frames at 10 Hz to WebSocket UI (skip serialization if no browser tab is open)
            if self.clients and (frame_counter % 2 == 0 or alerts):
                await self.broadcast(
                    {
                        "type": "telemetry",
                        "frame": frame,
                        "map_meta": self.latest_map_meta,
                        "connection": {
                            "mode": self.config.mode,
                            "status": self.conn.status,
                            "detail": self.conn.detail,
                            "frames_received": self.conn.frames_received,
                        },
                    }
                )


runtime = RuntimeState()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await runtime.start_worker()
    runtime._version_task = asyncio.create_task(runtime.run_startup_version_check())
    try:
        yield
    finally:
        if runtime._version_task and not runtime._version_task.done():
            runtime._version_task.cancel()
        await runtime.stop_worker()
        runtime.recorder.close()


app = FastAPI(
    title="StarTrail",
    version=__version__,
    description="Unofficial local flight recorder, starmap, and GPWS co-pilot for Star Citizen.",
    lifespan=lifespan,
)


class ConnectionUpdate(BaseModel):
    mode: str | None = None
    grpc_host: str | None = None
    grpc_port: int | None = None
    passphrase: str | None = None
    simulator_scenario: str | None = None


class CoPilotUpdate(BaseModel):
    enabled: bool | None = None
    profile: str | None = None
    voice_persona: str | None = None
    volume: float | None = None
    voice_rate: float | None = None
    voice_pitch: float | None = None
    voice_name: str | None = None
    use_tones: bool | None = None
    use_speech: bool | None = None
    messages: dict[str, bool] | None = None
    over_g_threshold: float | None = None
    gear_warn_agl_m: float | None = None
    qt_eta_warn_s: float | None = None


class ChannelSwitchRequest(BaseModel):
    channel: str


class CustomImportRequest(BaseModel):
    channel: str = "ptu"
    version_label: str = ""
    payload: Any


@app.get("/api/health")
async def api_health() -> dict[str, Any]:
    return {
        "name": "StarTrail",
        "version": __version__,
        "mode": runtime.config.mode,
        "status": runtime.conn.status,
        "starmap_channel": runtime.catalog.channel,
        "starmap_version": runtime.catalog.meta.get("game_version", ""),
        "starmap_major_version": runtime.catalog.current_major_version(),
        "catalog_count": len(runtime.catalog.locations),
        "systems": runtime.catalog.systems,
        "ws_clients": len(runtime.clients),
        "has_audio_owner": runtime.audio_owner is not None,
    }


@app.get("/api/config")
async def api_get_config() -> dict[str, Any]:
    return {
        "config": public_config_dict(runtime.config),
        "scenarios": list(SCENARIOS.values()),
        "profiles": list(PROFILE_PRESETS.keys()),
        "message_catalog": MESSAGE_CATALOG,
    }


@app.post("/api/connection")
async def api_update_connection(body: ConnectionUpdate) -> dict[str, Any]:
    restart_needed = False
    if body.mode in ("live", "simulator") and body.mode != runtime.config.mode:
        runtime.config.mode = body.mode
        restart_needed = True
    if body.grpc_host is not None and body.grpc_host.strip():
        runtime.config.grpc_host = body.grpc_host.strip()
        restart_needed = True
    if body.grpc_port is not None and 1 <= body.grpc_port <= 65535:
        runtime.config.grpc_port = body.grpc_port
        restart_needed = True
    if body.passphrase is not None:
        runtime.config.passphrase = body.passphrase.strip()
        restart_needed = True
    if body.simulator_scenario in SCENARIOS:
        if body.simulator_scenario != runtime.config.simulator_scenario:
            runtime.config.simulator_scenario = body.simulator_scenario
            runtime.copilot.reset_state()
            runtime.recorder.start_new_session()
            if runtime.config.mode == "simulator":
                sc_meta = SCENARIOS[body.simulator_scenario]
                runtime.conn.detail = f"Simulator active: {sc_meta['name']}"
                runtime._emit_status_sync()

    save_config(runtime.config)
    if restart_needed:
        runtime.recorder.start_new_session()
        await runtime.start_worker()
    return {"ok": True, "config": public_config_dict(runtime.config)}


@app.post("/api/copilot")
async def api_update_copilot(body: CoPilotUpdate) -> dict[str, Any]:
    data = runtime.config.copilot.model_dump()
    patch = body.model_dump(exclude_none=True)
    if "profile" in patch and patch["profile"] in PROFILE_PRESETS:
        preset = PROFILE_PRESETS[patch["profile"]]
        data["messages"] = dict(preset["messages"])
        data["profile"] = patch["profile"]
    if "messages" in patch:
        merged = dict(data.get("messages") or {})
        merged.update(patch["messages"])
        data["messages"] = merged
        if "profile" not in patch:
            data["profile"] = "custom"
    for k, v in patch.items():
        if k not in ("messages", "profile"):
            data[k] = v
    runtime.config.copilot = CoPilotConfig.model_validate(data)
    runtime.copilot.update_config(runtime.config.copilot)
    save_config(runtime.config)
    return {"ok": True, "copilot": runtime.config.copilot.model_dump()}


@app.post("/api/copilot/test/{msg_key}")
async def api_test_alert(msg_key: str) -> dict[str, Any]:
    template = MESSAGE_BY_KEY.get(msg_key)
    if not template:
        raise HTTPException(status_code=404, detail="Unknown callout key")
    alert = {
        "id": msg_key,
        "key": msg_key,
        "category": template["group"],
        "severity": template["severity"],
        "priority": PRIORITY_RANK.get(template["severity"], 2),
        "tone": template["tone"],
        "text": template["sample"],
        "badge": template["label"].upper(),
        "ts_ms": int(time.time() * 1000),
    }
    runtime.recent_alerts.insert(0, alert)
    runtime.recent_alerts = runtime.recent_alerts[:40]
    await runtime.broadcast_alerts([alert])
    return {"ok": True, "alert": alert}


@app.get("/api/starmap")
async def api_starmap(system: str = "stanton", scope: str = "session") -> dict[str, Any]:
    s = system.lower()
    if s not in runtime.catalog.systems and runtime.catalog.systems:
        s = runtime.catalog.systems[0]
    sc = "all" if scope == "all" else "session"
    return {
        "channel": runtime.catalog.channel,
        "meta": runtime.catalog.meta,
        "channels": {
            "live": runtime.catalog.get_channel_summary("live"),
            "ptu": runtime.catalog.get_channel_summary("ptu"),
        },
        "system": s,
        "systems": runtime.catalog.systems,
        "source": runtime.catalog.source,
        "overlay_scope": sc,
        "active_session_id": runtime.recorder.active_session_id,
        "locations": runtime.catalog.get_system_locations(s),
        "overlay": runtime.recorder.get_map_overlay_data(scope=sc),
    }


@app.get("/api/starmap/versions")
async def api_starmap_versions() -> dict[str, Any]:
    info = await runtime.catalog.check_upstream_versions()
    runtime.startup_version_info = info
    return info


@app.post("/api/starmap/channel")
async def api_starmap_channel(body: ChannelSwitchRequest) -> dict[str, Any]:
    ch = body.channel.lower()
    if ch not in ("live", "ptu"):
        raise HTTPException(status_code=400, detail="Channel must be 'live' or 'ptu'")
    runtime.config.starmap_channel = ch
    save_config(runtime.config)
    runtime.catalog.load(ch)
    # Separate new telemetry into a clean sortie tagged with the switched environment & major version
    runtime.recorder.start_new_session()
    return {
        "ok": True,
        "channel": runtime.catalog.channel,
        "meta": runtime.catalog.meta,
        "count": len(runtime.catalog.locations),
    }


@app.post("/api/starmap/refresh")
async def api_starmap_refresh(channel: str | None = None) -> dict[str, Any]:
    target = (channel or runtime.catalog.channel).lower()
    if target not in ("live", "ptu"):
        raise HTTPException(status_code=400, detail="Channel must be 'live' or 'ptu'")
    try:
        info = await runtime.catalog.refresh_channel(target)
        runtime.startup_version_info = info
        return {"ok": True, "channel": target, "versions": info}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to refresh {target.upper()} catalog: {exc}")


@app.post("/api/starmap/import")
async def api_starmap_import(body: CustomImportRequest) -> dict[str, Any]:
    try:
        summary = runtime.catalog.import_custom_positions(
            channel=body.channel,
            raw_payload=body.payload,
            version_label=body.version_label,
        )
        return {"ok": True, "summary": summary}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Import failed: {exc}")


@app.get("/api/sessions")
async def api_sessions(
    limit: int = 60,
    scope: str = "current",
    channel: str | None = None,
) -> dict[str, Any]:
    ch = (channel or runtime.catalog.channel or "live").lower()
    if ch not in ("live", "ptu"):
        ch = runtime.catalog.channel
    sc = scope if scope in ("current", "historic", "all") else "current"
    counts = runtime.recorder.count_sessions_by_scope(channel=ch)
    return {
        "active_session_id": runtime.recorder.active_session_id,
        "channel": ch,
        "scope": sc,
        "current_version": counts["current_version"],
        "current_count": counts["current_count"],
        "historic_count": counts["historic_count"],
        "sessions": runtime.recorder.list_sessions(limit=limit, channel=ch, scope=sc),
    }


@app.get("/api/sessions/{session_id}")
async def api_session_detail(session_id: int) -> dict[str, Any]:
    detail = runtime.recorder.get_session_detail(session_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Session not found")
    return detail


@app.get("/api/passport")
async def api_passport(channel: str | None = None) -> dict[str, Any]:
    ch = (channel or runtime.catalog.channel or "live").lower()
    if ch not in ("live", "ptu"):
        ch = runtime.catalog.channel
    return runtime.recorder.get_passport(channel=ch)


@app.get("/api/data/export")
async def api_export_data() -> JSONResponse:
    return JSONResponse(
        content=runtime.recorder.export_all(),
        headers={"Content-Disposition": "attachment; filename=startrail-export.json"},
    )


@app.post("/api/data/clear")
async def api_clear_data() -> dict[str, Any]:
    runtime.recorder.clear_all_data()
    runtime.recent_alerts.clear()
    await runtime.broadcast({"type": "data_cleared"})
    return {"ok": True}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    runtime.clients.add(ws)
    try:
        await ws.send_json(
            {
                "type": "hello",
                "version": __version__,
                "connection": {
                    "mode": runtime.config.mode,
                    "status": runtime.conn.status,
                    "detail": runtime.conn.detail,
                    "frames_received": runtime.conn.frames_received,
                },
                "frame": runtime.latest_frame,
                "map_meta": runtime.latest_map_meta,
                "recent_alerts": runtime.recent_alerts[:12],
                "version_check": runtime.startup_version_info,
            }
        )
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            mtype = msg.get("type")
            if mtype == "claim_audio":
                await runtime.claim_audio_owner(ws)
            elif mtype == "release_audio" and runtime.audio_owner is ws:
                runtime.audio_owner = None
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        runtime.clients.discard(ws)
        if runtime.audio_owner is ws:
            runtime.audio_owner = None


# Static frontend assets
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(str(WEB_DIR / "index.html"))
