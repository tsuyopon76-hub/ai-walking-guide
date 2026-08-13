"""Nominatimを使った住所・地名の緯度経度変換。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
from typing import Any

import requests

from .cache import JsonCache
from .geo import validate_coordinates
from .models import Location


logger = logging.getLogger(__name__)

DEFAULT_NOMINATIM_ENDPOINT = "https://nominatim.openstreetmap.org/search"
DEFAULT_NOMINATIM_REVERSE_ENDPOINT = "https://nominatim.openstreetmap.org/reverse"
DEFAULT_USER_AGENT = "ai-walking-guide-mvp/0.1 (local Windows application)"


class GeocodingError(RuntimeError):
    """地名変換に失敗した場合のエラー。"""


def _estimate_accuracy_m(item: dict[str, Any]) -> float | None:
    boundingbox = item.get("boundingbox")
    try:
        south, north, west, east = [float(value) for value in boundingbox]
        latitude_span_m = abs(north - south) * 111_000
        longitude_span_m = abs(east - west) * 111_000
        return round(max(latitude_span_m, longitude_span_m) / 2, 1)
    except (TypeError, ValueError):
        return None


def _is_broad_result(query: str, item: dict[str, Any]) -> bool:
    addresstype = str(item.get("addresstype") or item.get("type") or "").lower()
    broad_types = {"administrative", "city", "town", "municipality", "county", "state", "suburb", "district", "village"}
    if addresstype in broad_types:
        return True
    return bool(re.search(r"(?:都|道|府|県|市|区|郡|町|村)$", query.strip()))


def _location_from_item(
    item: dict[str, Any],
    query: str,
    source: str,
    acquisition_method: str,
) -> Location | None:
    try:
        latitude = float(item["lat"])
        longitude = float(item["lon"])
        validate_coordinates(latitude, longitude)
    except (KeyError, TypeError, ValueError):
        return None
    broad = _is_broad_result(query, item)
    accuracy_m = _estimate_accuracy_m(item)
    if accuracy_m is None and broad:
        accuracy_m = 5_000.0
    return Location(
        latitude=latitude,
        longitude=longitude,
        display_name=str(item.get("display_name") or query),
        query=query,
        source=source,
        accuracy_m=accuracy_m,
        acquisition_method=acquisition_method,
        precision="広域（代表点）" if broad else "地点・住所レベル",
        is_broad=broad,
        geocoding_type=str(item.get("addresstype") or item.get("type") or ""),
    )


def geocode_place(
    query: str,
    cache_dir: str | os.PathLike[str],
    endpoint: str | None = None,
    timeout_seconds: float = 15.0,
    session: requests.Session | None = None,
) -> Location:
    """地名や住所をNominatimで検索し、最初の妥当な結果を返す。"""

    cleaned_query = query.strip()
    if not cleaned_query:
        raise GeocodingError("地名または住所を入力してください。")

    endpoint = endpoint or os.getenv("NOMINATIM_ENDPOINT", DEFAULT_NOMINATIM_ENDPOINT)
    cache = JsonCache(Path(cache_dir))
    key = {"endpoint": endpoint, "query": cleaned_query, "format": "jsonv2"}

    def fetch() -> Any:
        client = session or requests.Session()
        try:
            response = client.get(
                endpoint,
                params={"q": cleaned_query, "format": "jsonv2", "limit": 5, "accept-language": "ja"},
                headers={"User-Agent": DEFAULT_USER_AGENT},
                timeout=timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise GeocodingError(
                "住所変換サービスに接続できませんでした。ネット接続を確認するか、緯度・経度を直接入力してください。"
            ) from exc
        except ValueError as exc:
            raise GeocodingError("住所変換サービスからJSONではない応答が返りました。しばらくして再試行してください。") from exc

        if not isinstance(payload, list):
            raise GeocodingError("住所変換サービスの応答形式が不正でした。")
        return payload

    try:
        payload, from_cache = cache.get_or_fetch("geocoding", key, fetch)
    except GeocodingError:
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise GeocodingError("住所変換結果のキャッシュ処理に失敗しました。cacheフォルダーの権限を確認してください。") from exc

    for item in payload:
        if not isinstance(item, dict):
            continue
        location = _location_from_item(item, cleaned_query, "Nominatim（OpenStreetMap）", "住所・地名の変換")
        if location is not None:
            logger.info("地名を変換しました: query=%s display_name=%s cache=%s broad=%s", cleaned_query, location.display_name, from_cache, location.is_broad)
            return location

    raise GeocodingError(
        f"「{cleaned_query}」に一致する地点が見つかりませんでした。市区町村名を含めるか、緯度・経度を直接入力してください。"
    )


def reverse_geocode(
    latitude: float,
    longitude: float,
    cache_dir: str | os.PathLike[str],
    endpoint: str | None = None,
    timeout_seconds: float = 15.0,
    session: requests.Session | None = None,
) -> Location:
    """ブラウザ現在地をNominatimで地名に変換する。"""

    validate_coordinates(latitude, longitude)
    endpoint = endpoint or os.getenv("NOMINATIM_REVERSE_ENDPOINT", DEFAULT_NOMINATIM_REVERSE_ENDPOINT)
    cache = JsonCache(Path(cache_dir))
    key = {"endpoint": endpoint, "latitude": round(latitude, 6), "longitude": round(longitude, 6), "format": "jsonv2"}

    def fetch() -> Any:
        client = session or requests.Session()
        try:
            response = client.get(
                endpoint,
                params={"lat": latitude, "lon": longitude, "format": "jsonv2", "zoom": 18, "accept-language": "ja"},
                headers={"User-Agent": DEFAULT_USER_AGENT},
                timeout=timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise GeocodingError("現在地の地名変換に失敗しました。座標は取得できているため、そのまま検索できます。") from exc
        except ValueError as exc:
            raise GeocodingError("現在地の地名変換結果がJSONではありませんでした。座標入力で続行できます。") from exc
        if not isinstance(payload, dict):
            raise GeocodingError("現在地の地名変換結果の形式が不正でした。")
        return payload

    try:
        payload, _ = cache.get_or_fetch("reverse_geocoding", key, fetch)
    except GeocodingError:
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise GeocodingError("現在地の地名変換キャッシュを処理できませんでした。") from exc
    location = _location_from_item(payload, f"{latitude:.6f}, {longitude:.6f}", "Nominatim逆ジオコーディング", "ブラウザGeolocation API + 逆ジオコーディング")
    if location is None:
        raise GeocodingError("現在地の地名変換結果に有効な座標がありませんでした。")
    return location


def broad_location_warning(location: Location) -> str | None:
    """代表点検索になり得る地点への注意文。"""

    if not location.is_broad:
        return None
    return (
        f"「{location.query}」のような広い地名では、区・市などの代表点を中心に検索するため、"
        "実際の現在地周辺とは異なる結果になる可能性があります。住所を詳しくするか、"
        "ブラウザ現在地または緯度・経度の直接入力を使ってください。"
    )
