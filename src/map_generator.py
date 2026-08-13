"""Folium地図の生成。"""

from __future__ import annotations

import html
from collections.abc import Sequence

import folium

from .geo import format_distance
from .models import Candidate, Location


def _popup_html(candidate: Candidate, rank: int | None = None) -> str:
    title = f"{rank}. {candidate.name}" if rank else candidate.name
    links = " ".join(
        f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener">出典{index}</a>'
        for index, url in enumerate(candidate.source_urls, start=1)
    )
    return (
        f"<div style='min-width:230px'><strong>{html.escape(title)}</strong><br>"
        f"カテゴリー: {html.escape(candidate.category)}<br>距離: {html.escape(format_distance(candidate.distance_m))}<br>"
        f"<b>何が面白いか:</b> {html.escape(candidate.why_interesting)}<br>"
        f"<b>現地で見る点:</b> {html.escape(candidate.what_to_check)}<br>"
        f"{html.escape(candidate.description)}<br>確度: {html.escape(candidate.confidence)}<br>{links}</div>"
    )


def build_map(
    origin: Location,
    candidates: Sequence[Candidate],
    recommendations: Sequence[Candidate],
    courses: Sequence[dict[str, object]] | None = None,
) -> folium.Map:
    """現在地、候補、推薦地点、直線を描画したFolium Mapを返す。"""

    map_object = folium.Map(
        location=[origin.latitude, origin.longitude],
        zoom_start=14,
        control_scale=True,
        tiles="OpenStreetMap",
    )
    folium.Marker(
        [origin.latitude, origin.longitude],
        tooltip="現在地 / 検索地点",
        popup=html.escape(origin.display_name),
        icon=folium.Icon(color="blue", icon="home"),
    ).add_to(map_object)

    recommended_ids = {candidate.candidate_id for candidate in recommendations}
    for candidate in candidates:
        if candidate.candidate_id in recommended_ids:
            continue
        folium.CircleMarker(
            [candidate.latitude, candidate.longitude],
            radius=5,
            color="#777777",
            fill=True,
            fill_color="#aaaaaa",
            fill_opacity=0.8,
            tooltip=candidate.name,
            popup=folium.Popup(_popup_html(candidate), max_width=360),
        ).add_to(map_object)

    colors = ["red", "darkgreen", "purple"]
    for index, candidate in enumerate(recommendations[:3], start=1):
        folium.Marker(
            [candidate.latitude, candidate.longitude],
            tooltip=f"おすすめ{index}: {candidate.name}",
            popup=folium.Popup(_popup_html(candidate, index), max_width=360),
            icon=folium.Icon(color=colors[index - 1], icon=str(index), prefix="glyphicon"),
        ).add_to(map_object)
        folium.PolyLine(
            [[origin.latitude, origin.longitude], [candidate.latitude, candidate.longitude]],
            color=colors[index - 1],
            weight=3,
            opacity=0.65,
            tooltip=f"現在地 → おすすめ{index}",
        ).add_to(map_object)

    if len(recommendations) >= 2:
        route = [[origin.latitude, origin.longitude]] + [[candidate.latitude, candidate.longitude] for candidate in recommendations[:3]]
        folium.PolyLine(route, color="#5555aa", weight=2, dash_array="6", opacity=0.7, tooltip="おすすめ順の簡易ルート").add_to(map_object)
    # テーマコースは各時間帯の最初の1本だけを地図へ重ね、地図を過密にしない。
    shown_durations: set[object] = set()
    course_colors = {30: "#e67e22", 60: "#16a085", 90: "#8e44ad"}
    for course in courses or []:
        duration = course.get("duration_minutes")
        if duration in shown_durations:
            continue
        stops = course.get("stops")
        if not isinstance(stops, list) or not stops:
            continue
        points = [[origin.latitude, origin.longitude]]
        for stop in stops:
            if not isinstance(stop, dict):
                continue
            try:
                points.append([float(stop["latitude"]), float(stop["longitude"])])
            except (KeyError, TypeError, ValueError):
                continue
        if len(points) < 2:
            continue
        color = course_colors.get(int(duration), "#444444") if isinstance(duration, (int, float)) else "#444444"
        folium.PolyLine(
            points,
            color=color,
            weight=3,
            dash_array="3 7",
            opacity=0.55,
            tooltip=f"{course.get('name', 'テーマコース')}（概算）",
        ).add_to(map_object)
        shown_durations.add(duration)
    return map_object


def render_map_html(map_object: folium.Map) -> str:
    """Folium地図を保存可能なHTMLに変換する。"""

    return map_object.get_root().render()
