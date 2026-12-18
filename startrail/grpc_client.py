"""Async gRPC client for Star Citizen's local GameTelemetryService.

Connects read-only to 127.0.0.1:2942 (configurable) using the Bearer passphrase
displayed in Star Citizen's Comms settings. Strictly read-only per RSI Developer
Terms Section 4 (no automated gameplay actions).
"""

from __future__ import annotations

import asyncio
from typing import AsyncIterator, Callable

import grpc

from startrail.models import proto_to_frame
from startrail.proto import api_pb2, api_pb2_grpc


class TelemetryConnectionState:
    def __init__(self) -> None:
        self.status: str = "DISCONNECTED"  # DISCONNECTED | CONNECTING | LIVE | AUTH_ERROR | UNAVAILABLE | SIMULATOR
        self.detail: str = "Waiting for Star Citizen telemetry stream"
        self.frames_received: int = 0
        self.last_frame_ms: int = 0


async def stream_live_telemetry(
    host: str,
    port: int,
    passphrase: str,
    state: TelemetryConnectionState,
    stop_event: asyncio.Event,
    on_status: Callable[[], None] | None = None,
) -> AsyncIterator[dict]:
    """Yield normalized telemetry frames from Star Citizen with automatic reconnect."""
    target = f"{host}:{port}"
    backoff = 1.0

    while not stop_event.is_set():
        token = (passphrase or "").strip()
        if not token:
            state.status = "AUTH_ERROR"
            state.detail = (
                "No telemetry passphrase configured. Copy the passphrase from "
                "Star Citizen → Settings → Comms and save it in Setup."
            )
            if on_status:
                on_status()
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
            continue

        state.status = "CONNECTING"
        state.detail = f"Connecting to Star Citizen gRPC at {target}..."
        if on_status:
            on_status()

        channel = grpc.aio.insecure_channel(
            target,
            options=[
                ("grpc.keepalive_time_ms", 10_000),
                ("grpc.keepalive_timeout_ms", 5_000),
            ],
        )
        try:
            stub = api_pb2_grpc.GameTelemetryServiceStub(channel)
            metadata = (("authorization", f"Bearer {token}"),)
            call = stub.TelemetryStream(api_pb2.TelemetryStreamRequest(), metadata=metadata)

            first = True
            async for resp in call:
                if stop_event.is_set():
                    call.cancel()
                    break
                if first:
                    first = False
                    backoff = 1.0
                    state.status = "LIVE"
                    state.detail = f"Streaming live telemetry from {target}"
                    if on_status:
                        on_status()
                frame = proto_to_frame(resp, source="live")
                state.frames_received += 1
                state.last_frame_ms = frame["timestamp_ms"]
                yield frame

        except grpc.aio.AioRpcError as exc:
            code = exc.code()
            if code == grpc.StatusCode.UNAUTHENTICATED:
                state.status = "AUTH_ERROR"
                state.detail = (
                    "Authentication rejected (UNAUTHENTICATED). Check or refresh your "
                    "Comms passphrase in Star Citizen."
                )
                backoff = min(backoff * 1.5, 6.0)
            elif code == grpc.StatusCode.RESOURCE_EXHAUSTED:
                state.status = "AUTH_ERROR"
                state.detail = "Rate-limited after invalid passphrase attempts; retrying shortly."
                backoff = 2.0
            elif code == grpc.StatusCode.UNAVAILABLE:
                state.status = "UNAVAILABLE"
                state.detail = (
                    f"Star Citizen telemetry server unavailable at {target}. "
                    "Ensure the game is running and telemetry is enabled."
                )
                backoff = min(backoff * 1.5, 5.0)
            else:
                state.status = "DISCONNECTED"
                state.detail = f"gRPC stream ended ({code.name}): {exc.details() or 'reconnecting'}"
                backoff = min(backoff * 1.5, 5.0)
            if on_status:
                on_status()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            state.status = "DISCONNECTED"
            state.detail = f"Telemetry client error: {exc}"
            if on_status:
                on_status()
            backoff = min(backoff * 1.5, 5.0)
        finally:
            await channel.close()

        if not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
