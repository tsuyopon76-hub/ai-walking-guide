"""Step 3の実データ検証A〜D。通常は run.bat のアプリから実行するが、検証時はCLIでも使える。"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app
from src.elevation import ElevationClient
from src.overpass_client import OverpassClient
from src.source_enricher import SourceEnricher


CASES = [
    ("A", "Example Region center", 35.005000, 139.005000),
    ("B", "Example Region north", 35.007000, 139.005000),
    ("C", "Example Region east", 35.005000, 139.007000),
    ("D", "Example Region south", 35.003000, 139.005000),
]


def _self_evaluation(result) -> str:
    interesting = sum(
        bool(item.historical_facts or item.terrain_facts or item.place_name_facts) and bool(item.visible_clues)
        for item in result.recommendations
    )
    if interesting >= 2:
        return "高い: 固有資料と現地確認点が複数ある"
    if interesting == 1:
        return "中: 少なくとも1件は痕跡を確認したくなるが、他は追加資料が必要"
    return "低い: 根拠のある採用候補が少ない"


def run() -> dict[str, object]:
    os.environ.pop("OPENAI_API_KEY", None)
    # 実データ検証ではAPI負荷を抑えるため、原点と上位3候補だけ標高サンプルを取る。
    os.environ.setdefault("GSI_MAX_CANDIDATES", "3")
    # 公開エンドポイントが沈黙した場合も、A〜Dを個別に短時間で報告できるようにする。
    app.OverpassClient = lambda cache: OverpassClient(cache, timeout_seconds=5.0)
    app.SourceEnricher = lambda cache: SourceEnricher(cache, max_external_lookups=0)
    app.ElevationClient = lambda cache: ElevationClient(cache, timeout_seconds=3.0, max_candidates=3)
    report: dict[str, object] = {"created_at": datetime.now().astimezone().isoformat(timespec="seconds"), "cases": []}
    for case_id, label, latitude, longitude in CASES:
        item: dict[str, object] = {"id": case_id, "label": label, "latitude": latitude, "longitude": longitude}
        try:
            result, _map_html, paths, warnings = app._run_search(
                "緯度・経度を直接入力",
                label,
                latitude,
                longitude,
                2000,
                "おまかせ",
            )
            generic_excluded = [
                candidate.name
                for candidate in result.candidates
                if not candidate.eligible and candidate.category in {"公園", "川・水路", "街歩きスポット", "建築・文化"}
            ]
            excluded_candidates = [
                {
                    "name": candidate.name,
                    "category": candidate.category,
                    "reason": candidate.exclusion_reason,
                }
                for candidate in result.candidates
                if not candidate.eligible
            ]
            source_titles = list(
                dict.fromkeys(
                    record.get("source_title", "")
                    for candidate in result.recommendations
                    for record in candidate.source_records
                    if record.get("source_title")
                )
            )
            item.update(
                {
                    "candidate_count": len(result.candidates),
                    "recommended_count": len(result.recommendations),
                    "recommendations": [
                        {
                            "name": candidate.name,
                            "category": candidate.category,
                            "score": candidate.total_score,
                            "verification_status": candidate.verification_status,
                            "source_urls": candidate.source_urls,
                            "historical_facts": candidate.historical_facts,
                            "terrain_facts": candidate.terrain_facts,
                            "place_name_facts": candidate.place_name_facts,
                            "visible_clues": candidate.visible_clues,
                            "terrain_profile": candidate.terrain_profile,
                        }
                        for candidate in result.recommendations
                    ],
                    "themes": result.themes,
                    "course_count": len(result.courses),
                    "course_names": [course.get("name") for course in result.courses[:6]],
                    "elevation": result.elevation,
                    "place_name_records": len(app.LocalSourceStore(app.LOCAL_SOURCE_DIR).place_name_records(result.location)),
                    "old_road_candidates": [candidate.name for candidate in result.candidates if "旧道" in candidate.category],
                    "water_candidates": [candidate.name for candidate in result.candidates if candidate.category in {"川・水路", "暗渠・用水路"}],
                    "generic_excluded": generic_excluded[:20],
                    "excluded_candidates": excluded_candidates[:30],
                    "source_titles": source_titles,
                    "warnings": warnings,
                    "self_evaluation": _self_evaluation(result),
                    "output_directory": str(paths.directory) if paths else "",
                }
            )
        except Exception as exc:  # noqa: BLE001 - A〜Dを個別に報告する検証スクリプト
            item["error"] = f"{type(exc).__name__}: {exc}"
        report["cases"].append(item)
    output = Path(app.OUTPUT_DIR) / "step3_validation_latest.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
