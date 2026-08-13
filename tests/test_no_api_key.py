from src.guide_generator import generate_guides
from src.candidate_ranker import rank_candidates
from src.models import Candidate, Location
from src.openai_service import OpenAIService


def test_openai_service_is_disabled_without_api_key(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    service = OpenAIService.from_env()
    assert service.enabled is False
    assert service.evaluate_candidates([], "おまかせ") == {}


def test_rule_based_guide_works_without_api_key() -> None:
    origin = Location(35.0, 139.0, "テスト", "テスト")
    candidate = Candidate(
        candidate_id="test",
        name="テストの橋",
        latitude=35.001,
        longitude=139.0,
        category="橋",
        tags={"man_made": "bridge", "name": "テストの橋"},
        distance_m=120,
    )
    guided = generate_guides([candidate], origin, "おまかせ")[0]
    assert 100 <= len(guided.description) <= 200
    assert guided.narration
    assert guided.confidence in {"確認済み", "複数情報から推定", "仮説・推測"}


def test_ranker_reports_rule_based_mode_without_api_key() -> None:
    origin = Location(35.0, 139.0, "テスト", "テスト")
    candidate = Candidate("test", "旧道", 35.001, 139.0, "旧道・古道", topic_priority="high", topic_signals=["historic=road"])
    ranked = rank_candidates([candidate], origin, 1000)
    assert ranked[0].scoring_method == "品質ルールベース"
