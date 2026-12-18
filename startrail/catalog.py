"""Static Star Citizen starmap coordinate catalog loader and location matcher.

Coordinates sourced from the community Star Citizen Wiki API
(https://api.star-citizen.wiki/api/locations/positions).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import httpx

from startrail.config import CATALOG_PATH

WIKI_POSITIONS_URL = "https://api.star-citizen.wiki/api/locations/positions"

# Curated biome color accents for planets and stars (purely visual cartography, no CIG assets)
BODY_PALETTE: dict[str, str] = {
    "stanton": "#F2C679",
    "pyro": "#E86A3B",
    "nyx": "#A9C4E4",
    "hurston": "#C88A56",
    "crusader": "#D99588",
    "arccorp": "#B36A5E",
    "microtech": "#9BD1E5",
    "aberdeen": "#C4A85A",
    "arial": "#D07D4B",
    "ita": "#A48B74",
    "magda": "#9B7F8C",
    "cellin": "#959BA4",
    "daymar": "#D2A77C",
    "yela": "#B5C5D1",
    "lyria": "#B8C7D6",
    "wala": "#7FA9A6",
    "calliope": "#8AA2B0",
    "clio": "#6FA29C",
    "euterpe": "#9EB6C9",
    "pyro i": "#B67C64",
    "monox": "#C47D55",
    "bloom": "#6EA389",
    "pyro iv": "#A57B6B",
    "pyro v": "#C9925B",
    "terminus": "#6F889B",
    "nyx i": "#8B8178",
    "nyx ii": "#A18E7C",
    "nyx iii": "#6E8EA8",
}

MAJOR_TYPES = {"Star", "Planet", "Moon", "LandingZone", "Manmade", "Anomaly"}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


class StarmapCatalog:
    def __init__(self, path: Path = CATALOG_PATH) -> None:
        self.path = path
        self.source: str = WIKI_POSITIONS_URL
        self.locations: list[dict[str, Any]] = []
        self.by_uuid: dict[str, dict[str, Any]] = {}
        self.by_name_norm: dict[str, list[dict[str, Any]]] = {}
        self.systems: list[str] = []
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.locations = []
            self.by_uuid = {}
            self.by_name_norm = {}
            self.systems = []
            return
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.source = raw.get("source", WIKI_POSITIONS_URL)
        self.locations = raw.get("locations", [])
        self.by_uuid = {loc["uuid"]: loc for loc in self.locations}
        self.by_name_norm = {}
        systems_set: set[str] = set()
        for loc in self.locations:
            sys_name = (loc.get("system") or "").lower()
            if sys_name:
                systems_set.add(sys_name)
            key = _norm(loc["name"])
            self.by_name_norm.setdefault(key, []).append(loc)
            loc["color"] = BODY_PALETTE.get(loc["name"].lower())
        preferred_order = ["stanton", "pyro", "nyx"]
        self.systems = [s for s in preferred_order if s in systems_set] + sorted(
            s for s in systems_set if s not in preferred_order
        )

    def match_name(
        self, name: str | None, system_hint: str | None = None
    ) -> dict[str, Any] | None:
        if not name:
            return None
        key = _norm(name)
        if not key:
            return None
        candidates = self.by_name_norm.get(key)
        if not candidates:
            # Strip common suffixes like " System" or " Orbit"
            for suffix in ("system", "orbit", "station", "harbor"):
                if key.endswith(suffix):
                    candidates = self.by_name_norm.get(key[: -len(suffix)])
                    if candidates:
                        break
        if not candidates:
            # Partial substring match across major objects first
            for loc in self.locations:
                lk = _norm(loc["name"])
                if key == lk or (len(key) >= 4 and (key in lk or lk in key)):
                    if not system_hint or loc.get("system") == system_hint.lower():
                        return loc
            return None
        if system_hint:
            sh = system_hint.lower()
            for c in candidates:
                if c.get("system") == sh and not c.get("hidden"):
                    return c
            for c in candidates:
                if c.get("system") == sh:
                    return c
        # Prefer visible / major objects
        candidates_sorted = sorted(
            candidates,
            key=lambda c: (
                bool(c.get("hidden")),
                c.get("type") not in MAJOR_TYPES,
            ),
        )
        return candidates_sorted[0]

    def match_hierarchy(
        self, hierarchy: list[dict[str, str]]
    ) -> dict[str, Any] | None:
        """Resolve an ActorLocation.hierarchy list (outermost first) to the deepest known starmap node."""
        if not hierarchy:
            return None
        system_hint: str | None = None
        first_name = (hierarchy[0].get("display_name") or hierarchy[0].get("id") or "").lower()
        for s in self.systems:
            if s in first_name:
                system_hint = s
                break

        # Walk from innermost to outermost to find the most specific catalog entry
        for item in reversed(hierarchy):
            for candidate_str in (item.get("display_name"), item.get("id")):
                hit = self.match_name(candidate_str, system_hint=system_hint)
                if hit:
                    return hit
        return None

    def distance_between(self, uuid_a: str, uuid_b: str) -> float | None:
        a = self.by_uuid.get(uuid_a)
        b = self.by_uuid.get(uuid_b)
        if not a or not b:
            return None
        dx = a["x"] - b["x"]
        dy = a["y"] - b["y"]
        dz = a["z"] - b["z"]
        return math.sqrt(dx * dx + dy * dy + dz * dz)

    def get_system_locations(self, system: str) -> list[dict[str, Any]]:
        s = system.lower()
        return [loc for loc in self.locations if loc.get("system") == s]

    def get_passport_targets(self) -> dict[str, list[dict[str, Any]]]:
        """Return curated discoverable targets per system for the Exploration Passport."""
        result: dict[str, list[dict[str, Any]]] = {}
        for s in self.systems:
            items = []
            for loc in self.locations:
                if loc.get("system") != s:
                    continue
                t = loc.get("type")
                if loc.get("hidden") and t != "Anomaly":
                    continue
                if t in ("Planet", "Moon", "LandingZone", "Manmade", "Anomaly"):
                    # Skip noisy individual Comm Arrays from the primary passport list
                    if loc["name"].startswith("Comm Array "):
                        continue
                    items.append(loc)
            items.sort(
                key=lambda x: (
                    {"Planet": 0, "Moon": 1, "LandingZone": 2, "Manmade": 3, "Anomaly": 4}.get(
                        x["type"], 9
                    ),
                    x["name"],
                )
            )
            result[s] = items
        return result

    async def refresh_from_wiki(self) -> int:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.get(WIKI_POSITIONS_URL)
            resp.raise_for_status()
            payload = resp.json()
        raw = payload.get("data", [])
        cleaned = []
        for x in raw:
            name = (x.get("name") or "").strip()
            if not name or name.startswith("<=") or name == "UNINITIALIZED":
                continue
            cleaned.append(
                {
                    "uuid": x["uuid"],
                    "name": name,
                    "type": x.get("type") or "Unknown",
                    "system": (x.get("system") or "").lower(),
                    "parent_uuid": x.get("parent_uuid"),
                    "hidden": bool(x.get("hidden", False)),
                    "qt_valid": bool(x.get("qt_valid", False)),
                    "x": float(x.get("x", 0.0)),
                    "y": float(x.get("y", 0.0)),
                    "z": float(x.get("z", 0.0)),
                }
            )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(
                {"source": WIKI_POSITIONS_URL, "count": len(cleaned), "locations": cleaned},
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        self.load()
        return len(cleaned)
