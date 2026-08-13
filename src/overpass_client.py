"""OpenStreetMap Overpass APIから街歩き候補を取得する。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import unicodedata
from typing import Any
from urllib.parse import quote

import requests

from .cache import JsonCache
from .geo import haversine_distance_m, validate_coordinates
from .models import Candidate, Location


logger = logging.getLogger(__name__)

DEFAULT_OVERPASS_ENDPOINT = "https://overpass-api.de/api/interpreter"
FALLBACK_OVERPASS_ENDPOINTS = (
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
DEFAULT_OVERPASS_TIMEOUT_SECONDS = 20.0

HIGH_TOPIC_WORDS = (
    "旧道",
    "古道",
    "街道",
    "谷戸",
    "暗渠",
    "旧河道",
    "河川跡",
    "用水",
    "庚申",
    "道祖神",
    "馬頭観音",
    "石碑",
    "板碑",
    "城跡",
    "古墳",
    "廃線",
    "境界",
)


class OverpassError(RuntimeError):
    """Overpass APIの通信または応答検証エラー。"""


def build_overpass_query(latitude: float, longitude: float, radius_m: int) -> str:
    """必要な種類をまとめたOverpass QLを作る。"""

    validate_coordinates(latitude, longitude)
    if radius_m not in {500, 1000, 2000}:
        raise ValueError("検索半径は500、1000、2000メートルのいずれかです。")

    # 数値は検証済みの値を固定小数点で埋め込み、任意のQLを受け付けない。
    lat_text = f"{latitude:.6f}"
    lon_text = f"{longitude:.6f}"
    return f"""[out:json][timeout:35];
