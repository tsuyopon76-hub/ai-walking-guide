"""国土地理院の標高APIを使った、軽量な地形プロファイル。"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path
from typing import Any

import requests

from .cache import JsonCache
from .geo import haversine_distance_m
from .models import Candidate, Location


logger = logging.getLogger(__name__)

DEFAULT_ELEVATION_ENDPOINT = "https://cyberjapandata2.gsi.go.jp/general/dem/scripts/getelevation.php"
GSI_ELEVATION_URL = "https://maps.gsi.go.jp/development/elevation_s.html"
USER_AGENT = "ai-walking-guide-mvp/0.3 (local Windows application)"


def offset_coordinate(latitude: float, longitude: float, north_m: float, east_m: float) -> tuple[float, float]:
    """基準点から東西南北へ近似移動した座標を返す。"""

    lat_delta = north_m / 111_320.0
    lon_scale = max(0.1, math.cos(math.radians(latitude)))
    lon_delta = east_m / (111_320.0 * lon_scale)
    return latitude + lat_delta, longitude + lon_delta


class ElevationError(RuntimeError):
    """標高APIの通信または応答検証エラー。"""


class ElevationClient:
    """標高APIをキャッシュ付きで呼び出す。"""

    def __init__(
        self,
        cache_dir: str | os.PathLike[str],
        endpoint: str | None = None,
        timeout_seconds: float = 8.0,
        session: requests.Session | None = None,
        max_candidates: int = 5,
    ) -> None:
        self.cache = JsonCache(Path(cache_dir), ttl_seconds=30 * 24 * 60 * 60)
        self.endpoint = endpoint or os.getenv("GSI_ELEVATION_ENDPOINT", DEFAULT_ELEVATION_ENDPOINT)
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()
        try:
            configured_max = int(os.getenv("GSI_MAX_CANDIDATES", str(max_candidates)))
        except ValueError:
            configured_max = max_candidates
        self.max_candidates = max(1, min(20, configured_max))
        self.last_warnings: list[str] = []
        self.request_count = 0
        self.cache_hits = 0

    def fetch_point(self, latitude: float, longitude: float) -> dict[str, Any]:
        key = {"endpoint": self.endpoint, "lat": round(latitude, 6), "lon": round(longitude, 6)}

        def fetch() -> dict[str, Any]:
            self.request_count += 1
            response = self.session.get(
                self.endpoint,
                params={"lon": f"{longitude:.6f}", "lat": f"{latitude:.6f}", "outtype": "JSON"},
                headers={"User-Agent": USER_AGENT},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ElevationError("標高APIの応答がJSONオブジェクトではありません。")
            raw_elevation = payload.get("elevation")
            try:
                elevation = float(raw_elevation)
            except (TypeError, ValueError) as exc:
                raise ElevationError("標高APIに有効な標高値がありません。") from exc
            if not math.isfinite(elevation):
                raise ElevationError("標高APIの標高値が有限ではありません。")
            return {"elevation_m": elevation, "hsrc": str(payload.get("hsrc") or "")}

        try:
            payload, from_cache = self.cache.get_or_fetch("elevation", key, fetch)
        except (requests.RequestException, OSError, ValueError, ElevationError) as exc:
            raise ElevationError(f"標高データを取得できませんでした: {exc}") from exc
        if from_cache:
            self.cache_hits += 1
        if not isinstance(payload, dict) or not isinstance(payload.get("elevation_m"), (int, float)):
            raise ElevationError("標高キャッシュの形式が不正です。")
        return payload

    def _sample_points(self, latitude: float, longitude: float) -> dict[str, tuple[float, float]]:
        points: dict[str, tuple[float, float]] = {"center": (latitude, longitude)}
        for radius in (100.0, 300.0):
            for direction, north, east in (
                ("north", 1.0, 0.0),
                ("east", 0.0, 1.0),
                ("south", -1.0, 0.0),
                ("west", 0.0, -1.0),
            ):
                points[f"{direction}_{int(radius)}m"] = offset_coordinate(latitude, longitude, north * radius, east * radius)
        return points

    def profile_at(self, latitude: float, longitude: float) -> dict[str, Any]:
        points = self._sample_points(latitude, longitude)
        values: dict[str, float] = {}
        hsrc: dict[str, str] = {}
        errors: list[str] = []
        # 中心点が取れない場合は周辺8点を呼ばず、外部障害時の待ち時間と負荷を抑える。
        center_latitude, center_longitude = points["center"]
        try:
            center_value = self.fetch_point(center_latitude, center_longitude)
            values["center"] = float(center_value["elevation_m"])
            hsrc["center"] = str(center_value.get("hsrc") or "")
        except ElevationError:
            raise
        for name, (point_lat, point_lon) in points.items():
            if name == "center":
                continue
            try:
                value = self.fetch_point(point_lat, point_lon)
                values[name] = float(value["elevation_m"])
                hsrc[name] = str(value.get("hsrc") or "")
            except ElevationError as exc:
                errors.append(f"{name}: {exc}")
        center = values.get("center")
        result: dict[str, Any] = {
            "elevation_m": center,
            "hsrc": hsrc.get("center", ""),
            "samples_count": len(values),
            "sample_errors": errors,
            "elevation_source_url": GSI_ELEVATION_URL,
        }
        if center is None:
            result["profile"] = "標高データ未取得"
            return result
        near = [values[name] for name in values if name.endswith("_100m")]
        far = [values[name] for name in values if name.endswith("_300m")]
        result["max_delta_100m"] = round(max((abs(value - center) for value in near), default=0.0), 1)
        result["max_delta_300m"] = round(max((abs(value - center) for value in far), default=0.0), 1)
        result["approximate_uphill_m"] = round(max(0.0, max(near + far, default=center) - center), 1)
        result["approximate_downhill_m"] = round(max(0.0, center - min(near + far, default=center)), 1)
        near_average = sum(near) / len(near) if near else center
        if near and center < near_average - 3.0 and center < max(near) - 3.0:
            profile = "谷底・谷戸候補"
        elif near and center > near_average + 3.0 and center > min(near) + 3.0:
            profile = "尾根・台地候補"
        elif result["max_delta_300m"] >= 8.0:
            profile = "斜面・崖線候補"
        else:
            profile = "緩やかな起伏"
        result["profile"] = profile
        return result

    def enrich_candidates(self, origin: Location, candidates: list[Candidate]) -> tuple[dict[str, Any], list[str]]:
        """原点と上位候補の標高を取得し、候補へ地形指標を付ける。"""

        self.last_warnings = []
        try:
            origin_profile = self.profile_at(origin.latitude, origin.longitude)
        except ElevationError as exc:
            origin_profile = {"profile": "標高データ未取得", "elevation_source_url": GSI_ELEVATION_URL}
            self.last_warnings.append(f"国土地理院の標高データを取得できませんでした。地形評価を一部省略します。{exc}")
        origin_elevation = origin_profile.get("elevation_m")
        ranked = sorted(
            candidates,
            key=lambda item: (not item.local_interest, item.topic_priority != "high", item.distance_m),
        )
        for candidate in ranked[: self.max_candidates]:
            try:
                profile = self.profile_at(candidate.latitude, candidate.longitude)
            except ElevationError as exc:
                self.last_warnings.append(f"{candidate.name}: 標高データを取得できないため地形指標を省略しました。")
                logger.info("候補の標高取得をスキップしました: %s (%s)", candidate.name, exc)
                continue
            candidate.terrain_metrics = profile
            candidate.terrain_profile = str(profile.get("profile") or "")
            candidate.tags["terrain_profile"] = candidate.terrain_profile
            if profile.get("elevation_m") is not None and origin_elevation is not None:
                delta = round(float(profile["elevation_m"]) - float(origin_elevation), 1)
                candidate.terrain_metrics["origin_elevation_m"] = origin_elevation
                candidate.terrain_metrics["elevation_delta_m"] = delta
                candidate.terrain_facts.append(
                    f"地形データ上では、標高は約{float(profile['elevation_m']):.1f}mで、基準地点との差は約{delta:+.1f}m。"
                )
                metric_fact = (
                    f"地形データ上では、100m以内の最大標高差は約{profile.get('max_delta_100m', 0):.1f}m、"
                    f"300m以内は約{profile.get('max_delta_300m', 0):.1f}mで、{candidate.terrain_profile}と判定した。"
                )
                candidate.terrain_facts.append(metric_fact)
                candidate.factual_claims.extend(item for item in candidate.terrain_facts[-2:] if item not in candidate.factual_claims)
            if not any(record.get("source_url") == GSI_ELEVATION_URL for record in candidate.source_records):
                candidate.source_records.append(
                    {
                        "source_type": "government_api",
                        "source_title": "国土地理院 標高API",
                        "source_url": GSI_ELEVATION_URL,
                        "source_snippet": "地点標高と周辺サンプルから地形指標を計算",
                        "verified": True,
                    }
                )
            if GSI_ELEVATION_URL not in candidate.source_urls:
                candidate.source_urls.append(GSI_ELEVATION_URL)
            if candidate.verification_status == "unverified":
                candidate.verification_status = "partially_verified"
        if len(ranked) > self.max_candidates:
            self.last_warnings.append(
                f"標高APIの呼び出しを抑えるため、候補{len(ranked)}件中上位{self.max_candidates}件だけ地形サンプルを取得しました。"
            )
        return origin_profile, list(dict.fromkeys(self.last_warnings))
