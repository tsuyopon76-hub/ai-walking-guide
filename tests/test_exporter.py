import json
from datetime import datetime, timezone

from src.exporter import build_markdown, export_guide, safe_folder_name
from src.models import Candidate, GuideResult, Location


def make_result() -> GuideResult:
    location = Location(35.005, 139.005, "Example Region", "Example Region", "テスト")
    candidate = Candidate(
        candidate_id="osm:node:1",
        name="テスト石碑",
        latitude=35.006,
        longitude=139.005,
        category="史跡・記念物",
        source_urls=["https://www.openstreetmap.org/node/1"],
        distance_m=120,
        total_score=82.5,
        description="これはテスト用の説明です。",
        narration="これはテスト用の読み上げ原稿です。",
        interesting_point="地図と現地を比べられる点。",
        confidence="複数情報から推定",
    )
    return GuideResult(
        created_at=datetime(2026, 8, 7, 12, 30, tzinfo=timezone.utc),
        input_query="Example Region",
        location=location,
        radius_m=1000,
        mode="歴史",
        candidates=[candidate],
        recommendations=[candidate],
    )


def test_json_and_markdown_output(tmp_path) -> None:
    result = make_result()
    paths = export_guide(result, "<html>map</html>", tmp_path / "output")
    payload = json.loads(paths.guide_json.read_text(encoding="utf-8"))
    assert payload["location"]["display_name"] == "Example Region"
    assert payload["recommendations"][0]["name"] == "テスト石碑"
    markdown = paths.guide_markdown.read_text(encoding="utf-8")
    assert "おすすめ3地点" in markdown
    assert "https://www.openstreetmap.org/node/1" in markdown
    assert paths.map_html.read_text(encoding="utf-8") == "<html>map</html>"


def test_safe_folder_name_replaces_windows_reserved_characters() -> None:
    assert safe_folder_name('A:B/C*D?') == "A_B_C_D_"
