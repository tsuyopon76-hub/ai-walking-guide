"""直線距離ベースの簡易訪問順プランナー。"""

from __future__ import annotations

from .geo import haversine_distance_m
from .models import Candidate, Location


WALKING_SPEED_KMH = 4.0


def build_walk_plan(origin: Location, recommendations: list[Candidate]) -> dict[str, object]:
    """現在地から最近傍法で訪問順を作り、距離と徒歩時間を返す。"""

    remaining = list(recommendations)
    current_latitude = origin.latitude
    current_longitude = origin.longitude
    current_name = origin.display_name
    stops: list[dict[str, object]] = []
    legs: list[dict[str, object]] = []
    total_distance_m = 0.0

    while remaining:
        next_candidate = min(
            remaining,
            key=lambda item: haversine_distance_m(
                current_latitude,
                current_longitude,
                item.latitude,
                item.longitude,
            ),
        )
        distance_m = haversine_distance_m(
            current_latitude,
            current_longitude,
            next_candidate.latitude,
            next_candidate.longitude,
        )
        total_distance_m += distance_m
        order = len(stops) + 1
        stops.append(
            {
                "order": order,
                "candidate_id": next_candidate.candidate_id,
                "name": next_candidate.name,
                "category": next_candidate.category,
            }
        )
        legs.append(
            {
                "order": order,
                "from": current_name,
                "to": next_candidate.name,
                "distance_m": round(distance_m, 1),
            }
        )
        current_latitude = next_candidate.latitude
        current_longitude = next_candidate.longitude
        current_name = next_candidate.name
        remaining.remove(next_candidate)

    walking_minutes = total_distance_m / 1000 / WALKING_SPEED_KMH * 60
    return {
        "method": "直線距離による最近傍法",
        "walking_speed_kmh": WALKING_SPEED_KMH,
        "is_actual_road_route": False,
        "stops": stops,
        "legs": legs,
        "total_distance_m": round(total_distance_m, 1),
        "estimated_walking_minutes": round(walking_minutes, 1),
        "note": "道路経路ではなく、地点間の直線距離による概算です。",
    }

