"""公開APIと検索リンクを使った候補の情報源補完。

本文の無断スクレイピングは行わず、Wikipedia API / Wikidata EntityData APIを
利用できる場合だけ短い概要を取得する。それ以外は公式サイトの検索リンクを
「参照候補」として保存し、検証済みとは扱わない。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import requests

from .cache import JsonCache
from .models import Candidate


logger = logging.getLogger(__name__)

USER_AGENT = "ai-walking-guide-mvp/0.2 (local Windows application)"
WIKIPEDIA_API = "https://{language}.wikipedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/wiki/Special:EntityData/{entity}.json"


def _normalise(value: str) -> str:
    return "".join(value.casefold().split()).replace("・", "")


def _add_source(
    candidate: Candidate,
    source_type: str,
    source_title: str,
    source_url: str,
    source_snippet: str = "",
    verified: bool = False,
) -> None:
    if not source_url:
        return
    if source_url not in candidate.source_urls:
        candidate.source_urls.append(source_url)
    if not any(record.get("source_url") == source_url for record in candidate.source_records):
        candidate.source_records.append(
            {
                "source_type": source_type,
                "source_title": source_title,
                "source_url": source_url,
                "source_snippet": source_snippet[:500],
                "verified": verified,
            }
        )
    if verified:
        candidate.source_type = source_type
        candidate.source_title = source_title
        candidate.source_url = source_url
        candidate.source_snippet = source_snippet[:500]
        candidate.verification_status = "verified"
        if source_snippet:
            claim = f"{source_title}の概要には「{source_snippet[:220]}」とあります。"
            if claim not in candidate.factual_claims:
                candidate.factual_claims.append(claim)


class SourceEnricher:
    """候補に出典レコードと公開APIの短い概要を付ける。"""

    def __init__(
        self,
        cache_dir: str | os.PathLike[str],
        session: requests.Session | None = None,
        timeout_seconds: float = 8.0,
        max_external_lookups: int = 5,
    ) -> None:
        self.cache = JsonCache(Path(cache_dir), ttl_seconds=14 * 24 * 60 * 60)
        self.session = session or requests.Session()
        self.timeout_seconds = timeout_seconds
        self.max_external_lookups = max_external_lookups
        self.external_lookups = 0

    def enrich_candidates(self, candidates: list[Candidate]) -> list[str]:
        warnings: list[str] = []
        for candidate in candidates:
            self._add_reference_links(candidate)
            should_lookup = (
                candidate.tags.get("wikipedia")
                or candidate.tags.get("wikidata")
                or (
                    candidate.topic_priority == "high"
                    and (candidate.category != "地名・集落" or bool(candidate.topic_signals))
                )
            )
            # 地域JSONに自治体資料がすでにある候補へ、曖昧なWikipedia検索を重ねない。
            if candidate.local_interest:
                should_lookup = False
            if should_lookup and self.external_lookups < self.max_external_lookups:
                try:
                    self._enrich_direct_sources(candidate)
                except (OSError, requests.RequestException, ValueError, KeyError, TypeError) as exc:
                    logger.info("出典API補完をスキップしました: %s (%s)", candidate.name, exc)
                    warnings.append(f"{candidate.name}: Wikipedia/Wikidataの概要取得をスキップしました。リンクは保存しています。")
            self._finalize_verification(candidate)
        return list(dict.fromkeys(warnings))

    def _add_reference_links(self, candidate: Candidate) -> None:
        query = quote_plus(candidate.name)
        self._safe_add_reference(candidate, "wikipedia_search", "Wikipedia検索", f"https://ja.wikipedia.org/w/index.php?search={query}")
        self._safe_add_reference(candidate, "wikidata_search", "Wikidata検索", f"https://www.wikidata.org/w/index.php?search={query}")
        self._safe_add_reference(
            candidate,
            "gsi_map",
            "地理院地図",
            f"https://maps.gsi.go.jp/#16/{candidate.latitude:.6f}/{candidate.longitude:.6f}",
        )
        self._safe_add_reference(
            candidate,
            "cultural_heritage_search",
            "文化遺産オンライン検索",
            f"https://bunka.nii.ac.jp/heritages/search?freetext={query}",
        )

    @staticmethod
    def _safe_add_reference(candidate: Candidate, source_type: str, title: str, url: str) -> None:
        _add_source(candidate, source_type, title, url, "検索・参照用リンク（本文の確認は未実施）", verified=False)

    def _enrich_direct_sources(self, candidate: Candidate) -> None:
        wikipedia = candidate.tags.get("wikipedia", "")
        if wikipedia:
            language, title = self._split_wikipedia(wikipedia)
            result = self._fetch_wikipedia(language, title)
            if result:
                url, snippet = result
                _add_source(candidate, "wikipedia", f"Wikipedia（{title}）", url, snippet, verified=True)

        wikidata = candidate.tags.get("wikidata", "")
        if wikidata:
            entity = wikidata.rsplit("/", 1)[-1]
            result = self._fetch_wikidata(entity)
            if result:
                url, title, snippet = result
                _add_source(candidate, "wikidata", title, url, snippet, verified=True)

        # OSMに直接リンクがない場合は、high優先度の候補だけWikipedia公式APIで
        # 完全一致に近いタイトルを探す。曖昧な検索結果は根拠に採用しない。
        if candidate.topic_priority == "high" and not wikipedia and not wikidata and self.external_lookups < self.max_external_lookups:
            search_result = self._search_wikipedia(candidate.name)
            if search_result:
                title = search_result
                fetched = self._fetch_wikipedia("ja", title)
                if fetched and (_normalise(title) == _normalise(candidate.name) or _normalise(candidate.name) in _normalise(title)):
                    url, snippet = fetched
                    _add_source(candidate, "wikipedia", f"Wikipedia（{title}）", url, snippet, verified=True)

    @staticmethod
    def _split_wikipedia(value: str) -> tuple[str, str]:
        if ":" in value:
            language, title = value.split(":", 1)
            return language or "ja", title
        return "ja", value

    def _fetch_json(self, namespace: str, key: dict[str, Any], url: str, params: dict[str, Any] | None = None) -> Any:
        def fetch() -> Any:
            self.external_lookups += 1
            response = self.session.get(
                url,
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, (dict, list)):
                raise ValueError("JSONオブジェクトまたは配列ではありません")
            return payload

        payload, _ = self.cache.get_or_fetch(namespace, key, fetch)
        return payload

    def _fetch_wikipedia(self, language: str, title: str) -> tuple[str, str] | None:
        if not title:
            return None
        url = WIKIPEDIA_API.format(language=language)
        payload = self._fetch_json(
            "wikipedia",
            {"language": language, "title": title},
            url,
            {
                "action": "query",
                "format": "json",
                "formatversion": "2",
                "prop": "extracts|info",
                "exintro": "1",
                "explaintext": "1",
                "inprop": "url",
                "titles": title,
            },
        )
        pages = payload.get("query", {}).get("pages", [])
        if not isinstance(pages, list) or not pages or pages[0].get("missing"):
            return None
        page = pages[0]
        snippet = str(page.get("extract") or "").strip()
        full_url = str(page.get("fullurl") or f"https://{language}.wikipedia.org/wiki/{quote_plus(title)}")
        return (full_url, snippet[:500]) if snippet else None

    def _fetch_wikidata(self, entity: str) -> tuple[str, str, str] | None:
        if not entity.startswith("Q"):
            return None
        url = WIKIDATA_API.format(entity=entity)
        payload = self._fetch_json("wikidata", {"entity": entity}, url)
        entities = payload.get("entities", {})
        item = entities.get(entity, {}) if isinstance(entities, dict) else {}
        labels = item.get("labels", {}) if isinstance(item, dict) else {}
        descriptions = item.get("descriptions", {}) if isinstance(item, dict) else {}
        label = labels.get("ja", labels.get("en", {})).get("value", entity) if isinstance(labels, dict) else entity
        description = descriptions.get("ja", descriptions.get("en", {})).get("value", "") if isinstance(descriptions, dict) else ""
        snippet = f"{label}。{description}".strip("。")
        return (f"https://www.wikidata.org/wiki/{entity}", f"Wikidata（{label}）", snippet[:500]) if snippet else None

    def _search_wikipedia(self, name: str) -> str | None:
        url = WIKIPEDIA_API.format(language="ja")
        payload = self._fetch_json(
            "wikipedia_search",
            {"language": "ja", "search": name},
            url,
            {"action": "opensearch", "format": "json", "search": name, "limit": 3, "namespace": 0},
        )
        titles = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
        if isinstance(titles, list) and titles:
            return str(titles[0])
        return None

    @staticmethod
    def _finalize_verification(candidate: Candidate) -> None:
        if any(record.get("verified") for record in candidate.source_records):
            candidate.verification_status = "verified"
        elif (
            candidate.tags.get("historic")
            or candidate.tags.get("heritage")
        ) and (candidate.tags.get("description") or candidate.tags.get("old_name")):
            candidate.verification_status = "partially_verified"
        else:
            candidate.verification_status = "unverified"
        labels = {
            "verified": "確認済み",
            "partially_verified": "複数情報から推定",
            "unverified": "仮説・推測",
        }
        candidate.confidence = labels[candidate.verification_status]
