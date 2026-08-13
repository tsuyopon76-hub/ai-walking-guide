import sqlite3

import app
from src.feedback_store import save_feedback
from src.geocoding import GeocodingError, _location_from_item, broad_location_warning
from src.models import Candidate, GuideResult
from datetime import datetime, timezone


def test_broad_geocoding_result_is_marked_and_warned() -> None:
    location = _location_from_item(
        {
            "lat": "35.005",
            "lon": "139.005",
            "display_name": "Example Region",
            "type": "administrative",
            "addresstype": "suburb",
            "boundingbox": ["34.99", "35.02", "138.99", "139.02"],
        },
        "Example Region",
        "Nominatim",
        "住所・地名の変換",
    )
    assert location is not None
    assert location.is_broad is True
    assert location.accuracy_m is not None
    assert "広い地名" in (broad_location_warning(location) or "")


def test_feedback_is_saved_to_sqlite(tmp_path) -> None:
    candidate = Candidate(
        candidate_id="c1",
        name="旧道",
        latitude=35.001,
        longitude=139.0,
        category="旧道・古道",
        description="説明",
        source_urls=["https://www.openstreetmap.org/way/1"],
    )
    result = GuideResult(
        created_at=datetime(2026, 8, 7, 12, 0, tzinfo=timezone.utc),
        input_query="テスト",
        location=_location_from_item(
            {"lat": "35.0", "lon": "139.0", "display_name": "テスト地点"},
            "テスト",
            "入力",
            "直接入力",
        ),
        radius_m=500,
        mode="歴史",
        candidates=[candidate],
        recommendations=[candidate],
    )
    save_feedback(tmp_path / "feedback.sqlite3", result, candidate, "面白い")
    with sqlite3.connect(tmp_path / "feedback.sqlite3") as connection:
        row = connection.execute("SELECT candidate_name, rating, mode FROM candidate_feedback").fetchone()
    assert row == ("旧道", "面白い", "歴史")


def test_browser_location_keeps_coordinates_when_reverse_geocoding_fails(monkeypatch) -> None:
    def fail_reverse(*args, **kwargs):
        raise GeocodingError("テスト用の逆ジオコーディング失敗")

    monkeypatch.setattr(app, "reverse_geocode", fail_reverse)
    location, warning = app._location_from_browser_value(
        {"status": "success", "latitude": 35.006, "longitude": 139.006, "accuracy_m": 18}
    )
    assert location is not None
    assert location.latitude == 35.006
    assert location.accuracy_m == 18
    assert location.acquisition_method.startswith("ブラウザGeolocation API")
    assert warning and "座標で検索" in warning
