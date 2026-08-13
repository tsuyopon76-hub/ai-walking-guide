"""OpenAI APIを任意で利用する小さなクライアント。

APIキーがない場合はこのモジュールから通信せず、呼び出し側がルールベースへ
フォールバックできるようにしている。
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import requests

from .models import Candidate


logger = logging.getLogger(__name__)

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_CHAT_ENDPOINT = "https://api.openai.com/v1/chat/completions"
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


class OpenAIServiceError(RuntimeError):
    """OpenAI API応答を利用できない場合のエラー。"""


@dataclass
class OpenAIService:
    api_key: str | None
    model: str = DEFAULT_MODEL
    endpoint: str = DEFAULT_CHAT_ENDPOINT
    timeout_seconds: float = 45.0
    session: requests.Session | None = None

    @classmethod
    def from_env(cls) -> "OpenAIService":
        return cls(
            api_key=os.getenv("OPENAI_API_KEY") or None,
            model=os.getenv("OPENAI_MODEL", DEFAULT_MODEL),
            endpoint=os.getenv("OPENAI_CHAT_ENDPOINT", DEFAULT_CHAT_ENDPOINT),
        )

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    def evaluate_candidates(self, candidates: list[Candidate], mode: str) -> dict[str, dict[str, object]]:
        """候補をStep 2の8軸で評価し、検証済みのJSONだけを返す。"""

        if not self.enabled:
            return {}
        if not candidates:
            return {}

        compact_candidates = [
            {
                "id": candidate.candidate_id,
                "name": candidate.name,
                "category": candidate.category,
                "distance_m": round(candidate.distance_m, 1),
                "topic_priority": candidate.topic_priority,
                "topic_signals": candidate.topic_signals,
                "verification_status": candidate.verification_status,
                "factual_claims": candidate.factual_claims[:2],
                "source_snippet": candidate.source_snippet[:300],
                "tags": {key: value for key, value in candidate.tags.items() if key in {
                    "historic", "heritage", "old_name", "wikipedia", "wikidata", "description",
                    "waterway", "natural", "railway", "man_made", "place", "amenity", "building",
                }},
            }
            for candidate in candidates
        ]
        system_prompt = (
            "あなたは日本の街歩きガイドの候補評価者です。入力にない歴史的事実を補わず、"
            "提示された事実・情報源・OSMタグだけを根拠に、各候補を0から5で評価してください。"
            "verification_statusを勝手にverifiedへ変更せず、OSMの名称と位置情報だけから歴史を推測しないでください。"
            "JSON以外の文字を返さず、items配列を返してください。reasonは日本語で短く、"
            "推測を事実として書かないでください。"
        )
        user_payload = {
            "mode": mode,
            "criteria": list(QUALITY_COMPONENTS),
            "candidates": compact_candidates,
            "output_schema": {
                "items": [
                    {
                        "id": "candidate id",
                        "historical_specificity": 0,
                        "terrain_specificity": 0,
                        "place_name_relevance": 0,
                        "traceability": 0,
                        "source_reliability": 0,
                        "distance": 0,
                        "novelty": 0,
                        "explainable_in_30_seconds": 0,
                        "reason": "根拠を短く",
                    }
                ]
            },
        }
        content = self._chat(system_prompt, json.dumps(user_payload, ensure_ascii=False))
        parsed = self._parse_json_object(content)
        return self._validate_scores(parsed, {candidate.candidate_id for candidate in candidates})

    def _chat(self, system_prompt: str, user_prompt: str) -> str:
        client = self.session or requests.Session()
        try:
            response = client.post(
                self.endpoint,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model,
                    "temperature": 0.1,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.Timeout as exc:
            raise OpenAIServiceError("OpenAI APIが時間内に応答しませんでした。ルールベース評価へ切り替えます。") from exc
        except requests.RequestException as exc:
            raise OpenAIServiceError("OpenAI APIに接続できませんでした。APIキーやネット接続を確認してください。") from exc
        except ValueError as exc:
            raise OpenAIServiceError("OpenAI APIからJSONではない応答が返りました。") from exc

        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise OpenAIServiceError("OpenAI APIの応答に評価本文がありませんでした。") from exc
        if not isinstance(content, str) or not content.strip():
            raise OpenAIServiceError("OpenAI APIの評価本文が空でした。")
        return content

    @staticmethod
    def _parse_json_object(content: str) -> dict[str, Any]:
        cleaned = content.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise OpenAIServiceError("OpenAI APIの評価結果をJSONとして解析できませんでした。") from exc
        if not isinstance(parsed, dict):
            raise OpenAIServiceError("OpenAI APIの評価結果がオブジェクトではありませんでした。")
        return parsed

    @staticmethod
    def _validate_scores(payload: dict[str, Any], allowed_ids: set[str]) -> dict[str, dict[str, object]]:
        items = payload.get("items")
        if not isinstance(items, list):
            raise OpenAIServiceError("OpenAI APIの評価結果にitems配列がありませんでした。")
        result: dict[str, dict[str, object]] = {}
        for item in items:
            if not isinstance(item, dict) or str(item.get("id")) not in allowed_ids:
                continue
            candidate_id = str(item["id"])
            scores: dict[str, object] = {}
            for key in QUALITY_COMPONENTS:
                value = item.get(key)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    scores[key] = max(0.0, min(5.0, float(value)))
            reason = item.get("reason")
            if isinstance(reason, str):
                scores["reason"] = reason[:300]
            if scores:
                result[candidate_id] = scores
        if not result:
            raise OpenAIServiceError("OpenAI APIの評価結果に利用できる候補がありませんでした。")
        return result
