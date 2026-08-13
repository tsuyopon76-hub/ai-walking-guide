"""緯度・経度に関する小さな計算関数。"""

from __future__ import annotations

import math


EARTH_RADIUS_M = 6_371_000.0


def validate_coordinates(latitude: float, longitude: float) -> None:
    """緯度・経度が地球上の値か検証する。"""

    if not (math.isfinite(latitude) and math.isfinite(longitude)):
        raise ValueError("緯度・経度には有限の数値を指定してください。")
    if not -90.0 <= latitude <= 90.0:
        raise ValueError("緯度は -90 から 90 の範囲で指定してください。")
    if not -180.0 <= longitude <= 180.0:
        raise ValueError("経度は -180 から 180 の範囲で指定してください。")


def haversine_distance_m(
    latitude_a: float,
    longitude_a: float,
    latitude_b: float,
    longitude_b: float,
) -> float:
    """2地点間の大円距離をメートルで返す。"""

    validate_coordinates(latitude_a, longitude_a)
    validate_coordinates(latitude_b, longitude_b)

    lat1 = math.radians(latitude_a)
    lat2 = math.radians(latitude_b)
    delta_lat = math.radians(latitude_b - latitude_a)
    delta_lon = math.radians(longitude_b - longitude_a)

    hav = math.sin(delta_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    hav = min(1.0, max(0.0, hav))
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(hav))


def format_distance(distance_m: float) -> str:
    """画面表示用の距離文字列。"""

    if distance_m < 1000:
        return f"約{distance_m:.0f}m"
    return f"約{distance_m / 1000:.1f}km"

