"""アプリケーション内で共有するデータモデル。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Location:
    """検索の基準地点。"""

    latitude: float
    longitude: float
    display_name: str
    query: str
    source: str = "入力"
    accuracy_m: float | None = None
    acquisition_method: str = "入力"
    precision: str = "不明"
    is_broad: bool = False
    geocoding_type: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Candidate:
    """OpenStreetMap等から得た街歩き候補。"""

    candidate_id: str
    name: str
    latitude: float
    longitude: float
    category: str
    tags: dict[str, str] = field(default_factory=dict)
    source_urls: list[str] = field(default_factory=list)
    distance_m: float = 0.0
    score_components: dict[str, float] = field(default_factory=dict)
    total_score: float = 0.0
    scoring_method: str = "ルールベース"
    score_reason: str = ""
    description: str = ""
    narration: str = ""
    interesting_point: str = ""
    confidence: str = "仮説・推測"
    # Step 2: 根拠と品質管理のための構造化フィールド。
    source_type: str = "openstreetmap"
    source_title: str = "OpenStreetMap"
    source_url: str = ""
    source_snippet: str = ""
    verification_status: str = "unverified"
    factual_claims: list[str] = field(default_factory=list)
    inferred_claims: list[str] = field(default_factory=list)
    source_records: list[dict[str, Any]] = field(default_factory=list)
    quality_components: dict[str, float] = field(default_factory=dict)
    penalty_points: float = 0.0
    add_reasons: list[str] = field(default_factory=list)
    penalty_reasons: list[str] = field(default_factory=list)
    selection_reason: str = ""
    exclusion_reason: str = ""
    eligible: bool = False
    topic_priority: str = "low"
    topic_signals: list[str] = field(default_factory=list)
    what_is_there: str = ""
    why_interesting: str = ""
    what_to_check: str = ""
    parent_key: str = ""
    # Step 3: 地域資料・地形・テーマ分析用のフィールド。
    local_source_ids: list[str] = field(default_factory=list)
    historical_facts: list[str] = field(default_factory=list)
    terrain_facts: list[str] = field(default_factory=list)
    place_name_facts: list[str] = field(default_factory=list)
    visible_clues: list[str] = field(default_factory=list)
    terrain_metrics: dict[str, Any] = field(default_factory=dict)
    terrain_profile: str = ""
    theme_tags: list[str] = field(default_factory=list)
    story_role: str = ""
    unknown_score_components: dict[str, float] = field(default_factory=dict)
    local_interest: bool = False

    def __post_init__(self) -> None:
        if not self.source_url and self.source_urls:
            self.source_url = self.source_urls[0]
        if not self.source_urls and self.source_url:
            self.source_urls = [self.source_url]
        if not self.source_records and self.source_url:
            self.source_records = [
                {
                    "source_type": self.source_type,
                    "source_title": self.source_title,
                    "source_url": self.source_url,
                    "source_snippet": self.source_snippet,
                    "verified": self.verification_status == "verified",
                }
            ]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GuideResult:
    """1回の検索結果。保存形式の基礎となるモデル。"""

    created_at: datetime
    input_query: str
    location: Location
    radius_m: int
    mode: str
    candidates: list[Candidate]
    recommendations: list[Candidate]
    llm_used: bool = False
    warnings: list[str] = field(default_factory=list)
    walk_plan: dict[str, Any] = field(default_factory=dict)
    region_id: str = ""
    region_name: str = ""
    themes: list[dict[str, Any]] = field(default_factory=list)
    courses: list[dict[str, Any]] = field(default_factory=list)
    local_source_counts: dict[str, int] = field(default_factory=dict)
    place_names: list[dict[str, Any]] = field(default_factory=list)
    elevation: dict[str, Any] = field(default_factory=dict)
    raw_candidate_count: int = 0
    excluded_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "created_at": self.created_at.isoformat(timespec="seconds"),
            "input_query": self.input_query,
            "location": self.location.to_dict(),
            "radius_m": self.radius_m,
            "mode": self.mode,
            "llm_used": self.llm_used,
            "warnings": list(self.warnings),
            "walk_plan": dict(self.walk_plan),
            "region_id": self.region_id,
            "region_name": self.region_name,
            "themes": list(self.themes),
            "courses": list(self.courses),
            "local_source_counts": dict(self.local_source_counts),
            "place_names": list(self.place_names),
            "elevation": dict(self.elevation),
            "raw_candidate_count": self.raw_candidate_count,
            "excluded_count": self.excluded_count,
            "recommendations": [item.to_dict() for item in self.recommendations],
            "candidates": [item.to_dict() for item in self.candidates],
        }
