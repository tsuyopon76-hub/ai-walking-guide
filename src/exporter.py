"""検索結果をHTML、Markdown、JSON、読み上げテキストへ保存する。"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .geo import format_distance
from .models import Candidate, GuideResult


@dataclass(frozen=True)
class ExportPaths:
    directory: Path
    guide_html: Path
    guide_markdown: Path
    guide_json: Path
    map_html: Path
    narration_txt: Path


def safe_folder_name(value: str) -> str:
    """Windowsでフォルダー名に使えない文字を置換する。"""

    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value.strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip(" .")
    return cleaned[:80] or "地点"


def _source_markdown(candidate: Candidate) -> str:
    records = candidate.source_records
    if not records and candidate.source_urls:
        records = [{"source_title": f"出典{index}", "source_url": url} for index, url in enumerate(candidate.source_urls, start=1)]
    if not records:
        return "出典なし"
    return "、".join(
        f"[{record.get('source_title', '出典')}]({record.get('source_url')})"
        for record in records
    )


def build_markdown(result: GuideResult) -> str:
    """GuideResultから人が読めるMarkdownを作る。"""

    lines = [
        "# AI街歩きガイド",
        "",
        f"- 日時: {result.created_at.isoformat(timespec='seconds')}",
        f"- 入力地点: {result.input_query}",
        f"- 解決された地点: {result.location.display_name}",
        f"- 緯度・経度: {result.location.latitude:.6f}, {result.location.longitude:.6f}",
        f"- 位置精度: {result.location.accuracy_m:.1f}m" if result.location.accuracy_m is not None else "- 位置精度: 不明",
        f"- 取得方法: {result.location.acquisition_method}",
        f"- 精度区分: {result.location.precision}",
        f"- 検索半径: {result.radius_m}m",
        f"- 選択モード: {result.mode}",
        f"- 評価方法: {'OpenAI API +距離ルール' if result.llm_used else 'ルールベース'}",
        f"- 地域モデル: {result.region_name or '対象地域モデルなし'}",
        f"- 地域資料候補: {result.local_source_counts.get('local_candidates', 0)}件",
        f"- 基準地点の標高: {result.elevation.get('elevation_m')}m" if result.elevation.get('elevation_m') is not None else "- 基準地点の標高: 未取得",
        "",
        "## おすすめ3地点（品質基準を満たした0〜3件。3件を必須にしない）",
        "",
    ]
    if not result.recommendations:
        lines.append("この範囲では、十分な根拠がある街歩きネタを見つけられませんでした。検索半径を広げてください。")
    for index, candidate in enumerate(result.recommendations[:3], start=1):
        lines.extend(
            [
                f"### {index}. {candidate.name}",
                "",
                f"- 距離: {format_distance(candidate.distance_m)}",
                f"- カテゴリー: {candidate.category}",
                f"- 総合スコア: {candidate.total_score:.1f}/100",
                f"- 情報の確度: {candidate.confidence}",
                f"- 何があるか: {candidate.what_is_there}",
                f"- 何が面白いか: {candidate.why_interesting}",
                f"- 現地で見る点: {candidate.what_to_check}",
                f"- 知らなかった度: {json.dumps(candidate.unknown_score_components, ensure_ascii=False)}",
                f"- 採用理由: {candidate.selection_reason}",
                "",
                candidate.description,
                "",
                "#### 読み上げ原稿",
                "",
                candidate.narration,
                "",
                f"情報源: {_source_markdown(candidate)}",
                "",
            ]
        )
    if result.walk_plan and result.recommendations:
        lines.extend(["## 推奨訪問順", "", f"- 方法: {result.walk_plan.get('method', '')}", f"- 全体の概算距離: {result.walk_plan.get('total_distance_m', 0)}m", f"- 概算徒歩時間: {result.walk_plan.get('estimated_walking_minutes', 0)}分", f"- 注意: {result.walk_plan.get('note', '')}", ""])
        for leg in result.walk_plan.get("legs", []):
            lines.append(f"{leg.get('order')}. {leg.get('from')} → {leg.get('to')}（直線 {leg.get('distance_m')}m）")
        lines.append("")
    if result.themes:
        lines.extend(["## テーマ一覧", ""])
        for theme in result.themes:
            lines.append(f"- {theme.get('theme')}: {theme.get('description', '')}（候補{theme.get('candidate_count', 0)}件）")
        lines.append("")
    if result.place_names:
        lines.extend(["## 地域の地名資料", ""])
        for record in result.place_names:
            status = {"verified": "確認済み", "partially_verified": "複数情報から推定", "unverified": "未確認"}.get(record.get("verification_status"), "未確認")
            lines.append(f"### {record.get('name', '')}（{status}）")
            facts = record.get("facts") or ["この検索資料セットでは、地名の由来を確認できませんでした。"]
            lines.extend(f"- {fact}" for fact in facts)
            if record.get("theories"):
                lines.append(f"- 別説・仮説: {' / '.join(record.get('theories', []))}")
            if record.get("source_url"):
                lines.append(f"- 出典: [{record.get('source_title', '資料')}]({record.get('source_url')})")
            lines.append("")
    if result.courses:
        lines.extend(["## テーマ別コース（直線距離の概算）", ""])
        for course in result.courses:
            lines.extend(
                [
                    f"### {course.get('name', '')}",
                    f"- 訪問順: {' → '.join(stop.get('name', '') for stop in course.get('stops', []))}",
                    f"- 距離・時間: {course.get('approximate_distance_m', 0)}m / 徒歩約{course.get('approximate_walking_minutes', 0)}分 / 滞在を含む約{course.get('approximate_total_minutes', course.get('approximate_walking_minutes', 0))}分",
                    f"- 高低差: 登り{course.get('elevation_gain_m', 0)}m / 下り{course.get('elevation_loss_m', 0)}m",
                    f"- 現地確認: {' / '.join(course.get('field_checks', []))}",
                    f"- 注意: {course.get('route_note', '')}",
                    "",
                ]
            )
    lines.extend(["## 取得した候補一覧", ""])
    for candidate in result.candidates:
        status = "採用可能" if candidate.eligible else "基準外"
        reason = candidate.exclusion_reason or candidate.selection_reason
        lines.append(f"- {candidate.name}（{candidate.category}、{format_distance(candidate.distance_m)}、スコア {candidate.total_score:.1f}、{status}）")
        if reason:
            lines.append(f"  - 判定理由: {reason}")
    if result.warnings:
        lines.extend(["", "## 注意・警告", ""])
        lines.extend(f"- {warning}" for warning in result.warnings)
    return "\n".join(lines).rstrip() + "\n"


def build_html(result: GuideResult) -> str:
    """説明を含む保存用HTMLを作る。地図は同じフォルダーのmap.htmlを参照する。"""

    cards: list[str] = []
    for index, candidate in enumerate(result.recommendations[:3], start=1):
        source_links = " ".join(
            f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener">出典{source_index}</a>'
            for source_index, url in enumerate(candidate.source_urls, start=1)
        )
        cards.append(
            f"<article><h3>{index}. {html.escape(candidate.name)}</h3>"
            f"<p><b>{html.escape(candidate.category)}</b> / {html.escape(format_distance(candidate.distance_m))} / "
            f"確度: {html.escape(candidate.confidence)}</p>"
            f"<p><b>何があるか:</b> {html.escape(candidate.what_is_there)}</p>"
            f"<p><b>何が面白いか:</b> {html.escape(candidate.why_interesting)}</p>"
            f"<p><b>現地で見る点:</b> {html.escape(candidate.what_to_check)}</p>"
            f"<p><b>知らなかった度:</b> {html.escape(json.dumps(candidate.unknown_score_components, ensure_ascii=False))}</p>"
            f"<p>{html.escape(candidate.description)}</p>"
            f"<p><b>面白さのポイント:</b> {html.escape(candidate.interesting_point)}</p>"
            f"<p><b>読み上げ原稿:</b> {html.escape(candidate.narration)}</p>"
            f"<p>{source_links}</p></article>"
        )
    if not cards:
        cards.append("<p>この範囲では、十分な根拠がある街歩きネタを見つけられませんでした。検索半径を広げてください。</p>")
    walk_html = ""
    if result.walk_plan and result.recommendations:
        walk_html = "<h2>推奨訪問順</h2><p>" + html.escape(str(result.walk_plan.get("note", ""))) + "</p><ol>"
        walk_html += "".join(
            f"<li>{html.escape(str(leg.get('from')))} → {html.escape(str(leg.get('to')))}（直線 {leg.get('distance_m')}m）</li>"
            for leg in result.walk_plan.get("legs", [])
        ) + "</ol>"
    course_html = ""
    if result.courses:
        items = []
        for course in result.courses:
            items.append(
                f"<li><b>{html.escape(str(course.get('name', '')))}</b>: "
                f"{html.escape(' → '.join(str(stop.get('name', '')) for stop in course.get('stops', [])))} / "
                f"{course.get('approximate_distance_m', 0)}m / 約{course.get('approximate_walking_minutes', 0)}分"
                f"<br>{html.escape(str(course.get('route_note', '')))}</li>"
            )
        course_html = "<h2>テーマ別コース</h2><ul>" + "".join(items) + "</ul>"
    return f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><title>AI街歩きガイド</title>
<style>body{{font-family:system-ui,'Yu Gothic',sans-serif;line-height:1.8;max-width:960px;margin:2rem auto;padding:0 1rem;color:#222}}article{{border:1px solid #ddd;border-radius:8px;padding:1rem;margin:1rem 0}}iframe{{width:100%;height:600px;border:1px solid #ccc}}</style>
</head><body><h1>AI街歩きガイド</h1>
<p>入力地点: {html.escape(result.input_query)} / {result.location.latitude:.6f}, {result.location.longitude:.6f} / 半径 {result.radius_m}m / モード {html.escape(result.mode)}</p>
<h2>地図</h2><iframe src="map.html" title="街歩き地図"></iframe>
<h2>おすすめ3地点（品質基準を満たした0〜3件。3件を必須にしない）</h2>{''.join(cards)}{walk_html}{course_html}
</body></html>
"""


