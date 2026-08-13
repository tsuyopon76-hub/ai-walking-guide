"""地域モデルJSONを読み込み、OSM候補へ根拠とテーマを結合する。"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

from .geo import haversine_distance_m
from .models import Candidate, Location


logger = logging.getLogger(__name__)


def _normalise(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value)).casefold()
    return re.sub(r"[\s　・「」『』（）()［］\[\]、,.-]", "", value)


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if value is None:
        return []
    return [str(value).strip()] if str(value).strip() else []


def _valid_record(record: Any) -> bool:
    return isinstance(record, dict) and bool(str(record.get("id", "")).strip())


class LocalSourceError(RuntimeError):
    """地域JSONが読めない、または形式が不正な場合のエラー。"""


class LocalSourceStore:
    """data/local_sources配下の地域データを扱う小さなリポジトリ。"""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._cache: dict[Path, list[dict[str, Any]] | dict[str, Any]] = {}
        self._regions = self._read_json(self.root / "regions.json", expected="list")

    def _read_json(self, path: Path, expected: str) -> list[dict[str, Any]] | dict[str, Any]:
        if not path.exists():
            raise LocalSourceError(f"地域データが見つかりません: {path}")
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LocalSourceError(f"地域データを読み込めません: {path.name}") from exc
        if expected == "list" and not isinstance(value, list):
            raise LocalSourceError(f"地域データの形式が不正です: {path.name}")
        if expected == "dict" and not isinstance(value, dict):
            raise LocalSourceError(f"地域データの形式が不正です: {path.name}")
        return value

    @property
    def regions(self) -> list[dict[str, Any]]:
        return [item for item in self._regions if isinstance(item, dict)]

    def region_for_location(self, location: Location) -> dict[str, Any] | None:
        for region in self.regions:
            bbox = region.get("bbox")
            if not isinstance(bbox, list) or len(bbox) != 4:
                continue
            south, west, north, east = (float(value) for value in bbox)
            if south <= location.latitude <= north and west <= location.longitude <= east:
                return region
        return None

    def _region_dir(self, region: dict[str, Any]) -> Path:
        data_dir = str(region.get("data_dir") or region.get("id") or "")
        if not data_dir or Path(data_dir).name != data_dir:
            raise LocalSourceError("地域データのdata_dirが不正です")
        return self.root / data_dir

    def _load_records(self, region: dict[str, Any], filename: str) -> list[dict[str, Any]]:
        path = self._region_dir(region) / filename
        cached = self._cache.get(path)
        if isinstance(cached, list):
            return cached
        value = self._read_json(path, expected="list")
        records = [record for record in value if _valid_record(record)]
        self._cache[path] = records
        return records

    def region_data(self, location: Location) -> tuple[dict[str, Any] | None, list[str]]:
        region = self.region_for_location(location)
        if region is None:
            return None, []
        source_ids: list[str] = []
        try:
            for record in self._load_records(region, "sources.json"):
                source_ids.append(str(record["id"]))
        except LocalSourceError:
            logger.exception("地域のsources.jsonを読み込めませんでした")
        return region, source_ids

    def _candidate_from_record(
        self,
        record: dict[str, Any],
        record_type: str,
        origin: Location,
    ) -> Candidate | None:
        try:
            latitude = float(record["latitude"])
            longitude = float(record["longitude"])
            name = str(record["name"]).strip()
            category = str(record.get("category") or "街歩きスポット").strip()
        except (KeyError, TypeError, ValueError):
            return None
        if not name:
            return None
        historical = _as_list(record.get("historical_facts"))
        terrain = _as_list(record.get("terrain_facts"))
        place_name = _as_list(record.get("place_name_facts"))
        facts = historical + terrain + place_name
        verification = str(record.get("verification_status") or "unverified")
        if verification not in {"verified", "partially_verified", "unverified"}:
            verification = "unverified"
        source_url = str(record.get("source_url") or "")
        source_title = str(record.get("source_title") or "地域資料")
        source_type = str(record.get("source_type") or "local_json")
        source_ids = _as_list(record.get("source_ids"))
        source_ids.append(str(record["id"]))
        source_record = {
            "source_type": source_type,
            "source_title": source_title,
            "source_url": source_url,
            "source_snippet": str(record.get("summary") or "")[:500],
            "verified": verification == "verified",
            "verification_status": verification,
            "last_checked": record.get("last_checked", ""),
        }
        tags = {
            "local_source_id": str(record["id"]),
            "local_record_type": record_type,
            "local_status": verification,
            "name": name,
            "alternate_names": "|".join(_as_list(record.get("alternate_names"))),
        }
        if record_type == "road":
            tags["historic"] = "road"
            tags["road_status"] = str(record.get("status") or "old_road_candidate")
        if record_type == "terrain":
            tags["natural"] = "valley" if "谷" in category or "谷" in name else "terrain"
        if category == "川・水路":
            tags["waterway"] = "river"
        if verification == "verified":
            topic_priority = "high"
        elif facts:
            topic_priority = "medium"
        else:
            topic_priority = "low"
        topic_signals = [f"地域資料:{record_type}"]
        if historical:
            topic_signals.append("地域資料の歴史事実")
        if terrain:
            topic_signals.append("地域資料の地形事実")
        if place_name:
            topic_signals.append("地域資料の地名事実")
        return Candidate(
            candidate_id=f"local:{record_type}:{record['id']}",
            name=name,
            latitude=latitude,
            longitude=longitude,
            category=category,
            tags=tags,
            source_urls=[source_url] if source_url else [],
            distance_m=haversine_distance_m(origin.latitude, origin.longitude, latitude, longitude),
            source_type=source_type,
            source_title=source_title,
            source_url=source_url,
            source_snippet=(str(record.get("summary") or "") + " " + " ".join(facts))[:500],
            verification_status=verification,
            factual_claims=facts[:8],
            source_records=[source_record],
            topic_priority=topic_priority,
            topic_signals=topic_signals,
            parent_key=f"local:{_normalise(name)}",
            local_source_ids=list(dict.fromkeys(source_ids)),
            historical_facts=historical,
            terrain_facts=terrain,
            place_name_facts=place_name,
            visible_clues=_as_list(record.get("visible_clues")) or _as_list(record.get("evidence")),
            theme_tags=_as_list(record.get("theme_tags")),
            story_role=str(record.get("story_role") or ""),
            local_interest=True,
        )

    def candidates_for_location(self, location: Location, radius_m: int) -> list[Candidate]:
        region = self.region_for_location(location)
        if region is None:
            return []
        candidates: list[Candidate] = []
        files = (("places.json", "place"), ("historical_roads.json", "road"), ("terrain_features.json", "terrain"))
        for filename, record_type in files:
            try:
                records = self._load_records(region, filename)
            except LocalSourceError:
                logger.exception("地域ファイルを読み込めませんでした: %s", filename)
                continue
            for record in records:
                candidate = self._candidate_from_record(record, record_type, location)
                if candidate and candidate.distance_m <= radius_m * 1.25:
                    candidates.append(candidate)
        return _deduplicate_local(candidates)

    def merge_evidence(self, osm_candidates: list[Candidate], local_candidates: list[Candidate]) -> list[Candidate]:
        """同名・近接のOSM要素に地域資料を結合し、二重表示を避ける。"""

        merged = list(osm_candidates)
        for local in local_candidates:
            match: Candidate | None = None
            local_names = {_normalise(local.name), *(_normalise(name) for name in local.tags.get("alternate_names", "").split("|"))}
            for candidate in merged:
                name_match = _normalise(candidate.name) in local_names or _normalise(local.name) == _normalise(candidate.name)
                close = haversine_distance_m(candidate.latitude, candidate.longitude, local.latitude, local.longitude) <= 180
                if name_match or (close and candidate.category == local.category):
                    match = candidate
                    break
            if match is None:
                merged.append(local)
                continue
            _merge_candidate_fields(match, local)
        return _deduplicate_local(merged)

    def source_catalog(self, location: Location) -> list[dict[str, Any]]:
        region = self.region_for_location(location)
        if region is None:
            return []
        try:
            return self._load_records(region, "sources.json")
        except LocalSourceError:
            return []

    def place_name_records(self, location: Location) -> list[dict[str, Any]]:
        region = self.region_for_location(location)
        if region is None:
            return []
        try:
            return self._load_records(region, "place_names.json")
        except LocalSourceError:
            return []


def _merge_unique(target: list[str], values: Iterable[str]) -> None:
    for value in values:
        if value and value not in target:
            target.append(value)


def _merge_candidate_fields(target: Candidate, local: Candidate) -> None:
    _merge_unique(target.source_urls, local.source_urls)
    _merge_unique(target.local_source_ids, local.local_source_ids)
    _merge_unique(target.factual_claims, local.factual_claims)
    _merge_unique(target.historical_facts, local.historical_facts)
    _merge_unique(target.terrain_facts, local.terrain_facts)
    _merge_unique(target.place_name_facts, local.place_name_facts)
    _merge_unique(target.visible_clues, local.visible_clues)
    _merge_unique(target.topic_signals, local.topic_signals)
    _merge_unique(target.theme_tags, local.theme_tags)
    for record in local.source_records:
        if not any(item.get("source_url") == record.get("source_url") for item in target.source_records):
            target.source_records.append(record)
    target.source_snippet = " ".join(filter(None, [target.source_snippet, local.source_snippet]))[:800]
    if local.verification_status == "verified" or (
        local.verification_status == "partially_verified" and target.verification_status == "unverified"
    ):
        target.verification_status = local.verification_status
        target.source_type = local.source_type
        target.source_title = local.source_title
        target.source_url = local.source_url
    if local.historical_facts or local.terrain_facts or local.place_name_facts:
        target.topic_priority = "high"
        # OSMの行政区画名より、地域資料が説明する歩行テーマ名を優先する。
        if target.category == "地名・集落" and local.name:
            target.name = local.name
    target.local_interest = True
    target.story_role = target.story_role or local.story_role
    target.parent_key = target.parent_key or local.parent_key


def _deduplicate_local(candidates: list[Candidate]) -> list[Candidate]:
    result: list[Candidate] = []
    for candidate in candidates:
        duplicate: Candidate | None = None
        for existing in result:
            same_name = _normalise(existing.name) == _normalise(candidate.name)
            close = haversine_distance_m(existing.latitude, existing.longitude, candidate.latitude, candidate.longitude) <= 180
            same_parent = bool(existing.parent_key and existing.parent_key == candidate.parent_key)
            if same_name or same_parent or (close and existing.category == candidate.category and candidate.local_interest):
                duplicate = existing
                break
        if duplicate is None:
            result.append(candidate)
        else:
            _merge_candidate_fields(duplicate, candidate)
            if candidate.verification_status == "verified" and duplicate.verification_status != "verified":
                duplicate.latitude = candidate.latitude
                duplicate.longitude = candidate.longitude
    return result
