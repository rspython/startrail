"""Channel-aware (LIVE / PTU) Star Citizen starmap coordinate catalog & version verifier.

- LIVE catalog: synced from Star Citizen Wiki API (https://api.star-citizen.wiki/api/locations/positions)
  and verified against https://api.star-citizen.wiki/api/game-versions + https://api.uexcorp.space/2.0/game_versions.
- PTU catalog: uses the newest PTU build from Star Citizen Wiki API when available, or pairs
  the latest DataForge 3D coordinate base with newly added PTU locations discovered via UEX Corp
  API (tagged as approximate surface/orbital coordinates until exact Data.p4k coordinates drop),
  and also supports importing a local starmap_positions.json extracted from PTU Data.p4k.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from pathlib import Path
from typing import Any

import httpx

from startrail.config import (
    CATALOG_LIVE_PATH,
    CATALOG_PTU_PATH,
    LEGACY_CATALOG_PATH,
)

WIKI_POSITIONS_URL = "https://api.star-citizen.wiki/api/locations/positions"
WIKI_VERSIONS_URL = "https://api.star-citizen.wiki/api/game-versions"
UEX_VERSIONS_URL = "https://api.uexcorp.space/2.0/game_versions"
UEX_BASE_URL = "https://api.uexcorp.space/2.0"

UEX_SYSTEM_IDS = {
    55: "nyx",
    64: "pyro",
    68: "stanton",
}

# Known alias map so UEX names don't duplicate existing Wiki DataForge entries
UEX_ALIASES = {
    "stantongatewaynyx": "stantongateway",
    "pyrogatewaynyx": "pyrogateway",
    "stantongatewaypyro": "stantongateway",
    "nyxgatewaypyro": "nyxgateway",
    "pyrogatewaystanton": "pyrogateway",
    "nyxgatewaystanton": "nyxgateway",
    "terragatewaystanton": "terragateway",
    "checkmatestation": "checkmate",
    "greenimperialhousingexchange": "grimhex",
    "deakinsresearch": "deakinsresearchoutpost",
    "hickesresearch": "hickesresearchoutpost",
    "shadyglen": "shadyglenfarms",
}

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
    "nyx i": "#7DA3B8",
    "nyx ii": "#A18E7C",
    "nyx iii": "#6E8EA8",
    "levski": "#F4B860",
}

MAJOR_TYPES = {
    "Star",
    "Planet",
    "Moon",
    "LandingZone",
    "Manmade",
    "Manmade_VisibleOnInteraction",
    "Anomaly",
}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def extract_major_version(raw: str | None) -> str:
    """Extract clean major/minor/patch version (e.g. '4.10.3' or '5.0.0'), ignoring build IDs."""
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", raw or "")
    return m.group(1) if m else ""


def _version_tuple(raw: str | None) -> tuple[int, ...]:
    """Convert a version string like '5.0.0-LIVE' into a comparable int tuple (5, 0, 0)."""
    mv = extract_major_version(raw)
    if not mv:
        return ()
    return tuple(int(p) for p in mv.split("."))


def _normalize_wiki_locations(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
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
                "approximate": bool(x.get("approximate", False)),
                "data_source": x.get("data_source", "wiki-dataforge"),
            }
        )
    return cleaned


def _deterministic_surface_offset(seed_text: str, radius_m: float) -> tuple[float, float, float]:
    """Place a PTU location with unknown exact surface XYZ cleanly onto its parent body's globe."""
    h = hashlib.sha256(seed_text.encode("utf-8")).digest()
    u = int.from_bytes(h[0:4], "big") / 2**32
    v = int.from_bytes(h[4:8], "big") / 2**32
    theta = u * 2.0 * math.pi
    phi = (v - 0.5) * math.pi * 0.72
    dx = radius_m * math.cos(phi) * math.cos(theta)
    dy = radius_m * math.cos(phi) * math.sin(theta)
    dz = radius_m * math.sin(phi)
    return (dx, dy, dz)