(
  nwr(around:{radius_m},{lat_text},{lon_text})[\"historic\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"heritage\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"amenity\"~\"place_of_worship|grave_yard\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"tourism\"~\"museum|artwork|attraction\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"leisure\"=\"park\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"natural\"~\"water|spring|cliff\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"natural\"=\"valley\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"waterway\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"man_made\"~\"bridge|watermill|water_tower\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"railway\"~\"abandoned|disused|razed\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"historic\"=\"road\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"old_name\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"disused:highway\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"highway\"~\"track|path|steps\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"place\"~\"locality|quarter|neighbourhood|village|hamlet\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"boundary\"=\"administrative\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"name:etymology\"];
  nwr(around:{radius_m},{lat_text},{lon_text})[\"name\"~\"旧道|古道|街道|坂|谷戸|暗渠|用水|河道|庚申|道祖神|馬頭|石碑|板碑|境界|城跡|古墳|廃線|橋|神社|寺|碑\",i];
);
out center tags;"""


def _element_coordinates(element: dict[str, Any]) -> tuple[float, float] | None:
    """node/way/relationから代表座標を取り出す。"""

    try:
        if element.get("type") == "node":
            latitude = float(element["lat"])
            longitude = float(element["lon"])
        else:
            center = element["center"]
            latitude = float(center["lat"])
            longitude = float(center["lon"])
        validate_coordinates(latitude, longitude)
        return latitude, longitude
    except (KeyError, TypeError, ValueError):
        return None


def _wikipedia_url(value: str) -> str | None:
    """wikipediaタグをURLに変換する。"""

    if not value:
        return None
    if value.startswith("http://") or value.startswith("https://"):
        return value
    if ":" in value:
        language, title = value.split(":", 1)
    else:
        language, title = "ja", value
    if not language or not title:
        return None
    return f"https://{quote(language)}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"


def _category_from_tags(tags: dict[str, str]) -> str:
    """OSMタグを利用者向けのカテゴリーにまとめる。"""

    historic = tags.get("historic", "")
    amenity = tags.get("amenity", "")
    tourism = tags.get("tourism", "")
    natural = tags.get("natural", "")
    railway = tags.get("railway", "")
    waterway = tags.get("waterway", "")
    man_made = tags.get("man_made", "")
    highway = tags.get("highway", "")
    place = tags.get("place", "")
    name = tags.get("name", "")
    name_text = f"{name} {tags.get('name:ja', '')} {tags.get('old_name', '')}"

    if any(word in name_text for word in ("庚申", "道祖神", "馬頭観音", "石碑", "板碑")):
        return "石碑・信仰"
    if any(word in name_text for word in ("旧道", "古道", "街道")) or historic == "road" or tags.get("disused:highway"):
        return "旧道・古道"
    if "谷戸" in name_text or natural == "valley":
        return "谷戸・地形"
    if any(word in name_text for word in ("暗渠", "旧河道", "河川跡", "用水")) or tags.get("tunnel") == "culvert":
        return "暗渠・用水路"
    if any(word in name_text for word in ("境界", "行政境")) or tags.get("boundary") == "administrative":
        return "行政境界・境界標"
    if any(word in name_text for word in ("城跡", "古墳")) or historic in {"castle", "archaeological_site"}:
        return "城跡・古墳"
    if any(word in name_text for word in ("廃線", "鉄道跡")) or railway in {"abandoned", "disused", "razed"}:
        return "廃線跡・鉄道"
    # track/path は一般の遊歩道や農道も大量に含むため、坂・旧道の根拠には
    # しない。坂名、incline、階段、または廃止道路タグがある場合だけ昇格する。
    if "坂" in name_text or tags.get("incline") or highway == "steps":
        return "坂・高低差"
    if tags.get("name:etymology") or tags.get("old_name") or place:
        return "地名・集落"
    if historic in {"temple", "shrine", "monument", "memorial", "ruins", "castle", "wayside_cross", "road"}:
        return "史跡・記念物"
    if tags.get("heritage") or amenity in {"place_of_worship", "grave_yard"}:
        return "寺社・史跡"
    if railway in {"abandoned", "disused", "razed"} or tags.get("railway:historic"):
        return "鉄道跡・鉄道"
    if waterway or natural == "water":
        return "川・水路"
    if natural in {"spring", "cliff"}:
        return "地形"
    if man_made == "bridge" or tags.get("bridge"):
        return "橋"
    if "坂" in name or highway == "steps":
        return "坂・旧道候補"
    if place:
        return "地名・集落"
    if tourism in {"museum", "artwork", "attraction"} or tags.get("building"):
        return "建築・文化"
    if tags.get("leisure") == "park":
        return "公園"
    return "街歩きスポット"


def _topic_profile(tags: dict[str, str], category: str, name: str) -> tuple[str, list[str]]:
    """候補をブラタモリ的な話題の優先度とシグナルに分類する。"""

    text = f"{name} {tags.get('name:ja', '')} {tags.get('old_name', '')} {tags.get('description', '')}"
    signals: list[str] = []
    if tags.get("historic") in {"road", "boundary_stone", "wayside_cross", "archaeological_site", "castle", "ruins"}:
        signals.append(f"historic={tags['historic']}")
    if tags.get("heritage") or tags.get("heritage:operator"):
        signals.append("heritage登録")
    if tags.get("old_name") or tags.get("name:etymology"):
        signals.append("旧称・地名由来タグ")
    if tags.get("disused:highway"):
        signals.append("廃止道路タグ")
    if tags.get("waterway") in {"ditch", "canal", "drain", "stream"} or tags.get("tunnel") == "culvert":
        signals.append("水路・暗渠タグ")
    if tags.get("railway") in {"abandoned", "disused", "razed"}:
        signals.append("廃線・休止鉄道タグ")
    if tags.get("natural") in {"valley", "cliff", "spring"} or tags.get("incline"):
        signals.append("地形・高低差タグ")
    if tags.get("boundary") == "administrative" or tags.get("boundary"):
        signals.append("境界タグ")
    for word in HIGH_TOPIC_WORDS:
        if word in text:
            signals.append(f"名称に「{word}」")
    strong_high_category = category in {
        "旧道・古道",
        "谷戸・地形",
        "暗渠・用水路",
        "石碑・信仰",
        "行政境界・境界標",
        "城跡・古墳",
        "廃線跡・鉄道",
    }
    place_name_has_evidence = category == "地名・集落" and bool(
        tags.get("old_name") or tags.get("name:etymology") or any("地名" in signal for signal in signals)
    )
    terrain_has_evidence = category == "坂・高低差" and bool(
        tags.get("incline") or tags.get("historic") or any("名称に「坂」" in signal for signal in signals)
    )
    if strong_high_category or place_name_has_evidence or terrain_has_evidence:
        return "high", list(dict.fromkeys(signals))
    if category in {"寺社・史跡", "史跡・記念物", "建築・文化", "橋"} or tags.get("start_date"):
        return "medium", list(dict.fromkeys(signals))
    return "low", list(dict.fromkeys(signals))


def _candidate_from_element(element: dict[str, Any], origin: Location) -> Candidate | None:
    coordinates = _element_coordinates(element)
    if coordinates is None:
        return None
    tags_raw = element.get("tags", {})
    if not isinstance(tags_raw, dict):
        return None
    tags = {str(key): str(value) for key, value in tags_raw.items() if value is not None and str(value).strip()}
    if not tags:
        return None

    name = (
        tags.get("name:ja")
        or tags.get("name")
        or tags.get("official_name")
        or tags.get("old_name")
        or f"名称未設定の{_category_from_tags(tags)}"
    ).strip()
    element_type = str(element.get("type", "unknown"))
    element_id = str(element.get("id", "unknown"))
    source_urls = [f"https://www.openstreetmap.org/{element_type}/{element_id}"]
    wiki_url = _wikipedia_url(tags.get("wikipedia", ""))
    if wiki_url:
        source_urls.append(wiki_url)
    latitude, longitude = coordinates
    distance_m = haversine_distance_m(origin.latitude, origin.longitude, latitude, longitude)
    category = _category_from_tags(tags)
    topic_priority, topic_signals = _topic_profile(tags, category, name)
    source_snippet_parts = [f"OSM上で「{category}」として登録"]
    for key in ("historic", "heritage", "old_name", "waterway", "railway", "natural", "boundary"):
        if tags.get(key):
            source_snippet_parts.append(f"{key}={tags[key]}")
    source_snippet = "、".join(source_snippet_parts)
    factual_claims = [f"OpenStreetMapでは「{name}」が{category}として登録されています。"]
    for signal in topic_signals:
        factual_claims.append(f"OSMの{signal}があります。")
    parent_key = tags.get("wikidata") or tags.get("wikipedia") or f"{category}:{_normalise_name(name)}"
    return Candidate(
        candidate_id=f"osm:{element_type}:{element_id}",
        name=name,
        latitude=latitude,
        longitude=longitude,
        category=category,
        tags=tags,
        source_urls=source_urls,
        distance_m=distance_m,
        source_type="openstreetmap",
        source_title="OpenStreetMap",
        source_url=source_urls[0],
        source_snippet=source_snippet,
        factual_claims=factual_claims,
        topic_priority=topic_priority,
        topic_signals=topic_signals,
        parent_key=parent_key,
    )


def parse_overpass_elements(payload: Any, origin: Location, max_candidates: int = 100) -> list[Candidate]:
    """Overpass JSONを検証し、候補モデルに変換する。"""

    if not isinstance(payload, dict) or not isinstance(payload.get("elements"), list):
        raise OverpassError("Overpass APIの応答にelements配列がありません。")

    candidates: list[Candidate] = []
    for element in payload["elements"][:max_candidates]:
        if not isinstance(element, dict):
            continue
        candidate = _candidate_from_element(element, origin)
        if candidate is None:
            continue
        candidates.append(candidate)
    return deduplicate_candidates(candidates)


def _normalise_name(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[\s　・「」『』（）()［］\[\]、,.-]", "", value)


def _candidate_strength(candidate: Candidate) -> int:
    return (
        len(candidate.tags)
        + len(candidate.topic_signals) * 3
        + (5 if candidate.tags.get("wikipedia") or candidate.tags.get("wikidata") else 0)
        + (3 if candidate.tags.get("description") else 0)
    )


def deduplicate_candidates(candidates: list[Candidate]) -> list[Candidate]:
    """同じ河川・公園・寺社などのOSM要素を1候補へまとめる。"""

    result: list[Candidate] = []
    for candidate in candidates:
        name_key = _normalise_name(candidate.name)
        duplicate_index: int | None = None
        for index, existing in enumerate(result):
            same_parent = candidate.parent_key and candidate.parent_key == existing.parent_key
            same_name = name_key and name_key == _normalise_name(existing.name)
            same_family = candidate.category == existing.category
            close_enough = candidate.distance_m <= 150 or existing.distance_m <= 150
            broad_element = candidate.category in {"川・水路", "公園", "寺社・史跡", "史跡・記念物", "建築・文化"}
            if same_parent or (same_name and same_family and (broad_element or close_enough)):
                duplicate_index = index
                break
        if duplicate_index is None:
            result.append(candidate)
        elif _candidate_strength(candidate) > _candidate_strength(result[duplicate_index]):
            result[duplicate_index] = candidate
    return result


class OverpassClient:
    """キャッシュ付きのOverpass APIクライアント。"""

    def __init__(
        self,
        cache_dir: str | os.PathLike[str],
        endpoint: str | None = None,
        timeout_seconds: float = DEFAULT_OVERPASS_TIMEOUT_SECONDS,
        session: requests.Session | None = None,
    ) -> None:
        self.cache = JsonCache(Path(cache_dir))
        self.endpoint = endpoint or os.getenv("OVERPASS_ENDPOINT", DEFAULT_OVERPASS_ENDPOINT)
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()
        self.last_from_cache = False

    def fetch_candidates(self, origin: Location, radius_m: int) -> list[Candidate]:
        """指定地点周辺の候補を取得する。"""

        key = {
            "endpoint": self.endpoint,
            "query_version": 2,
            "latitude": round(origin.latitude, 3),
            "longitude": round(origin.longitude, 3),
            "radius_m": radius_m,
        }
        query = build_overpass_query(origin.latitude, origin.longitude, radius_m)

        def fetch() -> Any:
            endpoints = [self.endpoint]
            if self.endpoint == DEFAULT_OVERPASS_ENDPOINT:
                endpoints.extend(item for item in FALLBACK_OVERPASS_ENDPOINTS if item != self.endpoint)
            last_error: Exception | None = None
            timed_out = False
            for endpoint in endpoints:
                try:
                    response = self.session.post(
                        endpoint,
                        data={"data": query},
                        headers={"User-Agent": "ai-walking-guide-mvp/0.2 (local Windows application)"},
                        timeout=self.timeout_seconds,
                    )
                    response.raise_for_status()
                    payload = response.json()
                    if not isinstance(payload, dict):
                        raise ValueError("応答がJSONオブジェクトではありません")
                    if endpoint != self.endpoint:
                        logger.warning("Overpass代替エンドポイントを使用しました: %s", endpoint)
                    return payload
                except requests.Timeout as exc:
                    timed_out = True
                    last_error = exc
                    logger.warning("Overpassタイムアウト: %s", endpoint)
                except (requests.RequestException, ValueError) as exc:
                    last_error = exc
                    logger.warning("Overpassエンドポイントに失敗しました: %s (%s)", endpoint, exc)
            if timed_out:
                raise OverpassError(
                    "Overpass APIが時間内に応答しませんでした。検索半径を小さくするか、しばらくして再試行してください。"
                ) from last_error
            if isinstance(last_error, ValueError):
                raise OverpassError("Overpass APIからJSONではない応答が返りました。") from last_error
            raise OverpassError(
                "Overpass APIに接続できませんでした。ネット接続を確認するか、しばらくして再試行してください。"
            ) from last_error

        try:
            payload, self.last_from_cache = self.cache.get_or_fetch("overpass", key, fetch)
            candidates = parse_overpass_elements(payload, origin)
        except OverpassError:
            raise
        except (OSError, TypeError, ValueError) as exc:
            raise OverpassError("Overpass結果のキャッシュまたは解析に失敗しました。ログを確認してください。") from exc

        logger.info(
            "Overpass候補を取得しました: lat=%s lon=%s radius=%s count=%s cache=%s",
            origin.latitude,
            origin.longitude,
            radius_m,
            len(candidates),
            self.last_from_cache,
        )
        return candidates
