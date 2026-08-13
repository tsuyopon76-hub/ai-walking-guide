"""根拠と推測を分離した街歩きガイド文章の生成。"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from .geo import format_distance
from .models import Candidate, Location


logger = logging.getLogger(__name__)

STATUS_LABELS = {
    "verified": "確認済み",
    "partially_verified": "複数情報から推定",
    "unverified": "仮説・推測",
}


def _fit_text(text: str, minimum: int = 100, maximum: int = 200) -> str:
    text = " ".join(text.split())
    if len(text) > maximum:
        clipped = text[: maximum - 1].rstrip(" 、")
        boundary = max(clipped.rfind("。"), clipped.rfind("！"), clipped.rfind("？"))
        if boundary >= minimum - 20:
            return clipped[: boundary + 1]
        return clipped + "。"
    additions = (
        " 詳細な年代や由来は、現地の案内板・自治体資料で追加確認してください。",
        " 現地では地図と実際の道・地形を比べてください。",
    )
    for addition in additions:
        if len(text) >= minimum or len(text) + len(addition) > maximum:
            break
        text += addition
    return text


def _facts(candidate: Candidate) -> list[str]:
    local_facts = [*candidate.historical_facts, *candidate.terrain_facts, *candidate.place_name_facts]
    if local_facts:
        return list(dict.fromkeys(local_facts))[:4]
    if candidate.factual_claims:
        claims = [claim for claim in candidate.factual_claims if claim]
        # Wikipedia/Wikidata等の確認済み概要がある場合は、OSMの位置登録だけを
        # 「何があるか」の根拠として優先しない。
        if candidate.verification_status == "verified":
            verified_claims = [
                claim
                for claim in claims
                if not claim.startswith("OpenStreetMapでは")
                and not claim.startswith("OSMタグまたは名称に")
                and not claim.startswith("OSMの")
            ]
            if verified_claims:
                return verified_claims[:3]
        return claims[:3]
    return [f"OpenStreetMapでは「{candidate.name}」が{candidate.category}として登録されています。"]


def _inferences(candidate: Candidate) -> list[str]:
    if candidate.inferred_claims:
        return candidate.inferred_claims[:2]
    if candidate.terrain_profile and candidate.terrain_profile != "標高データ未取得":
        return [
            f"地形データ上では{candidate.terrain_profile}と判定されます。道路や水路の形がその地形に沿う可能性を、現地で確かめられます。"
        ]
    category = candidate.category
    source_text = " ".join([candidate.source_snippet, *candidate.factual_claims])
    if "新編武蔵風土記稿" in source_text or "風土記" in source_text:
        return ["近世の地誌に触れられた記録と、現在の境内や道の配置を照合できる点が面白さです。"]
    if "大山道" in source_text or "街道" in source_text:
        return ["街道の別称として残る名前と、現在の道路の曲線・幅を現地で照合できる点が面白さです。"]
    if "保存展示" in source_text or "高架下" in source_text:
        return ["保存展示の対象と現在の鉄道高架の関係を、現地で見比べられる点が面白さです。"]
    if "多摩七薬師" in source_text:
        return ["周辺の寺社だけでなく、広域の信仰ネットワークとのつながりを考える手がかりになります。"]
    if category in {"旧道・古道", "坂・高低差"}:
        return ["道路の曲線、幅、擁壁の残り方が過去の道筋を示す可能性があります。"]
    if category in {"暗渠・用水路", "川・水路", "谷戸・地形"}:
        return ["現在の水路や高低差が、土地の水の流れや旧地形を残している可能性があります。"]
    if category in {"地名・集落", "行政境界・境界標"}:
        return ["現在の地名や境界線が、過去の集落・行政区分とつながる可能性があります。"]
    if category == "石碑・信仰":
        return ["石碑の位置や向きが、かつての道・信仰圏との関係を示す可能性があります。"]
    return ["周辺の道や建物の残り方から、地域の成り立ちを考える手がかりになる可能性があります。"]


def _what_to_check(candidate: Candidate) -> str:
    if candidate.visible_clues:
        return "、".join(candidate.visible_clues[:3]).rstrip("。") + "。"
    category = candidate.category
    if category in {"旧道・古道", "坂・高低差"}:
        return "道路幅の変化、曲線、擁壁、切通し、道標を確認してください。"
    if category in {"暗渠・用水路", "川・水路", "谷戸・地形"}:
        return "水の流れ、暗渠の蓋、橋の欄干、地面の高低差を確認してください。"
    if category in {"石碑・信仰", "城跡・古墳", "史跡・記念物"}:
        return "碑文、年代、案内板、石の位置と周囲の旧道を確認してください。"
    if category in {"地名・集落", "行政境界・境界標"}:
        return "地名の表記、旧称、境界の折れ方、古い集落のまとまりを確認してください。"
    if category in {"寺社・史跡", "建築・文化", "橋"}:
        return "建立年・改修年の案内、構造、古い部材、周囲の道との関係を確認してください。"
    return "名称、案内板、道の形、周囲の高低差を確認してください。"


def _why_interesting(candidate: Candidate, facts: list[str], inferences: list[str]) -> str:
    if candidate.verification_status == "verified":
        return f"{facts[0]} {inferences[0]}"
    if candidate.verification_status == "partially_verified":
        return f"確認できた範囲では、{facts[0]} ただし一部は推定を含むため、{inferences[0]}"
    evidence_notice = "この地点に関する十分な歴史資料を確認できませんでした。歴史的な由来としては断定しません。"
    if candidate.topic_priority == "high":
        return f"{evidence_notice} 固有の話題シグナル（{', '.join(candidate.topic_signals[:2]) or candidate.category}）はありますが、{inferences[0]}"
    return f"{evidence_notice} 一般的な施設紹介にとどまらない由来は、現地資料での確認が必要です。"


def generate_guide(candidate: Candidate, origin: Location, mode: str) -> Candidate:
    """候補に事実、推測、現地確認ポイントを付ける。"""

    facts = _facts(candidate)
    inferences = _inferences(candidate)
    candidate.inferred_claims = inferences
    candidate.what_is_there = facts[0]
    candidate.why_interesting = _why_interesting(candidate, facts, inferences)
    candidate.what_to_check = _what_to_check(candidate)
    candidate.interesting_point = candidate.why_interesting
    status_label = STATUS_LABELS.get(candidate.verification_status, "未確認")
    distance = format_distance(candidate.distance_m)

    if candidate.verification_status == "unverified":
        evidence_sentence = "この地点に関する十分な歴史資料を確認できませんでした。歴史的な由来としては断定せず、以下の現地確認を提案します。"
    elif candidate.verification_status == "partially_verified":
        evidence_sentence = "情報の確度は『複数情報から推定』です。確認できた事実と、推測・可能性を分けて扱います。"
    else:
        evidence_sentence = f"情報の確度は「{status_label}」です。確認できた事実と、そこからの推測を分けて扱います。"
    description = (
        f"「{candidate.name}」は現在地から{distance}の{candidate.category}です。"
        f"何があるか：{facts[0]}"
        f"何が面白いか：{inferences[0]}"
        f"{evidence_sentence}"
        f"現地で見る点：{candidate.what_to_check}"
    )
    candidate.description = _fit_text(description)
    candidate.narration = (
        f"ここは「{candidate.name}」です。現在地から{distance}にあり、{candidate.category}として記録されています。"
        f"確認できた事実は、{facts[0]}"
        f"{inferences[0]}これは推測を含む可能性があるため、現地では{candidate.what_to_check}"
        f"確度は{status_label}です。"
    )
    candidate.confidence = status_label
    logger.debug("根拠分離済みガイドを生成しました: %s mode=%s", candidate.name, mode)
    return candidate


def generate_guides(candidates: Iterable[Candidate], origin: Location, mode: str) -> list[Candidate]:
    return [generate_guide(candidate, origin, mode) for candidate in candidates]
