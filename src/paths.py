"""Portable runtime paths for the public sample release."""

from __future__ import annotations

import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
_LOCAL_APP_DATA = Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
_RUNTIME_BASE = _LOCAL_APP_DATA / "walking-guide-public"


def _configured_path(name: str, fallback: Path) -> Path:
    value = os.getenv(name, "").strip()
    return Path(value).expanduser() if value else fallback


DATA_DIR = _configured_path("WALKING_GUIDE_DATA", BASE_DIR / "sample-data")
CACHE_DIR = _configured_path("WALKING_GUIDE_CACHE", _RUNTIME_BASE / "cache")
OUTPUT_DIR = _configured_path("WALKING_GUIDE_OUTPUT", _RUNTIME_BASE / "output")
LOG_DIR = _configured_path("WALKING_GUIDE_LOGS", _RUNTIME_BASE / "logs")
ENV_PATH = _configured_path("WALKING_GUIDE_ENV", _RUNTIME_BASE / "config.local.env")

FEEDBACK_DB = DATA_DIR / "feedback.sqlite3"
LOCAL_PLACES_DB = DATA_DIR / "local_places.sqlite3"
EXTERNAL_LOCAL_SOURCE_DIR = DATA_DIR / "local_sources"
LOCAL_SOURCE_DIR = (
    EXTERNAL_LOCAL_SOURCE_DIR
    if EXTERNAL_LOCAL_SOURCE_DIR.exists()
    else BASE_DIR / "sample-data"
)
THEME_FILE = BASE_DIR / "data" / "themes.json"
