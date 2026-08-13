import json
from pathlib import Path

from src.candidate_ranker import rank_candidates, select_recommendations
from src.course_planner import build_theme_courses
from src.elevation import ElevationClient
from src.local_registration import load_local_places, save_local_place
from src.local_sources import LocalSourceStore
from src.models import Candidate, Location


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SOURCE_DIR = ROOT / "sample-data"


def test_sample_json_has_required_place_fields() -> None:
    places = json.loads((SAMPLE_SOURCE_DIR / "example_region/places.json").read_text(encoding="utf-8"))
    required = {
        "id", "name", "latitude", "longitude", "category", "summary",
        "historical_facts", "terrain_facts", "place_name_facts", "visible_clues",
        "source_title", "source_url", "source_type", "verification_status", "source_ids",
    }
    assert places
    assert all(required <= set(place) for place in places)


def test_sample_source_store_adds_example_candidate() -> None:
    origin = Location(35.005, 139.005, "Example Region", "Example Region")
    store = LocalSourceStore(SAMPLE_SOURCE_DIR)
    region, source_ids = store.region_data(origin)
    candidates = store.candidates_for_location(origin, 2000)
    assert region and region["id"] == "example_region"
    assert "sample-source-001" in source_ids
    assert any(candidate.name == "Example Landmark" for candidate in candidates)
    assert all(candidate.source_records for candidate in candidates)


def test_generic_shrine_without_story_is_penalized_but_local_story_can_win() -> None:
    origin = Location(35.0, 139.0, "Example", "Example")
    generic_shrine = Candidate(
        "shrine", "Example Shrine", 35.001, 139.0, "寺社・史跡",
        tags={"amenity": "place_of_worship", "wikipedia": "ja:Example"},
        verification_status="verified", source_snippet="百科事典の概要", factual_claims=["神社です。"], distance_m=80,
    )
    local_story = Candidate(
        "marker", "Example Marker", 35.002, 139.0, "石碑・信仰",
        verification_status="verified", source_snippet="Sample record", factual_claims=["Sample marker."],
        historical_facts=["A marker at a route junction."], visible_clues=["Inscription and junction"],
        local_interest=True, distance_m=200,
    )
    ranked = rank_candidates([generic_shrine, local_story], origin, 1000, mode="歴史")
    assert ranked[0].candidate_id == "marker"
    assert generic_shrine.eligible is False or generic_shrine.total_score < local_story.total_score
    assert "寺社名" in " ".join(generic_shrine.penalty_reasons)


def test_theme_courses_include_30_60_90_and_non_shrine_story() -> None:
    origin = Location(35.000, 139.000, "Example", "Example")
    candidates = [
        Candidate("terrain", "Example Ridge", 35.004, 139.004, "谷戸・地形", eligible=True, total_score=82,
                  theme_tags=["谷戸と坂", "台地と崖線"], visible_clues=["Ridge and valley"],
                  terrain_facts=["Sample terrain record"]),
        Candidate("marker", "Example Road Marker", 35.002, 139.005, "石碑・信仰", eligible=True, total_score=80,
                  theme_tags=["旧道と石造物"], visible_clues=["Inscription and junction"],
                  historical_facts=["A sample road marker"]),
        Candidate("shrine", "Example Shrine", 35.003, 139.001, "寺社・史跡", eligible=True, total_score=70,
                  theme_tags=["寺社と旧集落"], historical_facts=["Sample local history"]),
    ]
    courses = build_theme_courses(origin, candidates)
    assert {course["duration_minutes"] for course in courses} >= {30, 60, 90}
    assert any(course["has_non_shrine_stop"] for course in courses)
    assert all(course["route_note"] for course in courses)


class _FakeResponse:
    def __init__(self, elevation: float):
        self.elevation = elevation

    def raise_for_status(self):
        return None

    def json(self):
        return {"elevation": self.elevation, "hsrc": "5m laser"}


class _FakeSession:
    def get(self, _url, params, headers, timeout):
        latitude = float(params["lat"])
        return _FakeResponse(50.0 if abs(latitude - 35.0) < 0.00001 else 60.0)


def test_elevation_profile_uses_gsi_cacheable_point_api(tmp_path) -> None:
    client = ElevationClient(tmp_path, session=_FakeSession(), max_candidates=1)
    profile = client.profile_at(35.0, 139.0)
    assert profile["elevation_m"] == 50.0
    assert profile["max_delta_100m"] == 10.0
    assert profile["profile"] == "谷底・谷戸候補"
    assert profile["hsrc"] == "5m laser"
    again = client.fetch_point(35.0, 139.0)
    assert again["elevation_m"] == 50.0
    assert client.cache_hits >= 1


def test_manual_local_place_is_saved_and_loaded(tmp_path) -> None:
    db = tmp_path / "local_places.sqlite3"
    save_local_place(
        db,
        name="Sample slope note",
        latitude=35.001,
        longitude=139.0,
        category="坂・高低差",
        explanation="A sample note about a change in road grade.",
        field_checks="Check the retaining wall and sightline.",
        source_url="https://example.com/note",
        confidence="複数情報から推定",
    )
    origin = Location(35.0, 139.0, "Example", "Example")
    loaded = load_local_places(db, origin, 500)
    assert len(loaded) == 1
    assert loaded[0].name == "Sample slope note"
    assert loaded[0].verification_status == "partially_verified"
