"""ブラウザGeolocation APIを呼ぶStreamlitカスタムコンポーネント。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit.components.v1 as components


COMPONENT_DIR = Path(__file__).resolve().parent / "web_components" / "geolocation"
_browser_geolocation = components.declare_component("browser_geolocation", path=str(COMPONENT_DIR))


def browser_geolocation(key: str = "browser_geolocation") -> dict[str, Any] | None:
    """ブラウザから位置情報を取得するUIを描画する。"""

    value = _browser_geolocation(default=None, key=key)
    return value if isinstance(value, dict) else None

