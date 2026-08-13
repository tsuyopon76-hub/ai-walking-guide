"""街歩き候補の品質評価、除外、推薦選択。"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from .models import Candidate, Location


logger = logging.getLogger(__name__)

SUPPORTED_MODES = ("おまかせ", "歴史", "地形", "地名", "建築", "個人の記憶")

# 既存JSONとの互換用。Step 2の判定はQUALITY_COMPONENTSを使う。
LEGACY_COMPONENTS = ("distance", "historicity", "rarity", "explainability", "walkability")
QUALITY_COMPONENTS = (
    "historical_specificity",
    "terrain_specificity",
    "place_name_relevance",
    "traceability",
    "source_reliability",
    "distance",
    "novelty",
    "explainable_in_30_seconds",
)

MODE_WEIGHTS: dict[str, dict[str, float]] = {
    "おまかせ": {
        "historical_specificity": 1.5,
        "terrain_specificity": 1.4,
        "place_name_relevance": 1.3,
        "traceability": 1.5,
        "source_reliability": 1.4,
        "distance": 0.9,
        "novelty": 1.0,
        "explainable_in_30_seconds": 1.5,
    },
    "歴史": {
        "historical_specificity": 2.2,
        "terrain_specificity": 0.9,
        "place_name_relevance": 1.4,
        "traceability": 1.5,
        "source_reliability": 1.7,
        "distance": 0.6,
        "novelty": 1.2,
        "explainable_in_30_seconds": 1.5,
    },
    "地形": {
        "historical_specificity": 0.8,
        "terrain_specificity": 2.3,
        "place_name_relevance": 1.2,
        "traceability": 1.8,
        "source_reliability": 1.3,
        "distance": 0.8,
        "novelty": 1.3,
        "explainable_in_30_seconds": 1.5,
    },
    "地名": {
        "historical_specificity": 1.1,
        "terrain_specificity": 1.2,
        "place_name_relevance": 2.4,
        "traceability": 1.5,
        "source_reliability": 1.6,
        "distance": 0.7,
        "novelty": 1.5,
        "explainable_in_30_seconds": 1.4,
    },
    "建築": {
        "historical_specificity": 1.5,
        "terrain_specificity": 0.8,
        "place_name_relevance": 0.8,
        "traceability": 1.7,
        "source_reliability": 1.8,
        "distance": 0.8,
        "novelty": 1.4,
        "explainable_in_30_seconds": 1.6,
    },
    "個人の記憶": {
        "historical_specificity": 1.0,
        "terrain_specificity": 1.1,
        "place_name_relevance": 1.2,
        "traceability": 1.2,
        "source_reliability": 1.0,
        "distance": 1.2,
        "novelty": 1.3,
        "explainable_in_30_seconds": 1.2,
    },
}

MIN_RECOMMENDATION_SCORE = 40.0
GENERIC_CATEGORIES = {"公園", "川・水路", "街歩きスポット"}
HIGH_TOPIC_CATEGORIES = {
    "旧道・古道",
    "坂・高低差",
    "谷戸・地形",
    "暗渠・用水路",
    "石碑・信仰",
    "地名・集落",
    "行政境界・境界標",
    "城跡・古墳",
    "廃線跡・鉄道",
}


def _clamp(value: float, lower: float = 0.0, upper: float = 5.0) -> float:
    return max(lower, min(upper, float(value)))


def _has_any(tags: Mapping[str, str], keys: tuple[str, ...]) -> bool:
    return any(tags.get(key) for key in keys)


def _legacy_scores(candidate: Candidate, radius_m: int) -> dict[str, float]:
    """旧出力の5軸。既存JSON・テストとの互換性のため残す。"""

    tags = candidate.tags
    distance_ratio = min(1.0, max(0.0, candidate.distance_m / max(1, radius_m)))
    historicity = 1.2
    if _has_any(tags, ("historic", "heritage", "old_name", "start_date", "building:year")):
        historicity += 1.8
    if tags.get("historic") in {"monument", "memorial", "ruins", "castle", "temple", "shrine", "road"}:
        historicity += 1.2
    if tags.get("railway") in {"abandoned", "disused", "razed"}:
        historicity += 0.9
    rarity = 1.0
    if tags.get("heritage") or tags.get("wikipedia") or tags.get("wikidata"):
        rarity += 1.8
    if _has_any(tags, ("old_name", "historic", "railway:historic", "waterway", "man_made")):
        rarity += 1.0
    if candidate.category in HIGH_TOPIC_CATEGORIES or candidate.category in {"地形", "鉄道跡・鉄道", "坂・旧道候補"}:
        rarity += 0.7
    explainability = 1.0
    if candidate.name and not candidate.name.startswith("名称未設定"):
        explainability += 1.3
    if candidate.source_urls:
        explainability += 0.7
    if len(tags) >= 3:
        explainability += 1.0
    if _has_any(tags, ("description", "wikipedia", "old_name", "heritage", "name:etymology")):
        explainability += 0.8
    walkability = 1.3
    if candidate.category in {"公園", "川・水路", "橋", "坂・旧道候補", "地形"}:
        walkability += 1.4
    if candidate.distance_m <= radius_m * 0.6:
        walkability += 0.8
    if candidate.category in {"寺社・史跡", "史跡・記念物", "建築・文化", "地名・集落"}:
        walkability += 0.6
    return {
        "distance": round(5.0 - 4.5 * distance_ratio, 2),
        "historicity": round(_clamp(historicity), 2),
        "rarity": round(_clamp(rarity), 2),
        "explainability": round(_clamp(explainability), 2),
        "walkability": round(_clamp(walkability), 2),
    }


def _quality_scores(candidate: Candidate, radius_m: int) -> tuple[dict[str, float], list[str]]:
    tags = candidate.tags
    signals = set(candidate.topic_signals)
    category = candidate.category
    add_reasons: list[str] = []

    historical = 0.3
    if candidate.historical_facts:
        historical += 1.8
        add_reasons.append("地域資料に固有の歴史事実がある")
    if candidate.topic_priority == "high":
        historical += 1.6
    if tags.get("historic") or tags.get("heritage") or tags.get("old_name"):
        historical += 1.6
        add_reasons.append("旧道・旧称・歴史タグがある")
    if tags.get("start_date") or tags.get("building:year"):
        historical += 0.7
    if category in {"石碑・信仰", "城跡・古墳", "廃線跡・鉄道", "旧道・古道"}:
        historical += 1.0
    if candidate.verification_status == "verified" and category in {"寺社・史跡", "史跡・記念物", "建築・文化"}:
        historical += 1.2
        add_reasons.append("公開資料で固有名と概要を確認できた")

    terrain = 0.2
    if candidate.terrain_facts:
        terrain += 1.8
        add_reasons.append("地域資料または標高データに地形事実がある")
    if candidate.terrain_profile and candidate.terrain_profile != "標高データ未取得":
        terrain += 0.9
        add_reasons.append(f"標高サンプルが{candidate.terrain_profile}を示す")
    if tags.get("natural") in {"valley", "cliff", "spring"} or tags.get("incline"):
        terrain += 2.4
        add_reasons.append("地形・高低差を示すタグがある")
    if tags.get("waterway") or tags.get("tunnel") == "culvert":
        terrain += 1.7
        add_reasons.append("水路・暗渠の痕跡を示すタグがある")
    if category in {"谷戸・地形", "暗渠・用水路", "坂・高低差"}:
        terrain += 0.8
    if category == "川・水路" and not signals:
        terrain += 0.2

    place_name = 0.2
    if candidate.place_name_facts:
        place_name += 1.8
        add_reasons.append("地域資料に地名・旧字名との接続がある")
    if tags.get("old_name") or tags.get("name:etymology"):
        place_name += 2.8
        add_reasons.append("旧称または地名由来タグがある")
    if tags.get("place"):
        place_name += 1.2
    if category in {"地名・集落", "行政境界・境界標"}:
        place_name += 1.0
    if any(word in candidate.name for word in ("谷戸", "街道", "旧道", "境界", "堀", "用水")):
        place_name += 0.8

    traceability = 0.5
    if candidate.topic_priority == "high":
        traceability += 1.8
    if candidate.topic_signals:
        traceability += min(1.4, len(candidate.topic_signals) * 0.35)
    if candidate.what_to_check or candidate.visible_clues or category not in GENERIC_CATEGORIES:
        traceability += 0.8
    if tags.get("access") in {"private", "no"}:
        traceability -= 1.4
    else:
        traceability += 0.4

    source_reliability = {
        "verified": 5.0,
        "partially_verified": 3.2,
        "unverified": 0.8,
    }.get(candidate.verification_status, 0.8)
    if candidate.verification_status == "verified":
        add_reasons.append("公開資料または地域資料で根拠を確認できた")
    elif candidate.verification_status == "partially_verified":
        add_reasons.append("OSMの歴史タグと説明・旧称が併存する")

    distance = 5.0 - 4.5 * min(1.0, max(0.0, candidate.distance_m / max(1, radius_m)))
    novelty = 1.0 if category in GENERIC_CATEGORIES else 3.0
    if candidate.topic_priority == "high":
        novelty += 1.2
    if candidate.source_type not in {"openstreetmap", ""}:
        novelty += 0.5

    explainability = 0.3
    if candidate.factual_claims:
        explainability += 1.3
    if candidate.source_snippet:
        explainability += 0.8
    if candidate.topic_signals:
        explainability += 1.2
    if candidate.historical_facts or candidate.terrain_facts or candidate.place_name_facts:
        explainability += 1.2
    if candidate.name and not candidate.name.startswith("名称未設定"):
        explainability += 0.8
    if candidate.verification_status == "unverified":
        explainability -= 0.7

    return (
        {
            "historical_specificity": round(_clamp(historical), 2),
            "terrain_specificity": round(_clamp(terrain), 2),
            "place_name_relevance": round(_clamp(place_name), 2),
            "traceability": round(_clamp(traceability), 2),
            "source_reliability": round(_clamp(source_reliability), 2),
            "distance": round(_clamp(distance), 2),
            "novelty": round(_clamp(novelty), 2),
            "explainable_in_30_seconds": round(_clamp(explainability), 2),
        },
        list(dict.fromkeys(add_reasons)),
    )


def _penalties(candidate: Candidate) -> tuple[float, list[str]]:
    penalties = 0.0
    reasons: list[str] = []
    tags = candidate.tags
    category = candidate.category
    has_specific_story = bool(
        candidate.historical_facts or candidate.terrain_facts or candidate.place_name_facts or candidate.local_source_ids
    )
    if candidate.category == "公園" and not has_specific_story:
        penalties += 20.0
        reasons.append("一般的な公園は固有の歴史・地形情報がないため大きく減点")
    elif candidate.category == "川・水路" and not has_specific_story and not candidate.topic_signals:
        penalties += 13.0
        reasons.append("通常の河川・水路で、旧河道や治水などの固有情報がない")
    elif candidate.category == "街歩きスポット":
        penalties += 18.0
        reasons.append("施設の種類や固有の話題が特定できない")
    if candidate.verification_status == "unverified":
        penalties += 8.0
        reasons.append("根拠がOSMの名称・位置情報中心で、歴史資料を確認できない")
    if candidate.name.startswith("名称未設定"):
        penalties += 10.0
        reasons.append("固有名がなく、現地で確認する対象を特定しにくい")
    if not candidate.source_snippet or len(candidate.factual_claims) <= 1:
        penalties += 5.0
        reasons.append("説明に使える具体的な根拠が少ない")
    if tags.get("amenity") in {"school", "community_centre", "townhall"} and not candidate.topic_signals:
        penalties += 12.0
        reasons.append("一般的な公共施設で、歴史的固有性が確認できない")
    if tags.get("shop") or tags.get("brand"):
        penalties += 15.0
        reasons.append("通常の商業施設・チェーン店に近い")
    if tags.get("access") in {"private", "no"}:
        penalties += 12.0
        reasons.append("立ち入り制限のタグがある")
    if category in {"寺社・史跡", "史跡・記念物"} and not (
        candidate.historical_facts or candidate.terrain_facts or candidate.place_name_facts or candidate.visible_clues
    ):
        penalties += 10.0
        reasons.append("寺社名・Wikipedia等だけで、集落・道・地形・石造物との固有の接続が確認できない")
    if tags.get("tourism") == "museum" and not has_specific_story:
        penalties += 15.0
        reasons.append("一般的な博物館は鉄道・道路史などの固有の接続が確認できない")
    return min(40.0, penalties), reasons


def _unknown_score(candidate: Candidate) -> dict[str, float]:
    """有名さより、現地で気づける固有の痕跡を評価する。各項目は0〜5。"""

    is_famous = bool(candidate.tags.get("wikipedia") or candidate.tags.get("wikidata"))
    return {
        "fame": 1.0 if is_famous else 4.0,
        "surprise": _clamp(1.0 + (1.2 if candidate.local_interest else 0.0) + (1.0 if candidate.topic_priority == "high" else 0.0)),
        "visible_trace": _clamp(1.0 + min(3.0, len(candidate.visible_clues) * 0.7) + (0.8 if candidate.terrain_profile else 0.0)),
        "explanation_specificity": _clamp(0.5 + min(3.5, len(candidate.factual_claims) * 0.55)),
        "local_uniqueness": _clamp(1.0 + (2.5 if candidate.local_interest else 0.0) + (0.8 if candidate.theme_tags else 0.0)),
    }


def _interest_bonus(candidate: Candidate) -> float:
    scores = candidate.unknown_score_components
    if not scores:
        return 0.0
    positive = sum(scores.get(key, 0.0) for key in ("surprise", "visible_trace", "explanation_specificity", "local_uniqueness"))
    fame_penalty = max(0.0, scores.get("fame", 0.0) - 1.0)
    return round(max(-3.0, positive * 0.9 - fame_penalty * 0.5), 2)


def _score_reason(candidate: Candidate, mode: str) -> str:
    if candidate.add_reasons:
        return f"{mode}モード: " + "、".join(candidate.add_reasons[:3]) + "。"
    return f"{mode}モードで距離、根拠、現地での確認可能性を評価。"


def rank_candidates(
    candidates: list[Candidate],
    origin: Location,
    radius_m: int,
    mode: str = "おまかせ",
    llm_scores: Mapping[str, Mapping[str, object]] | None = None,
    limit: int = 10,
) -> list[Candidate]:
    """全候補を品質評価し、デバッグ可能な順序で返す。"""

    if mode not in MODE_WEIGHTS:
        mode = "おまかせ"
    weights = MODE_WEIGHTS[mode]
    llm_scores = llm_scores or {}
    ranked: list[Candidate] = []
    for candidate in candidates:
        if candidate.distance_m < 0:
            candidate.distance_m = 0.0
        if candidate.distance_m == 0 and (candidate.latitude != origin.latitude or candidate.longitude != origin.longitude):
            from .geo import haversine_distance_m

            candidate.distance_m = haversine_distance_m(
                origin.latitude, origin.longitude, candidate.latitude, candidate.longitude
            )

        legacy = _legacy_scores(candidate, radius_m)
        quality, add_reasons = _quality_scores(candidate, radius_m)
        llm_item = llm_scores.get(candidate.candidate_id, {})
        use_llm = isinstance(llm_item, Mapping) and any(
            component in llm_item for component in QUALITY_COMPONENTS
        )
        if use_llm:
            # LLMは品質スコアの補助。根拠の検証状態を上書きさせない。
            for component in QUALITY_COMPONENTS:
                value = llm_item.get(component)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    quality[component] = round(_clamp(float(value)), 2)
        penalty_points, penalty_reasons = _penalties(candidate)
        candidate.unknown_score_components = _unknown_score(candidate)
        interest_bonus = _interest_bonus(candidate)
        denominator = sum(weights.values())
        weighted = sum(quality[name] * weights[name] for name in QUALITY_COMPONENTS) / denominator
        total = max(0.0, min(100.0, round(weighted * 20 - penalty_points + interest_bonus, 2)))
        candidate.score_components = legacy
        candidate.quality_components = quality
        candidate.total_score = total
        candidate.penalty_points = round(penalty_points, 2)
        candidate.add_reasons = add_reasons
        candidate.penalty_reasons = penalty_reasons
        if interest_bonus > 0:
            add_reasons.append(f"知らなかった度の加点 +{interest_bonus:.1f}")
        candidate.score_reason = _score_reason(candidate, mode)
        candidate.scoring_method = "OpenAI API +品質ルール" if use_llm else "品質ルールベース"
        candidate.eligible = total >= MIN_RECOMMENDATION_SCORE and not (
            candidate.category in GENERIC_CATEGORIES and not (candidate.topic_signals or has_specific_local_story(candidate))
        )
        if not candidate.eligible:
            candidate.exclusion_reason = _exclusion_reason(candidate)
        else:
            candidate.exclusion_reason = ""
        ranked.append(candidate)

    ranked.sort(key=lambda item: (-item.total_score, item.distance_m, item.name))
    logger.info(
        "候補を品質ランキングしました: mode=%s input=%s output=%s eligible=%s llm=%s",
        mode,
        len(candidates),
        len(ranked),
        sum(item.eligible for item in ranked),
        bool(llm_scores),
    )
    return ranked[: max(0, limit)]


def _exclusion_reason(candidate: Candidate) -> str:
    if candidate.total_score < MIN_RECOMMENDATION_SCORE:
        details = "、".join(candidate.penalty_reasons[:2]) or "総合スコアが基準未満"
        return f"品質基準 {MIN_RECOMMENDATION_SCORE:.0f}点未満（{candidate.total_score:.1f}点）: {details}"
    if candidate.category in GENERIC_CATEGORIES and not (candidate.topic_signals or has_specific_local_story(candidate)):
        return "一般的な施設で、固有の歴史・地形・地名情報が確認できない"
    return "街歩き話題としての根拠または現地確認可能性が不足"


def has_specific_local_story(candidate: Candidate) -> bool:
    """一般施設を例外的に許可できるだけの固有資料があるか。"""

    return bool(
        candidate.historical_facts
        or candidate.terrain_facts
        or candidate.place_name_facts
        or (candidate.local_interest and len(candidate.factual_claims) >= 2)
    )


def _topic_family(candidate: Candidate) -> str:
    if candidate.category in {"旧道・古道", "石碑・信仰", "城跡・古墳", "廃線跡・鉄道", "史跡・記念物", "寺社・史跡"}:
        return "history"
    if candidate.category in {"坂・高低差", "谷戸・地形", "暗渠・用水路", "川・水路", "橋", "地形"}:
        return "terrain"
    if candidate.category in {"地名・集落", "行政境界・境界標"}:
        return "placename"
    if candidate.category in {"建築・文化"}:
        return "architecture"
    return candidate.category or "other"


def select_recommendations(ranked: list[Candidate], limit: int = 3) -> list[Candidate]:
    """基準点以上から、同種の連続を避けて最大limit件を選ぶ。"""

    eligible = [candidate for candidate in ranked if candidate.eligible]
    selected: list[Candidate] = []
    families: set[str] = set()
    for candidate in eligible:
        family = _topic_family(candidate)
        if family in families and len(selected) < min(limit, 3):
            continue
        selected.append(candidate)
        families.add(family)
        candidate.selection_reason = f"品質基準を満たし、{family}系の候補として種類の重複を避けて採用。"
        if len(selected) >= limit:
            break
    if len(selected) < limit:
        for candidate in eligible:
            if candidate in selected:
                continue
            selected.append(candidate)
            candidate.selection_reason = "品質基準を満たす追加候補として採用。"
            if len(selected) >= limit:
                break
    selected_ids = {candidate.candidate_id for candidate in selected}
    for candidate in ranked:
        if candidate.candidate_id not in selected_ids and candidate.eligible and not candidate.exclusion_reason:
            candidate.exclusion_reason = "基準以上だが、カテゴリー分散・訪問候補数のため今回は未採用"
    return selected