class StarmapCatalog:
    def __init__(self, channel: str = "live") -> None:
        self.channel: str = "ptu" if channel == "ptu" else "live"
        self.meta: dict[str, Any] = {}
        self.source: str = WIKI_POSITIONS_URL
        self.locations: list[dict[str, Any]] = []
        self.by_uuid: dict[str, dict[str, Any]] = {}
        self.by_name_norm: dict[str, list[dict[str, Any]]] = {}
        self.systems: list[str] = []
        self.upstream_versions: dict[str, Any] = {}
        self.load(self.channel)

    def _path_for(self, channel: str) -> Path:
        return CATALOG_PTU_PATH if channel == "ptu" else CATALOG_LIVE_PATH

    def get_channel_summary(self, channel: str) -> dict[str, Any]:
        p = self._path_for(channel)
        if not p.exists() and channel == "live" and LEGACY_CATALOG_PATH.exists():
            p = LEGACY_CATALOG_PATH
        if not p.exists():
            return {"channel": channel, "available": False, "count": 0, "game_version": "Not synced"}
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            return {
                "channel": channel,
                "available": True,
                "count": raw.get("count", len(raw.get("locations", []))),
                "game_version": raw.get("game_version") or "Unknown",
                "major_version": extract_major_version(raw.get("game_version")) or "Unknown",
                "wiki_build": raw.get("wiki_build") or "",
                "source": raw.get("source") or WIKI_POSITIONS_URL,
                "synced_at": raw.get("synced_at") or "",
                "ptu_additions": raw.get("ptu_additions", 0),
                "is_custom_import": bool(raw.get("is_custom_import", False)),
            }
        except Exception:
            return {"channel": channel, "available": False, "count": 0, "game_version": "Error", "major_version": ""}

    def current_major_version(self, channel: str | None = None) -> str:
        """Return the current major version (e.g. '4.10.3' or '5.0.0') for the given or active channel."""
        ch = (channel or self.channel or "live").lower()
        if ch == self.channel and self.meta.get("game_version"):
            return extract_major_version(self.meta.get("game_version"))
        summary = self.get_channel_summary(ch)
        return extract_major_version(summary.get("game_version"))

    def load(self, channel: str | None = None) -> None:
        if channel in ("live", "ptu"):
            self.channel = channel
        path = self._path_for(self.channel)
        if not path.exists():
            if CATALOG_LIVE_PATH.exists():
                path = CATALOG_LIVE_PATH
            elif LEGACY_CATALOG_PATH.exists():
                path = LEGACY_CATALOG_PATH
            else:
                self.locations = []
                self.by_uuid = {}
                self.by_name_norm = {}
                self.systems = []
                self.meta = {"channel": self.channel, "game_version": "None"}
                return

        raw = json.loads(path.read_text(encoding="utf-8"))
        self.source = raw.get("source", WIKI_POSITIONS_URL)
        gv = raw.get("game_version") or ("5.0.0-PTU" if self.channel == "ptu" else "4.10.3-LIVE")
        self.meta = {
            "channel": self.channel,
            "game_version": gv,
            "major_version": extract_major_version(gv),
            "wiki_build": raw.get("wiki_build") or "",
            "synced_at": raw.get("synced_at") or "",
            "ptu_additions": raw.get("ptu_additions", 0),
            "is_custom_import": bool(raw.get("is_custom_import", False)),
        }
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
        key = UEX_ALIASES.get(key, key)

        # Smart Jump Point / Gateway resolver (e.g. 'Nyx Jump Point', 'Stanton - Nyx Jump Point', 'Nyx Gateway')
        low = name.lower()
        if any(tok in low for tok in ("jump point", "jump gate", "gateway", "jumppoint", "jumpgate")):
            sh = (system_hint or "").lower()
            other_sys = None
            for target_sys in ("nyx", "pyro", "stanton", "terra", "magnus", "castra"):
                if target_sys != sh and target_sys in low:
                    other_sys = target_sys
                    break
            if other_sys:
                gw_hits: list[dict[str, Any]] = []
                for loc in self.locations:
                    if sh and loc.get("system") != sh:
                        continue
                    ln = loc["name"].lower()
                    if "clinic" in ln or "wreck" in ln:
                        continue
                    if other_sys in ln and any(t in ln for t in ("gateway", "jump point", "jump gate")):
                        gw_hits.append(loc)
                if gw_hits:
                    gw_hits.sort(
                        key=lambda c: (
                            bool(c.get("hidden")),
                            0 if c.get("type") == "Manmade" else (1 if c.get("type") in ("Anomaly", "JumpPoint") else 2),
                        )
                    )
                    return gw_hits[0]

        candidates = self.by_name_norm.get(key)
        if not candidates:
            for suffix in ("system", "orbit", "station", "harbor"):
                if key.endswith(suffix):
                    candidates = self.by_name_norm.get(key[: -len(suffix)])
                    if candidates:
                        break
        if not candidates:
            # Substring fallback: NEVER match a Star node (e.g. 'Stanton' inside 'Stanton - Nyx Jump Point')!
            sub_hits: list[dict[str, Any]] = []
            for loc in self.locations:
                if loc.get("type") == "Star":
                    continue
                if system_hint and loc.get("system") != system_hint.lower():
                    continue
                lk = _norm(loc["name"])
                if not lk or len(lk) < 4:
                    continue
                if key == lk or (len(key) >= 4 and (key in lk or lk in key)):
                    sub_hits.append(loc)
            if sub_hits:
                sub_hits.sort(
                    key=lambda c: (
                        bool(c.get("hidden")),
                        "clinic" in c["name"].lower() or "wreck" in c["name"].lower(),
                        c.get("type") not in MAJOR_TYPES,
                        abs(len(_norm(c["name"])) - len(key)),
                    )
                )
                return sub_hits[0]
            return None
        if system_hint:
            sh = system_hint.lower()
            for c in candidates:
                if c.get("system") == sh and not c.get("hidden"):
                    return c
            for c in candidates:
                if c.get("system") == sh:
                    return c
        candidates_sorted = sorted(
            candidates,
            key=lambda c: (bool(c.get("hidden")), c.get("type") not in MAJOR_TYPES),
        )
        return candidates_sorted[0]

    def match_hierarchy(
        self, hierarchy: list[dict[str, str]]
    ) -> dict[str, Any] | None:
        if not hierarchy:
            return None
        system_hint: str | None = None
        first_name = (hierarchy[0].get("display_name") or hierarchy[0].get("id") or "").lower()
        for s in self.systems:
            if s in first_name:
                system_hint = s
                break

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
        return math.sqrt(
            (a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2 + (a["z"] - b["z"]) ** 2
        )

    def get_system_locations(self, system: str) -> list[dict[str, Any]]:
        s = system.lower()
        return [loc for loc in self.locations if loc.get("system") == s]

    def get_passport_targets(self) -> dict[str, list[dict[str, Any]]]:
        result: dict[str, list[dict[str, Any]]] = {}
        for s in self.systems:
            items = []
            for loc in self.locations:
                if loc.get("system") != s:
                    continue
                t = loc.get("type")
                if loc.get("hidden") and t != "Anomaly":
                    continue
                if t in (
                    "Planet",
                    "Moon",
                    "LandingZone",
                    "Manmade",
                    "Manmade_VisibleOnInteraction",
                    "Anomaly",
                ):
                    if loc["name"].startswith("Comm Array "):
                        continue
                    items.append(loc)
                elif (loc.get("data_source") or "").startswith("uex"):
                    items.append(loc)
            items.sort(
                key=lambda x: (
                    {
                        "Planet": 0,
                        "Moon": 1,
                        "LandingZone": 2,
                        "Manmade": 3,
                        "Manmade_VisibleOnInteraction": 4,
                        "Outpost": 5,
                        "Anomaly": 6,
                    }.get(x["type"], 9),
                    x["name"],
                )
            )
            result[s] = items
        return result

    async def check_upstream_versions(self) -> dict[str, Any]:
        """Query UEX Corp & Star Citizen Wiki APIs to confirm current LIVE and PTU versions."""
        uex_live = ""
        uex_ptu = ""
        wiki_live_code = ""
        wiki_ptu_code = ""
        wiki_versions: list[dict[str, Any]] = []

        async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": "StarTrail/0.1"}) as client:
            try:
                r_uex = await client.get(UEX_VERSIONS_URL)
                if r_uex.status_code == 200:
                    d = r_uex.json().get("data", {})
                    uex_live = str(d.get("live") or "")
                    uex_ptu = str(d.get("ptu") or "")
            except Exception:
                pass

            try:
                r_wiki = await client.get(WIKI_VERSIONS_URL)
                if r_wiki.status_code == 200:
                    wiki_versions = r_wiki.json().get("data", [])
                    for v in wiki_versions:
                        ch = (v.get("channel") or "").lower()
                        if ch == "live" and not wiki_live_code:
                            wiki_live_code = v.get("code", "")
                        elif ch in ("ptu", "eptu", "tech-preview") and not wiki_ptu_code:
                            wiki_ptu_code = v.get("code", "")
            except Exception:
                pass

        live_summary = self.get_channel_summary("live")
        ptu_summary = self.get_channel_summary("ptu")

        uex_live_major = extract_major_version(uex_live)
        wiki_live_major = extract_major_version(wiki_live_code)
        wiki_live_behind = bool(
            uex_live_major and _version_tuple(uex_live_major) > _version_tuple(wiki_live_major)
        )
        target_live_major = (
            uex_live_major if wiki_live_behind else (wiki_live_major or uex_live_major)
        )

        ptu_active = bool(uex_ptu or wiki_ptu_code)
        target_ptu_major = extract_major_version(uex_ptu or wiki_ptu_code) if ptu_active else ""

        local_live_major = extract_major_version(live_summary.get("game_version"))
        local_ptu_major = extract_major_version(ptu_summary.get("game_version"))

        # LIVE is aligned ONLY when local major version matches the newest upstream LIVE version
        # (and if Wiki already published that major build, also matches the latest Wiki DataForge build)
        live_aligned = bool(
            live_summary["available"]
            and target_live_major
            and local_live_major == target_live_major
            and (wiki_live_behind or not wiki_live_code or live_summary.get("wiki_build") == wiki_live_code)
        )

        if not ptu_active:
            ptu_aligned = True
        else:
            ptu_aligned = bool(
                ptu_summary["available"]
                and local_ptu_major == target_ptu_major
                and (not wiki_ptu_code or ptu_summary.get("wiki_build") == wiki_ptu_code)
            )

        self.upstream_versions = {
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "upstream": {
                "live_version": target_live_major or uex_live or wiki_live_code,
                "uex_live_version": uex_live or None,
                "ptu_version": target_ptu_major or None,
                "ptu_active": ptu_active,
                "wiki_live_build": wiki_live_code,
                "wiki_live_behind": wiki_live_behind,
                "wiki_ptu_build": wiki_ptu_code or None,
                "wiki_has_ptu_positions": bool(wiki_ptu_code),
            },
            "local": {
                "active_channel": self.channel,
                "live": {**live_summary, "aligned": live_aligned},
                "ptu": {**ptu_summary, "aligned": ptu_aligned, "ptu_active": ptu_active},
            },
        }
        return self.upstream_versions

    async def refresh_channel(self, channel: str = "live") -> dict[str, Any]:
        """Refresh either the LIVE or PTU starmap catalog from verified community APIs."""
        ch = "ptu" if channel == "ptu" else "live"
        ver_info = await self.check_upstream_versions()
        up = ver_info["upstream"]

        wiki_build = up["wiki_ptu_build"] if (ch == "ptu" and up["wiki_ptu_build"]) else up["wiki_live_build"]
        params = {"version": wiki_build} if wiki_build else {}

        async with httpx.AsyncClient(timeout=25.0, headers={"User-Agent": "StarTrail/0.1"}) as client:
            resp = await client.get(WIKI_POSITIONS_URL, params=params)
            resp.raise_for_status()
            cleaned = _normalize_wiki_locations(resp.json().get("data", []))

            uex_additions = 0
            source_desc = f"{WIKI_POSITIONS_URL} ({wiki_build or 'default'})"

            # Enrich from UEX Corp whenever Wiki DataForge hasn't published the latest LIVE/PTU build yet
            needs_uex_enrichment = (
                (ch == "live" and up.get("wiki_live_behind"))
                or (ch == "ptu" and not up.get("wiki_ptu_build"))
            )
            if needs_uex_enrichment:
                by_norm: dict[tuple[str, str], dict[str, Any]] = {
                    (l["system"], _norm(l["name"])): l for l in cleaned
                }
                planets_by_sys: dict[tuple[str, str], dict[str, Any]] = {
                    (l["system"], _norm(l["name"])): l
                    for l in cleaned
                    if l["type"] in ("Planet", "Moon", "Star")
                }
                for sys_id, sys_name in UEX_SYSTEM_IDS.items():
                    star_node = planets_by_sys.get((sys_name, sys_name))
                    for ep, kind in (("outposts", "Outpost"), ("space_stations", "Manmade"), ("cities", "LandingZone")):
                        try:
                            r = await client.get(f"{UEX_BASE_URL}/{ep}", params={"id_star_system": sys_id})
                            if r.status_code != 200:
                                continue
                            rows = r.json().get("data", [])
                        except Exception:
                            continue
                        for row in rows:
                            if not row.get("is_available"):
                                continue
                            rname = (row.get("name") or "").strip()
                            nk = UEX_ALIASES.get(_norm(rname), _norm(rname))
                            if not nk or (sys_name, nk) in by_norm:
                                continue
                            # Resolve parent moon -> planet -> star
                            parent = None
                            for pfield in ("moon_name", "planet_name"):
                                pn = row.get(pfield)
                                if pn:
                                    parent = planets_by_sys.get((sys_name, _norm(pn)))
                                    if parent:
                                        break
                            if not parent:
                                parent = star_node
                            if not parent:
                                continue
                            radius_m = 420_000.0 if parent["type"] == "Moon" else 950_000.0 if parent["type"] == "Planet" else 18_000_000_000.0
                            if kind == "Manmade" and parent["type"] in ("Planet", "Moon"):
                                radius_m *= 1.85
                            dx, dy, dz = _deterministic_surface_offset(f"{sys_name}:{rname}", radius_m)
                            uid = f"uex-{sys_name}-{nk}"
                            entry = {
                                "uuid": uid,
                                "name": rname,
                                "type": kind,
                                "system": sys_name,
                                "parent_uuid": parent["uuid"],
                                "hidden": False,
                                "qt_valid": True,
                                "x": parent["x"] + dx,
                                "y": parent["y"] + dy,
                                "z": parent["z"] + dz,
                                "approximate": True,
                                "data_source": f"uex-{ch}",
                            }
                            cleaned.append(entry)
                            by_norm[(sys_name, nk)] = entry
                            uex_additions += 1
                ver_tag = up["ptu_version"] if (ch == "ptu" and up.get("ptu_active")) else up["live_version"]
                source_desc = f"{WIKI_POSITIONS_URL} ({wiki_build}) + UEX Corp {ver_tag}-{ch.upper()}"

        if ch == "ptu":
            if up.get("ptu_active") and up.get("ptu_version"):
                game_version = up["wiki_ptu_build"] or f"{up['ptu_version']}-PTU"
            else:
                game_version = f"{up['live_version']}-LIVE (No PTU active)"
        else:
            # LIVE: prefer authoritative UEX major version if Wiki DataForge dump is still behind!
            if up.get("wiki_live_behind") and up.get("live_version"):
                game_version = f"{up['live_version']}-LIVE"
            else:
                game_version = wiki_build or f"{up['live_version']}-LIVE"

        out_path = self._path_for(ch)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "channel": ch,
            "game_version": game_version,
            "wiki_build": wiki_build,
            "source": source_desc,
            "synced_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ptu_additions": uex_additions,
            "is_custom_import": False,
            "count": len(cleaned),
            "locations": cleaned,
        }
        out_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

        if self.channel == ch:
            self.load(ch)
        return await self.check_upstream_versions()

    def import_custom_positions(
        self, channel: str, raw_payload: Any, version_label: str = ""
    ) -> dict[str, Any]:
        """Import a user-supplied starmap_positions.json (e.g. extracted from local PTU Data.p4k)."""
        ch = "ptu" if channel == "ptu" else "live"
        rows = raw_payload.get("data") if isinstance(raw_payload, dict) else raw_payload
        if isinstance(raw_payload, dict) and rows is None:
            rows = raw_payload.get("locations")
        if not isinstance(rows, list) or not rows:
            raise ValueError("JSON must be a list of locations or an object with 'data' / 'locations'.")
        cleaned = _normalize_wiki_locations(rows)
        for loc in cleaned:
            loc["data_source"] = f"custom-{ch}"
            loc["approximate"] = False

        out_path = self._path_for(ch)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "channel": ch,
            "game_version": version_label.strip() or f"Custom {ch.upper()} Import",
            "wiki_build": version_label.strip(),
            "source": f"Local Data.p4k / JSON import ({ch.upper()})",
            "synced_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ptu_additions": 0,
            "is_custom_import": True,
            "count": len(cleaned),
            "locations": cleaned,
        }
        out_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        if self.channel == ch:
            self.load(ch)
        return self.get_channel_summary(ch)
