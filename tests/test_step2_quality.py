from src.candidate_ranker import MIN_RECOMMENDATION_SCORE, rank_candidates, select_recommendations
from src.models import Candidate, Location
from src.overpass_client import deduplicate_candidates
from src.route_planner import build_walk_plan


def test_generic_park_is_not_recommended_without_topic_evidence() -> None:
    origin = Location(35.0, 139.0, "テスト地点", "テスト地点")
    park = Candidate(
        candidate_id="park",
        name="普通の公園",
        latitude=35.001,
        longitude=139.0,
        category="公園",
        tags={"leisure": "park", "name": "普通の公園"},
        distance_m=50,
    )
    ranked = rank_candidates([park], origin, 1000)
    assert ranked[0].eligible is False
    assert ranked[0].total_score < MIN_RECOMMENDATION_SCORE
    assert "公園" in ranked[0].exclusion_reason or ranked[0].penalty_reasons
    assert select_recommendations(ranked) == []


def test_high_topic_is_selected_and_quality_breakdown_is_present() -> None:
    origin = Location(35.0, 139.0, "テスト地点", "テスト地点")
    old_road = Candidate(
        candidate_id="old-road",
        name="旧道の坂",
        latitude=35.001,
        longitude=139.0,
        category="旧道・古道",
        tags={"historic": "road", "old_name": "旧街道", "name": "旧道の坂"},
        source_urls=["https://www.openstreetmap.org/way/1"],
        source_snippet="historic=road, old_name=旧街道",
        factual_claims=["OSMにhistoric=roadとold_nameが記録されています。"],
        verification_status="partially_verified",
        topic_priority="high",
        topic_signals=["historic=road", "旧称・地名由来タグ"],
        distance_m=100,
    )
    ranked = rank_candidates([old_road], origin, 1000, mode="歴史")
    selected = select_recommendations(ranked)
    assert selected == [old_road]
    assert set(old_road.quality_components) == {
        "historical_specificity",
        "terrain_specificity",
        "place_name_relevance",
        "traceability",
        "source_reliability",
        "distance",
        "novelty",
        "explainable_in_30_seconds",
    }
    assert old_road.selection_reason


def test_duplicate_named_river_elements_are_collapsed() -> None:
    first = Candidate(
        candidate_id="river-1",
        name="小川",
        latitude=35.0,
        longitude=139.0,
        category="川・水路",
        tags={"waterway": "stream", "name": "小川"},
        distance_m=100,
        parent_key="川・水路:小川",
    )
    second = Candidate(
        candidate_id="river-2",
        name="小川",
        latitude=35.001,
        longitude=139.001,
        category="川・水路",
        tags={"waterway": "stream", "name": "小川", "description": "説明"},
        distance_m=180,
        parent_key="川・水路:小川",
    )
    collapsed = deduplicate_candidates([first, second])
    assert len(collapsed) == 1
    assert collapsed[0].candidate_id == "river-2"


def test_walk_plan_uses_nearest_neighbor_and_estimates_time() -> None:
    origin = Location(35.0, 139.0, "現在地", "現在地")
    near = Candidate("near", "近い地点", 35.001, 139.0, "旧道・古道")
    far = Candidate("far", "遠い地点", 35.003, 139.0, "谷戸・地形")
    plan = build_walk_plan(origin, [far, near])
    assert [stop["candidate_id"] for stop in plan["stops"]] == ["near", "far"]
    assert len(plan["legs"]) == 2
    assert plan["is_actual_road_route"] is False
    assert plan["estimated_walking_minutes"] > 0

