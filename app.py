"""AI街歩きガイド Step 2 のStreamlitエントリーポイント。"""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import Any

import streamlit as st
from dotenv import load_dotenv

from src.candidate_ranker import SUPPORTED_MODES, rank_candidates, select_recommendations
from src.course_planner import build_theme_courses, build_theme_summary
from src.elevation import ElevationClient
from src.exporter import ExportPaths, export_guide
from src.feedback_store import save_feedback
from src.geocoding import GeocodingError, broad_location_warning, geocode_place, reverse_geocode
from src.geo import validate_coordinates
from src.geolocation_component import browser_geolocation
from src.guide_generator import generate_guides
from src.map_generator import build_map, render_map_html
from src.memory_sources import future_memory_sources
from src.local_registration import load_local_places, save_local_place
from src.local_sources import LocalSourceError, LocalSourceStore
from src.models import Candidate, GuideResult, Location
from src.openai_service import OpenAIService, OpenAIServiceError
from src.overpass_client import OverpassClient, OverpassError
from src.paths import (
    CACHE_DIR,
    DATA_DIR,
    ENV_PATH,
    FEEDBACK_DB,
    LOCAL_PLACES_DB,
    LOCAL_SOURCE_DIR,
    LOG_DIR,
    OUTPUT_DIR,
)
from src.route_planner import build_walk_plan
from src.source_enricher import SourceEnricher


load_dotenv(ENV_PATH, override=False)