def build_narration(result: GuideResult) -> str:
    lines = ["AI街歩きガイド 読み上げ原稿", ""]
    if not result.recommendations:
        lines.append("この範囲では、十分な根拠がある街歩きネタを見つけられませんでした。検索半径を広げてください。")
    for index, candidate in enumerate(result.recommendations[:3], start=1):
        lines.extend([f"【おすすめ{index}・{candidate.name}】", candidate.narration, ""])
    return "\n".join(lines).rstrip() + "\n"


def export_guide(
    result: GuideResult,
    map_html: str,
    output_root: str | Path = "output",
) -> ExportPaths:
    """日時と地名でフォルダーを作り、成果物を保存する。"""

    root = Path(output_root)
    timestamp = result.created_at.strftime("%Y-%m-%d_%H%M%S")
    directory = root / f"{timestamp}_{safe_folder_name(result.location.display_name)}"
    directory.mkdir(parents=True, exist_ok=True)
    guide_html_path = directory / "guide.html"
    guide_markdown_path = directory / "guide.md"
    guide_json_path = directory / "guide.json"
    map_html_path = directory / "map.html"
    narration_path = directory / "narration.txt"

    guide_html_path.write_text(build_html(result), encoding="utf-8", newline="\n")
    guide_markdown_path.write_text(build_markdown(result), encoding="utf-8", newline="\n")
    guide_json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    map_html_path.write_text(map_html, encoding="utf-8", newline="\n")
    narration_path.write_text(build_narration(result), encoding="utf-8", newline="\n")
    return ExportPaths(
        directory=directory,
        guide_html=guide_html_path,
        guide_markdown=guide_markdown_path,
        guide_json=guide_json_path,
        map_html=map_html_path,
        narration_txt=narration_path,
    )
