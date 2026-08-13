"""地域の候補をテーマ別の30/60/90分コースへまとめる。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .geo import haversine_distance_m
from .models import Candidate, Location
from .paths import THEME_FILE


WALKING_SPEED_KMH = 4.0
DEFAULT_THEME_FILE = THEME_FILE


def load_theme_definitions(path: str | Path = DEFAULT_THEME_FILE) -> list[dict[str, Any]]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [item for item in payload if isinstance(item, dict) and item.get("id")]


def _candidate_matches(candidate: Candidate, theme: dict[str, Any]) -> bool:
    theme_id = str(theme.get("id"))
    keywords = {str(value) for value in theme.get("keywords", [])}
    if theme_id in candidate.theme_tags:
        return True
    if keywords.intersection(candidate.theme_tags):
        return True
    if candidate.category in keywords:
        return True
    return False


def _is_shrine(candidate: Candidate) -> bool:
    return candidate.category in {"寺社・史跡", "史跡・記念物"} and any(
        word in candidate.name for word in ("神社", "大神", "寺", "院", "八幡")
    )


def _select_stops(origin: Location, candidates: Iterable[Candidate], theme: dict[str, Any], duration: int) -> list[Candidate]:
    eligible = [candidate for candidate in candidates if candidate.eligible or (candidate.local_interest and candidate.total_score >= 40.0)]
    matching = [candidate for candidate in eligible if _candidate_matches(candidate, theme)]
    if not matching:
        return []
    matching.sort(key=lambda item: (-item.total_score, item.distance_m, item.name))
    # テーマが寺社中心でも、地形・道・石造物を優先して物語が単調にならないようにする。
    if str(theme.get("id")) in {"寺社と旧集落", "地名を歩く"}:
        non_shrine = [item for item in matching if not _is_shrine(item)]
        if non_shrine:
            matching = non_shrine + [item for item in matching if item not in non_shrine]
    max_stops = {30: 3, 60: 5, 90: 7}.get(duration, 5)
    selected: list[Candidate] = []
    families: set[str] = set()
    for candidate in matching:
        family = candidate.category
        if family in families and len(selected) < 2:
            continue
        selected.append(candidate)
        families.add(family)
        if len(selected) >= max_stops:
            break
    if len(selected) < min(2, len(matching)):
        for candidate in matching:
            if candidate not in selected:
                selected.append(candidate)
            if len(selected) >= min(max_stops, len(matching)):
                break
    return selected


def _nearest_order(origin: Location, candidates: list[Candidate]) -> tuple[list[Candidate], list[dict[str, Any]], float]:
    remaining = list(candidates)
    current_latitude = origin.latitude
    current_longitude = origin.longitude
    current_name = origin.display_name
    ordered: list[Candidate] = []
    legs: list[dict[str, Any]] = []
    total = 0.0
    while remaining:
        next_candidate = min(
            remaining,
            key=lambda item: haversine_distance_m(current_latitude, current_longitude, item.latitude, item.longitude),
        )
        distance = haversine_distance_m(current_latitude, current_longitude, next_candidate.latitude, next_candidate.longitude)
        total += distance
        ordered.append(next_candidate)
        legs.append({"order": len(ordered), "from": current_name, "to": next_candidate.name, "distance_m": round(distance, 1)})
        current_latitude, current_longitude, current_name = next_candidate.latitude, next_candidate.longitude, next_candidate.name
        remaining.remove(next_candidate)
    return ordered, legs, total


def _elevation_change(origin: Location, ordered: list[Candidate]) -> tuple[float, float]:
    previous: float | None = None
    gain = 0.0
    loss = 0.0
    for candidate in ordered:
        raw = candidate.terrain_metrics.get("elevation_m")
        if not isinstance(raw, (int, float)):
            continue
        current = float(raw)
        if previous is None:
            origin_elevation = candidate.terrain_metrics.get("origin_elevation_m")
            previous = float(origin_elevation) if isinstance(origin_elevation, (int, float)) else current
        delta = current - previous
        if delta > 0:
            gain += delta
        else:
            loss += abs(delta)
        previous = current
    return round(gain, 1), round(loss, 1)


def build_theme_courses(
    origin: Location,
    candidates: list[Candidate],
    durations: tuple[int, ...] = (30, 60, 90),
    theme_definitions: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    themes = theme_definitions if theme_definitions is not None else load_theme_definitions()
    courses: list[dict[str, Any]] = []
    for theme in themes:
        theme_id = str(theme.get("id"))
        for duration in durations:
            selected = _select_stops(origin, candidates, theme, duration)
            if not selected:
                continue
            ordered, legs, total = _nearest_order(origin, selected)
            gain, loss = _elevation_change(origin, ordered)
            categories = {item.category for item in ordered}
            crossing_warning = bool({"川・水路", "暗渠・用水路"}.intersection(categories) and {"坂・高低差", "谷戸・地形"}.intersection(categories))
            steep = any(
                float(item.terrain_metrics.get("max_delta_100m", 0) or 0) >= 8.0
                for item in ordered
            )
            sources = list(dict.fromkeys(url for item in ordered for url in item.source_urls if url))
            field_checks = list(dict.fromkeys(clue for item in ordered for clue in item.visible_clues[:2]))
            highlights = [item.why_interesting or item.description for item in ordered[:3]]
            courses.append(
                {
                    "course_id": f"{theme_id}:{duration}",
                    "name": f"{duration}分・{theme_id}",
                    "theme": theme_id,
                    "theme_description": theme.get("description", ""),
                    "duration_minutes": duration,
                    "start": {"name": origin.display_name, "latitude": origin.latitude, "longitude": origin.longitude},
                    "stops": [
                        {
                            "order": index,
                            "candidate_id": item.candidate_id,
                            "name": item.name,
                            "category": item.category,
                            "latitude": item.latitude,
                            "longitude": item.longitude,
                            "field_checks": item.visible_clues[:3],
                        }
                        for index, item in enumerate(ordered, start=1)
                    ],
                    "legs": legs,
                    "approximate_distance_m": round(total, 1),
                    "approximate_walking_minutes": round(total / 1000 / WALKING_SPEED_KMH * 60, 1),
                    "stop_observation_minutes": 5 if duration == 30 else (8 if duration == 60 else 7),
                    "approximate_total_minutes": round(
                        total / 1000 / WALKING_SPEED_KMH * 60
                        + len(ordered) * (5 if duration == 30 else (8 if duration == 60 else 7)),
                        1,
                    ),
                    "elevation_gain_m": gain,
                    "elevation_loss_m": loss,
                    "highlights": highlights,
                    "field_checks": field_checks,
                    "source_urls": sources,
                    "rain_warning": "雨天は斜面・未舗装路・水辺が滑りやすくなるため、無理をしないでください。",
                    "steep_slope_warning": "標高サンプル上、急な高低差候補を含みます。実際の坂の状態を確認してください。" if steep else "急坂判定はありませんが、実際の道路勾配とは異なります。",
                    "route_note": "道路経路ではなく直線距離の最近傍順です。川・崖・線路を横切ることを前提にせず、現地の通行可能な道へ迂回してください。" if crossing_warning else "道路経路ではなく直線距離の最近傍順です。実際の道路経路・立入可否を現地で確認してください。",
                    "has_non_shrine_stop": any(not _is_shrine(item) for item in ordered),
                }
            )
    return courses


def build_theme_summary(candidates: list[Candidate], theme_definitions: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    themes = theme_definitions if theme_definitions is not None else load_theme_definitions()
    summary: list[dict[str, Any]] = []
    for theme in themes:
        matching = [candidate for candidate in candidates if _candidate_matches(candidate, theme)]
        if matching:
            summary.append(
                {
                    "theme": theme.get("id"),
                    "description": theme.get("description", ""),
                    "candidate_count": len(matching),
                    "top_candidates": [candidate.name for candidate in sorted(matching, key=lambda item: -item.total_score)[:5]],
                }
            )
    return summary