def configure_logging() -> logging.Logger:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("ai_walking_guide")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        file_handler = RotatingFileHandler(
            LOG_DIR / "app.log",
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        logger.addHandler(file_handler)
    return logger


LOGGER = configure_logging()

RADIUS_OPTIONS = {"500m": 500, "1km": 1000, "2km": 2000}
DEFAULT_TEST_PLACE = "Example Region"
INPUT_MODES = ("現在地を使う", "住所を入力", "緯度・経度を直接入力")


def _location_from_browser_value(value: dict[str, Any] | None) -> tuple[Location | None, str | None]:
    if not value:
        return None, None
    if value.get("status") != "success":
        message = str(value.get("message") or "ブラウザから現在地を取得できませんでした。")
        return None, f"{message} 住所入力または緯度・経度の直接入力へ切り替えてください。"
    try:
        latitude = float(value["latitude"])
        longitude = float(value["longitude"])
        accuracy_m = float(value.get("accuracy_m")) if value.get("accuracy_m") is not None else None
        validate_coordinates(latitude, longitude)
    except (KeyError, TypeError, ValueError) as exc:
        LOGGER.warning("ブラウザ位置情報の形式が不正です: %s", exc)
        return None, "ブラウザ位置情報の形式が不正でした。住所入力または座標入力へ切り替えてください。"

    try:
        reverse = reverse_geocode(latitude, longitude, CACHE_DIR)
        return (
            replace(
                reverse,
                query=f"{latitude:.6f}, {longitude:.6f}",
                accuracy_m=accuracy_m,
                acquisition_method="ブラウザGeolocation API + 逆ジオコーディング",
                precision=f"ブラウザ測位（約{accuracy_m:.0f}m）" if accuracy_m is not None else "ブラウザ測位",
                is_broad=False,
            ),
            None,
        )
    except GeocodingError as exc:
        LOGGER.warning("現在地の逆ジオコーディングをスキップします: %s", exc)
        return (
            Location(
                latitude=latitude,
                longitude=longitude,
                display_name=f"現在地 ({latitude:.6f}, {longitude:.6f})",
                query=f"{latitude:.6f}, {longitude:.6f}",
                source="ブラウザGeolocation API",
                accuracy_m=accuracy_m,
                acquisition_method="ブラウザGeolocation API（地名変換なし）",
                precision=f"ブラウザ測位（約{accuracy_m:.0f}m）" if accuracy_m is not None else "ブラウザ測位",
            ),
            f"現在地は取得できましたが、地名変換に失敗しました。座標で検索を続行できます。{exc}",
        )


def _build_location(
    input_mode: str,
    query: str,
    latitude: float,
    longitude: float,
    current_location: Location | None = None,
) -> Location:
    if input_mode == "現在地を使う":
        if current_location is None:
            raise GeocodingError("現在地がまだ取得されていません。ブラウザのボタンを押すか、住所・座標入力へ切り替えてください。")
        return current_location
    if input_mode == "住所を入力":
        return geocode_place(query, CACHE_DIR)
    validate_coordinates(latitude, longitude)
    return Location(
        latitude=latitude,
        longitude=longitude,
        display_name=f"入力地点 ({latitude:.6f}, {longitude:.6f})",
        query=f"{latitude:.6f}, {longitude:.6f}",
        source="緯度・経度の直接入力",
        acquisition_method="緯度・経度の直接入力",
        precision="座標指定",
    )


def _run_search(
    input_mode: str,
    query: str,
    latitude: float,
    longitude: float,
    radius_m: int,
    mode: str,
    current_location: Location | None = None,
) -> tuple[GuideResult, str, ExportPaths | None, list[str]]:
    """候補取得から出力までの検索本体。"""

    warnings: list[str] = []
    location = _build_location(input_mode, query, latitude, longitude, current_location)
    broad_warning = broad_location_warning(location)
    if broad_warning:
        warnings.append(broad_warning)

    overpass_client = OverpassClient(CACHE_DIR)
    try:
        candidates = overpass_client.fetch_candidates(location, radius_m)
        if overpass_client.last_from_cache:
            warnings.append("周辺候補はローカルキャッシュから読み込みました。")
    except OverpassError as exc:
        # 地域モデル・手動登録がある地域では、Overpass停止中も根拠付き候補を表示する。
        candidates = []
        warnings.append(f"Overpass APIを利用できなかったため、地域資料と手動登録を中心に検索します。{exc}")
        LOGGER.warning("Overpassを利用できないため地域データへフォールバックします: %s", exc)

    local_store: LocalSourceStore | None = None
    region: dict[str, Any] | None = None
    region_source_ids: list[str] = []
    place_name_records: list[dict[str, Any]] = []
    local_candidates: list[Candidate] = []
    try:
        local_store = LocalSourceStore(LOCAL_SOURCE_DIR)
        region, region_source_ids = local_store.region_data(location)
        place_name_records = local_store.place_name_records(location)
        local_candidates = local_store.candidates_for_location(location, radius_m)
        local_candidates.extend(load_local_places(LOCAL_PLACES_DB, location, radius_m))
        candidates = local_store.merge_evidence(candidates, local_candidates)
        if region:
            warnings.append(f"地域モデルを適用しました: {region.get('name', region.get('id', ''))}")
    except LocalSourceError as exc:
        warnings.append(f"地域JSONを読み込めなかったため、OSM候補だけで続行します。{exc}")
        LOGGER.exception("地域JSONの読み込みに失敗しました: %s", exc)

    raw_candidate_count = len(candidates)

    source_warnings = SourceEnricher(CACHE_DIR).enrich_candidates(candidates)
    warnings.extend(source_warnings)

    elevation_client = ElevationClient(CACHE_DIR)
    origin_elevation, elevation_warnings = elevation_client.enrich_candidates(location, candidates)
    warnings.extend(elevation_warnings)

    if mode == "個人の記憶":
        warnings.append("個人の記憶モードはインターフェースのみ実装済みです。現在はOSM候補を表示します。")
        for source in future_memory_sources():
            source.search(location, radius_m)

    llm_scores: dict[str, dict[str, object]] = {}
    llm_used = False
    openai_service = OpenAIService.from_env()
    if openai_service.enabled and candidates:
        try:
            llm_scores = openai_service.evaluate_candidates(candidates, mode)
            llm_used = bool(llm_scores)
        except OpenAIServiceError as exc:
            warnings.append(str(exc))
            LOGGER.warning("OpenAI評価をスキップします: %s", exc)

    ranked = rank_candidates(candidates, location, radius_m, mode, llm_scores, limit=30)
    guided = generate_guides(ranked, location, mode)
    recommendations = select_recommendations(guided, limit=3)
    walk_plan = build_walk_plan(location, recommendations)
    themes = build_theme_summary(guided)
    courses = build_theme_courses(location, guided)

    recommendation_by_id = {candidate.candidate_id: candidate for candidate in recommendations}
    ordered_recommendations = [
        recommendation_by_id[stop["candidate_id"]]
        for stop in walk_plan.get("stops", [])
        if stop.get("candidate_id") in recommendation_by_id
    ]
    result = GuideResult(
        created_at=datetime.now().astimezone(),
        input_query=query.strip() if input_mode == "住所を入力" else location.query,
        location=location,
        radius_m=radius_m,
        mode=mode,
        candidates=guided,
        recommendations=ordered_recommendations,
        llm_used=llm_used,
        warnings=list(dict.fromkeys(warnings)),
        walk_plan=walk_plan,
        region_id=str(region.get("id", "")) if region else "",
        region_name=str(region.get("name", "")) if region else "",
        themes=themes,
        courses=courses,
        local_source_counts={"region_sources": len(region_source_ids), "local_candidates": len(local_candidates), "user_places": sum(item.candidate_id.startswith("user:") for item in local_candidates)},
        place_names=place_name_records,
        elevation={
            **origin_elevation,
            "request_count": elevation_client.request_count,
            "cache_hits": elevation_client.cache_hits,
        },
        raw_candidate_count=raw_candidate_count,
        excluded_count=sum(not candidate.eligible for candidate in guided),
    )
    map_object = build_map(location, guided, ordered_recommendations, courses=courses)
    map_html = render_map_html(map_object)
    export_paths: ExportPaths | None = None
    try:
        export_paths = export_guide(result, map_html, OUTPUT_DIR)
    except OSError as exc:
        result.warnings.append("出力ファイルの保存に失敗しました。outputフォルダーの権限を確認してください。")
        LOGGER.exception("出力に失敗しました: %s", exc)
    return result, map_html, export_paths, result.warnings


def _show_location_info(location: Location) -> None:
    st.caption("検索地点の位置情報")
    columns = st.columns(5)
    columns[0].metric("緯度", f"{location.latitude:.6f}")
    columns[1].metric("経度", f"{location.longitude:.6f}")
    columns[2].metric("位置精度", f"約{location.accuracy_m:.0f}m" if location.accuracy_m is not None else "不明")
    columns[3].metric("取得方法", location.acquisition_method[:18] or location.source)
    columns[4].metric("精度区分", location.precision)
    st.caption(f"逆ジオコーディング名: {location.display_name}")


def _show_feedback(result: GuideResult, candidate: Candidate) -> None:
    st.markdown("**この話題への評価**")
    ratings = ("面白い", "普通", "つまらない", "情報が怪しい")
    columns = st.columns(4)
    saved_key = f"feedback_saved_{result.created_at.isoformat()}_{candidate.candidate_id}"
    for column, rating in zip(columns, ratings):
        if column.button(rating, key=f"feedback_{result.created_at.isoformat()}_{candidate.candidate_id}_{rating}"):
            try:
                save_feedback(FEEDBACK_DB, result, candidate, rating)
                st.session_state[saved_key] = rating
            except (OSError, ValueError) as exc:
                LOGGER.exception("評価保存に失敗しました: %s", exc)
                st.error("評価を保存できませんでした。dataフォルダーの権限を確認してください。")
    if st.session_state.get(saved_key):
        st.caption(f"評価「{st.session_state[saved_key]}」を保存しました。")


def format_distance_for_ui(distance_m: float) -> str:
    if distance_m < 1000:
        return f"約{distance_m:.0f}m"
    return f"約{distance_m / 1000:.1f}km"


def _show_candidate(result: GuideResult, candidate: Candidate, index: int) -> None:
    st.subheader(f"{index}. {candidate.name}")
    st.caption(
        f"{candidate.category} / {format_distance_for_ui(candidate.distance_m)} / "
        f"品質スコア {candidate.total_score:.1f}/100 / 確度: {candidate.confidence}"
    )
    if candidate.unknown_score_components:
        unknown = candidate.unknown_score_components
        st.caption(
            "知らなかった度: "
            f"意外性 {unknown.get('surprise', 0):.1f} / "
            f"痕跡の見つけやすさ {unknown.get('visible_trace', 0):.1f} / "
            f"説明の具体性 {unknown.get('explanation_specificity', 0):.1f} / "
            f"地域固有性 {unknown.get('local_uniqueness', 0):.1f}"
        )
    if candidate.tags.get("road_status"):
        road_label = {"confirmed_old_road": "確認済み旧道", "old_road_candidate": "旧道候補"}.get(candidate.tags["road_status"], candidate.tags["road_status"])
        st.caption(f"旧道判定: {road_label}")
    st.markdown(f"**何があるか:** {candidate.what_is_there}")
    st.markdown(f"**何が面白いか:** {candidate.why_interesting}")
    st.markdown(f"**現地で見る点:** {candidate.what_to_check}")
    if candidate.terrain_metrics.get("elevation_m") is not None:
        st.caption(
            "地形データ上では: "
            f"標高 {candidate.terrain_metrics.get('elevation_m')}m / "
            f"100m以内の最大標高差 {candidate.terrain_metrics.get('max_delta_100m', 0)}m / "
            f"300m以内 {candidate.terrain_metrics.get('max_delta_300m', 0)}m / "
            f"{candidate.terrain_profile}"
        )
    st.write(candidate.description)
    st.markdown("**30秒程度の読み上げ原稿**")
    st.info(candidate.narration)
    if candidate.inferred_claims:
        st.caption("推測・可能性: " + " / ".join(candidate.inferred_claims))
    if candidate.source_records:
        links = []
        for record in candidate.source_records:
            marker = "確認" if record.get("verified") else "参照"
            links.append(f"[{marker}: {record.get('source_title', '出典')}]({record.get('source_url')})")
        st.markdown("**情報源:** " + "、".join(links))
    _show_feedback(result, candidate)


def _show_walk_plan(result: GuideResult) -> None:
    plan = result.walk_plan
    if not plan or not result.recommendations:
        return
    st.header("推奨訪問順")
    st.caption(str(plan.get("note", "")))
    for leg in plan.get("legs", []):
        st.write(f"{leg.get('order')}. {leg.get('from')} → {leg.get('to')}（直線 {leg.get('distance_m')}m）")
    st.metric(
        "全体の概算距離 / 徒歩時間",
        f"{float(plan.get('total_distance_m', 0)):.0f}m / 約{float(plan.get('estimated_walking_minutes', 0)):.0f}分",
    )


def _show_courses(result: GuideResult) -> None:
    if not result.courses:
        return
    st.header("テーマ別コース")
    st.caption("道路経路ではなく、直線距離による最近傍順のMVPです。川・崖・線路を横切らず、通行可能な道へ迂回してください。")
    for duration in (30, 60, 90):
        courses = [course for course in result.courses if course.get("duration_minutes") == duration]
        if not courses:
            continue
        st.subheader(f"{duration}分コース")
        for course in courses[:4]:
            with st.expander(
                f"{course.get('name')} / {course.get('approximate_distance_m', 0):.0f}m / {course.get('theme_description', '')}",
                expanded=(duration == 30 and course is courses[0]),
            ):
                st.write(f"**出発:** {course.get('start', {}).get('name', '')}")
                st.write(f"**訪問順:** {' → '.join(stop.get('name', '') for stop in course.get('stops', []))}")
                st.write(
                    f"**概算:** {course.get('approximate_distance_m', 0):.0f}m / "
                    f"徒歩約{course.get('approximate_walking_minutes', 0):.0f}分・滞在を含む約{course.get('approximate_total_minutes', course.get('approximate_walking_minutes', 0)):.0f}分 / "
                    f"登り{course.get('elevation_gain_m', 0):.1f}m・下り{course.get('elevation_loss_m', 0):.1f}m"
                )
                if course.get("highlights"):
                    st.markdown("**見どころ:** " + " / ".join(course["highlights"][:3]))
                if course.get("field_checks"):
                    st.markdown("**現地確認:** " + " / ".join(course["field_checks"][:5]))
                st.caption(str(course.get("steep_slope_warning", "")))
                st.caption(str(course.get("rain_warning", "")))
                st.caption(str(course.get("route_note", "")))


def _show_place_names(result: GuideResult) -> None:
    if not result.place_names:
        return
    with st.expander("地域の地名資料（確定説と未確認を分離）"):
        for record in result.place_names:
            status = record.get("verification_status", "unverified")
            label = {"verified": "確認済み", "partially_verified": "複数情報から推定", "unverified": "未確認"}.get(status, status)
            st.markdown(f"**{record.get('name', '')}**（{label}）")
            facts = record.get("facts") or ["この検索資料セットでは、地名の由来を確認できませんでした。"]
            for fact in facts:
                st.write(f"- {fact}")
            theories = record.get("theories") or []
            if theories:
                st.caption("説: " + " / ".join(theories))
            if record.get("source_url"):
                st.markdown(f"出典: [{record.get('source_title', '資料')}]({record.get('source_url')})")


def _show_local_registration() -> None:
    with st.expander("自分で見つけた地域ネタを登録"):
        st.caption("登録した地点は次回以降の検索候補に加わります。事実と推測を分け、立入禁止地へは入らないでください。")
        with st.form("local_place_registration"):
            columns = st.columns(2)
            name = columns[0].text_input("名称")
            category = columns[1].text_input("カテゴリー", value="地形・地域文化")
            latitude = columns[0].number_input("緯度", min_value=-90.0, max_value=90.0, value=35.005000, format="%.6f")
            longitude = columns[1].number_input("経度", min_value=-180.0, max_value=180.0, value=139.005000, format="%.6f")
            explanation = st.text_area("説明（何が面白いか）")
            field_checks = st.text_area("現地で確認する点")
            source_url = st.text_input("出典URL（任意）")
            confidence = st.selectbox("確度", ("確認済み", "複数情報から推定", "仮説・推測"))
            photo_path = st.text_input("写真パス（将来利用）")
            memo = st.text_area("メモ")
            submitted = st.form_submit_button("地域ネタを保存")
        if submitted:
            try:
                save_local_place(
                    LOCAL_PLACES_DB,
                    name=name,
                    latitude=latitude,
                    longitude=longitude,
                    category=category,
                    explanation=explanation,
                    field_checks=field_checks,
                    source_url=source_url,
                    confidence=confidence,
                    photo_path=photo_path,
                    memo=memo,
                )
                st.success("地域ネタを保存しました。次回の検索から候補になります。")
            except (OSError, ValueError) as exc:
                st.error(f"保存できませんでした: {exc}")


def _show_exports(paths: ExportPaths | None) -> None:
    if paths is None:
        return
    st.success(f"保存しました: {paths.directory}")
    columns = st.columns(5)
    download_items = [
        ("guide.html", paths.guide_html, "text/html"),
        ("guide.md", paths.guide_markdown, "text/markdown"),
        ("guide.json", paths.guide_json, "application/json"),
        ("map.html", paths.map_html, "text/html"),
        ("narration.txt", paths.narration_txt, "text/plain"),
    ]
    for column, (label, path, mime) in zip(columns, download_items):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        column.download_button(label, data=data, file_name=path.name, mime=mime, key=f"download_{path}")


def _show_debug(result: GuideResult) -> None:
    with st.expander("開発・検証用: 候補品質の詳細"):
        st.caption(f"取得候補 {result.raw_candidate_count}件 / 表示候補 {len(result.candidates)}件 / 基準外 {result.excluded_count}件")
        for candidate in result.candidates:
            st.markdown(f"### {candidate.name}")
            st.write(
                {
                    "カテゴリー": candidate.category,
                    "距離": candidate.distance_m,
                    "元データ": candidate.tags,
                    "評価点": candidate.quality_components,
                    "旧評価点": candidate.score_components,
                    "加点理由": candidate.add_reasons,
                    "減点理由": candidate.penalty_reasons,
                    "採用理由": candidate.selection_reason,
                    "除外理由": candidate.exclusion_reason,
                    "情報源": candidate.source_records,
                    "確度": candidate.verification_status,
                    "知らなかった度": candidate.unknown_score_components,
                    "地域資料": candidate.local_source_ids,
                    "地形指標": candidate.terrain_metrics,
                    "テーマ": candidate.theme_tags,
                    "採用可能": candidate.eligible,
                }
            )


def main() -> None:
    st.set_page_config(page_title="AI街歩きガイド", page_icon="🗺️", layout="wide")
    st.title("🗺️ AI街歩きガイド")
    st.write("近所の施設一覧ではなく、歴史・地形・地名の痕跡を歩いて確かめるガイドを作ります。")

    current_location: Location | None = None
    browser_message: str | None = None
    with st.sidebar:
        st.header("検索条件")
        input_mode = st.radio("地点の入力方法", INPUT_MODES, index=1)
        query = ""
        latitude = 35.005000
        longitude = 139.005000
        if input_mode == "現在地を使う":
            st.caption("localhostでは通常利用できます。HTTPSやブラウザ権限により失敗する場合は、他の入力方法へ切り替えてください。")
            browser_value = browser_geolocation(key="browser_geolocation")
            current_location, browser_message = _location_from_browser_value(browser_value)
            if browser_message:
                st.warning(browser_message)
            if current_location:
                st.success("現在地を取得しました。")
                if current_location.accuracy_m is not None:
                    st.caption(f"緯度 {current_location.latitude:.6f} / 経度 {current_location.longitude:.6f} / 精度 約{current_location.accuracy_m:.0f}m")
                else:
                    st.caption(f"緯度 {current_location.latitude:.6f} / 経度 {current_location.longitude:.6f}")
        elif input_mode == "住所を入力":
            query = st.text_input("地名または住所", value=DEFAULT_TEST_PLACE, help="初回テストはExample Regionのままで実行できます。")
        else:
            latitude = st.number_input("緯度", min_value=-90.0, max_value=90.0, value=latitude, format="%.6f")
            longitude = st.number_input("経度", min_value=-180.0, max_value=180.0, value=longitude, format="%.6f")
        radius_label = st.selectbox("検索範囲", list(RADIUS_OPTIONS), index=1)
        mode = st.selectbox("モード", list(SUPPORTED_MODES), index=0)
        debug_mode = st.checkbox("品質デバッグを表示", value=False)
        submitted = st.button("周辺の面白い話を検索", type="primary", use_container_width=True)
        st.divider()
        if os.getenv("OPENAI_API_KEY"):
            st.caption(f"評価: OpenAI API（{os.getenv('OPENAI_MODEL', 'gpt-4o-mini')}）を利用可能")
        else:
            st.caption("評価: APIキーなしの品質ルールで動作")
        st.caption("Optional external memory adapters are disabled in this public sample.")

    if submitted:
        if input_mode == "現在地を使う" and current_location is None:
            st.warning("現在地を取得できないため検索しませんでした。住所入力または緯度・経度の直接入力へ切り替えてください。")
        else:
            radius_m = RADIUS_OPTIONS[radius_label]
            try:
                with st.spinner("位置情報、候補の根拠、品質評価、訪問順を処理しています…"):
                    result, map_html, export_paths, warnings = _run_search(
                        input_mode,
                        query,
                        latitude,
                        longitude,
                        radius_m,
                        mode,
                        current_location=current_location,
                    )
                st.session_state["result"] = result
                st.session_state["map_html"] = map_html
                st.session_state["export_paths"] = export_paths
                st.session_state["debug_mode"] = debug_mode
                for warning in warnings:
                    st.warning(warning)
            except GeocodingError as exc:
                LOGGER.warning("地名・位置変換エラー: %s", exc)
                st.error(f"位置を解決できませんでした。{exc}")
            except OverpassError as exc:
                LOGGER.warning("Overpassエラー: %s", exc)
                st.error(f"周辺候補を取得できませんでした。{exc}")
                st.info("ネット接続を確認し、検索半径を小さくして再試行してください。緯度・経度の直接入力も利用できます。")
            except ValueError as exc:
                LOGGER.warning("入力値エラー: %s", exc)
                st.error(f"入力値を確認してください。{exc}")
            except Exception as exc:
                LOGGER.exception("予期しない検索エラー: %s", exc)
                st.error("検索中に予期しないエラーが発生しました。logs/app.logを確認してください。")

    result: GuideResult | None = st.session_state.get("result")
    if result is None:
        st.info("左側で地点の入力方法と条件を選び、「周辺の面白い話を検索」を押してください。")
        st.markdown("初回テスト地点は **Example Region** です。ブラウザ現在地が使えない場合も、住所・座標入力で続行できます。")
        return

    _show_location_info(result.location)
    if result.region_name:
        st.info(f"地域モデル: {result.region_name}（地域JSON・公開資料を適用）")
    if result.elevation.get("elevation_m") is not None:
        st.caption(
            f"基準地点の標高: {result.elevation.get('elevation_m')}m / "
            f"標高API呼び出し: {result.elevation.get('request_count', 0)}回 / "
            f"キャッシュ利用: {result.elevation.get('cache_hits', 0)}回"
        )
    location_warning = broad_location_warning(result.location)
    if location_warning:
        st.warning(location_warning)

    if not result.recommendations:
        st.warning("この範囲では、十分な根拠がある街歩きネタを見つけられませんでした。検索半径を広げてください。")
    else:
        st.header("おすすめ地点")
        for index, candidate in enumerate(result.recommendations, start=1):
            _show_candidate(result, candidate, index)
        _show_walk_plan(result)

    _show_courses(result)
    _show_place_names(result)

    st.header("地図")
    map_html = st.session_state.get("map_html")
    if map_html:
        try:
            import streamlit.components.v1 as components

            components.html(map_html, height=650, scrolling=False)
        except Exception as exc:
            LOGGER.exception("地図表示に失敗しました: %s", exc)
            st.error("地図の表示に失敗しました。保存されたmap.htmlをブラウザで開いてください。")
    st.caption("推奨訪問順は直線距離による概算です。実際の道路経路・徒歩時間とは異なります。")

    st.header("保存結果")
    _show_exports(st.session_state.get("export_paths"))
    if st.session_state.get("debug_mode"):
        _show_debug(result)
    else:
        with st.expander("取得候補と評価の内訳"):
            for candidate in result.candidates:
                status = "採用可能" if candidate.eligible else "基準外"
                st.write(f"{candidate.name} / {candidate.category} / {candidate.distance_m:.0f}m / {candidate.total_score:.1f}点 / {status}")
    if result.warnings:
        with st.expander("注意・警告"):
            for warning in result.warnings:
                st.write(f"- {warning}")
    _show_local_registration()


if __name__ == "__main__":
    main()
