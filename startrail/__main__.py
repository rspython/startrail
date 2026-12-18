"""CLI entry point for StarTrail."""

from __future__ import annotations

import argparse
import threading
import time
import webbrowser

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="startrail",
        description="StarTrail - Unofficial flight logbook, starmap, and GPWS voice co-pilot for Star Citizen.",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host (use 0.0.0.0 to open the UI from another device on your local LAN). Default: 127.0.0.1",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8420,
        help="HTTP/WebSocket port. Default: 8420",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not automatically open the browser on startup.",
    )
    args = parser.parse_args()

    url = f"http://127.0.0.1:{args.port}"
    print(f"\n  StarTrail Flight Recorder & GPWS Co-Pilot")
    print(f"  Local UI : {url}")
    if args.host == "0.0.0.0":
        print(f"  LAN Mode : Listening on all local interfaces (port {args.port})")
    print("  Unofficial, independent project - not endorsed or supported by RSI / CIG.\n")

    if not args.no_open:
        def _open() -> None:
            time.sleep(1.1)
            webbrowser.open(url)

        threading.Thread(target=_open, daemon=True).start()

    uvicorn.run(
        "startrail.server:app",
        host=args.host,
        port=args.port,
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    main()
