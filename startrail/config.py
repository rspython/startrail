"""Local configuration management for StarTrail.

All secrets (such as the Star Citizen Comms telemetry passphrase) are stored strictly
on the local machine inside user_data/config.json, which is gitignored.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent
USER_DATA_DIR = PROJECT_ROOT / "user_data"
CONFIG_PATH = USER_DATA_DIR / "config.json"
DB_PATH = USER_DATA_DIR / "startrail.db"
DATA_DIR = PROJECT_ROOT / "data"
CATALOG_PATH = DATA_DIR / "starmap_live.json"
CATALOG_LIVE_PATH = DATA_DIR / "starmap_live.json"
CATALOG_PTU_PATH = DATA_DIR / "starmap_ptu.json"
LEGACY_CATALOG_PATH = DATA_DIR / "starmap_catalog.json"

# Granular catalog of every individual voice callout so users can toggle each message.
MESSAGE_CATALOG: list[dict[str, Any]] = [
    # GPWS Radar Altimeter
    {"key": "alt_1000", "group": "gpws_alt", "label": "1000m AGL", "sample": "One thousand.", "tone": "gpws_tick", "severity": "info", "default": True},
    {"key": "alt_500", "group": "gpws_alt", "label": "500m AGL", "sample": "Five hundred.", "tone": "gpws_tick", "severity": "info", "default": True},
    {"key": "alt_200", "group": "gpws_alt", "label": "200m AGL", "sample": "Two hundred.", "tone": "gpws_tick", "severity": "info", "default": True},
    {"key": "alt_100", "group": "gpws_alt", "label": "100m AGL", "sample": "One hundred.", "tone": "gpws_tick", "severity": "info", "default": True},
    {"key": "alt_50", "group": "gpws_alt", "label": "50m AGL", "sample": "Fifty.", "tone": "gpws_tick", "severity": "info", "default": True},
    {"key": "alt_30", "group": "gpws_alt", "label": "30m AGL", "sample": "Thirty.", "tone": "gpws_tick", "severity": "info", "default": True},
    {"key": "alt_20", "group": "gpws_alt", "label": "20m AGL", "sample": "Twenty.", "tone": "gpws_tick", "severity": "info", "default": True},
    {"key": "alt_10", "group": "gpws_alt", "label": "10m AGL", "sample": "Ten.", "tone": "gpws_tick", "severity": "info", "default": True},
    {"key": "touchdown", "group": "gpws_alt", "label": "Touchdown", "sample": "Touchdown.", "tone": "info_pip", "severity": "info", "default": True},
    # Terrain & Approach
    {"key": "pull_up", "group": "terrain", "label": "Pull Up (Terrain)", "sample": "Pull up! Pull up!", "tone": "whoop_pullup", "severity": "critical", "default": True},
    {"key": "sink_rate", "group": "terrain", "label": "Sink Rate", "sample": "Sink rate.", "tone": "sink_rate", "severity": "warning", "default": True},
    {"key": "too_low_gear", "group": "terrain", "label": "Too Low, Gear", "sample": "Too low, gear.", "tone": "master_warning", "severity": "warning", "default": True},
    # Combat & Ship Systems
    {"key": "missile", "group": "combat", "label": "Missile Lock", "sample": "Missile! Missile!", "tone": "missile", "severity": "critical", "default": True},
    {"key": "hull_hit", "group": "combat", "label": "Hull Impact", "sample": "Hull impact.", "tone": "master_caution", "severity": "warning", "default": True},
    {"key": "shield_quadrant", "group": "combat", "label": "Quadrant Shield Critical", "sample": "Front shield critical.", "tone": "master_caution", "severity": "warning", "default": True},
    {"key": "countermeasures", "group": "combat", "label": "Countermeasures Low", "sample": "Countermeasures low.", "tone": "master_caution", "severity": "caution", "default": True},
    {"key": "over_g", "group": "combat", "label": "Over-G Load", "sample": "Over G.", "tone": "master_caution", "severity": "warning", "default": True},
    {"key": "thermal", "group": "combat", "label": "Thermal / Cooler", "sample": "Thermal warning.", "tone": "master_caution", "severity": "caution", "default": True},
    {"key": "powerplant", "group": "combat", "label": "Powerplant Fault", "sample": "Powerplant warning.", "tone": "master_warning", "severity": "warning", "default": True},
    # Atmosphere & Suit
    {"key": "atmo_breathable", "group": "atmosphere", "label": "Non-Breathable Atmo", "sample": "Warning. Non-breathable atmosphere.", "tone": "master_caution", "severity": "warning", "default": True},
    {"key": "atmo_temp", "group": "atmosphere", "label": "Extreme Cold / Heat", "sample": "Caution. Extreme cold, minus 84 degrees.", "tone": "master_caution", "severity": "warning", "default": True},
    {"key": "atmo_radiation", "group": "atmosphere", "label": "Ambient Radiation", "sample": "Caution. Elevated ambient radiation detected.", "tone": "master_caution", "severity": "warning", "default": True},
    {"key": "vitals_o2", "group": "atmosphere", "label": "Oxygen Low", "sample": "Oxygen low, 30 percent.", "tone": "master_warning", "severity": "warning", "default": True},
    {"key": "vitals_thirst", "group": "atmosphere", "label": "Hydration Low", "sample": "Hydration low.", "tone": "info_pip", "severity": "caution", "default": True},
    {"key": "vitals_intox", "group": "atmosphere", "label": "Blood Toxicity", "sample": "Blood toxicity elevated.", "tone": "master_caution", "severity": "caution", "default": True},
    # Quantum & Navigation
    {"key": "qt_aligned", "group": "navigation", "label": "Quantum Aligned", "sample": "Quantum drive aligned.", "tone": "info_pip", "severity": "info", "default": True},
    {"key": "qt_eta", "group": "navigation", "label": "Quantum Pre-Exit ETA", "sample": "Exiting Quantum in ten seconds.", "tone": "qt_chime", "severity": "info", "default": True},
    {"key": "armistice", "group": "navigation", "label": "Armistice Zone", "sample": "Leaving armistice zone.", "tone": "info_pip", "severity": "info", "default": True},
    {"key": "jurisdiction", "group": "navigation", "label": "Jurisdiction Entry", "sample": "Entering Hurston Dynamics jurisdiction.", "tone": "info_pip", "severity": "info", "default": True},
    {"key": "crime_stat", "group": "navigation", "label": "CrimeStat Alert", "sample": "CrimeStat level 1.", "tone": "master_caution", "severity": "warning", "default": True},
]

DEFAULT_MESSAGES: dict[str, bool] = {m["key"]: bool(m["default"]) for m in MESSAGE_CATALOG}


def _messages_for_groups(enabled_groups: set[str], extra_off: set[str] | None = None) -> dict[str, bool]:
    off = extra_off or set()
    return {
        m["key"]: (m["group"] in enabled_groups and m["key"] not in off)
        for m in MESSAGE_CATALOG
    }


PROFILE_PRESETS: dict[str, dict[str, Any]] = {
    "standard": {
        "messages": _messages_for_groups({"gpws_alt", "terrain", "combat", "atmosphere", "navigation"}),
    },
    "combat": {
        "messages": _messages_for_groups({"terrain", "combat", "atmosphere"}, extra_off={"too_low_gear", "vitals_thirst"}),
    },
    "hauling": {
        "messages": _messages_for_groups({"gpws_alt", "terrain", "combat", "atmosphere", "navigation"}, extra_off={"vitals_thirst", "vitals_intox"}),
    },
    "low_fly": {
        "messages": _messages_for_groups({"gpws_alt", "combat"}, extra_off={"alt_1000", "alt_500", "countermeasures", "thermal"}),
    },
    "quiet": {
        "messages": {
            m["key"]: m["key"] in {"pull_up", "too_low_gear", "missile", "atmo_breathable", "atmo_radiation", "qt_eta"}
            for m in MESSAGE_CATALOG
        },
    },
}


class CoPilotConfig(BaseModel):
    enabled: bool = True
    profile: str = "standard"  # standard | combat | hauling | low_fly | quiet | custom
    voice_persona: str = "betty"  # betty | ship_ai | aviator | tones_only
    volume: float = Field(default=0.85, ge=0.0, le=1.0)
    voice_rate: float = Field(default=1.08, ge=0.7, le=1.5)
    voice_pitch: float = Field(default=0.96, ge=0.6, le=1.4)
    voice_name: str = ""
    use_tones: bool = True
    use_speech: bool = True
    messages: dict[str, bool] = Field(default_factory=lambda: dict(DEFAULT_MESSAGES))
    over_g_threshold: float = Field(default=6.0, ge=3.0, le=12.0)
    gear_warn_agl_m: float = Field(default=150.0, ge=30.0, le=500.0)
    qt_eta_warn_s: float = Field(default=10.0, ge=3.0, le=60.0)

    def msg_enabled(self, key: str) -> bool:
        return bool(self.messages.get(key, DEFAULT_MESSAGES.get(key, True)))


class AppConfig(BaseModel):
    mode: str = "simulator"  # simulator | live
    starmap_channel: str = "live"  # live | ptu
    grpc_host: str = "127.0.0.1"
    grpc_port: int = 2942
    passphrase: str = ""
    simulator_scenario: str = "stanton_cargo"
    copilot: CoPilotConfig = Field(default_factory=CoPilotConfig)


def load_config() -> AppConfig:
    USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_PATH.exists():
        cfg = AppConfig()
        save_config(cfg)
        return cfg
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        cfg = AppConfig.model_validate(raw)
        # Ensure any newly added message keys exist
        merged = dict(DEFAULT_MESSAGES)
        merged.update(cfg.copilot.messages)
        cfg.copilot.messages = merged
        return cfg
    except Exception:
        return AppConfig()


def save_config(cfg: AppConfig) -> None:
    USER_DATA_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps(cfg.model_dump(), indent=2),
        encoding="utf-8",
    )


def public_config_dict(cfg: AppConfig) -> dict[str, Any]:
    """Return config safe for UI display (passphrase masked, never echoed raw)."""
    data = cfg.model_dump()
    data["has_passphrase"] = bool(cfg.passphrase.strip())
    data["passphrase"] = ""
    return data
