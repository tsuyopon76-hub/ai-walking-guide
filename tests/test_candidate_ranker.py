from src.candidate_ranker import rank_candidates
from src.models import Candidate, Location


def test_candidate_ranking_prefers_historic_named_candidate() -> None:
    origin = Location(35.0, 139.0, "テスト地点", "テスト地点")
    historic = Candidate(
        candidate_id="historic",
        name="古い石碑",
        latitude=35.001,
        longitude=139.0,
        category="史跡・記念物",
        tags={"historic": "memorial", "heritage": "2", "description": "案内板あり"},
        source_urls=["https://www.openstreetmap.org/node/1"],
        distance_m=120,
    )
    park = Candidate(
        candidate_id="park",
        name="近所の公園",
        latitude=35.0005,
        longitude=139.0,
        category="公園",
        tags={"leisure": "park"},
        source_urls=["https://www.openstreetmap.org/node/2"],
        distance_m=60,
    )
    ranked = rank_candidates([park, historic], origin, 1000, mode="歴史")
    assert ranked[0].candidate_id == "historic"
    assert ranked[0].total_score > ranked[1].total_score
    assert set(ranked[0].score_components) == {"distance", "historicity", "rarity", "explainability", "walkability"}


def test_ranking_limits_to_ten() -> None:
    origin = Location(35.0, 139.0, "テスト地点", "テスト地点")
    candidates = [
        Candidate(
            candidate_id=str(index),
            name=f"地点{index}",
            latitude=35.0,
            longitude=139.0 + index / 10000,
            category="街歩きスポット",
            distance_m=index,
        )
        for index in range(15)
    ]
    assert len(rank_candidates(candidates, origin, 2000)) == 10

