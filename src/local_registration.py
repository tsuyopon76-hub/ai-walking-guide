"""ユーザーが見つけた地域ネタをSQLiteへ保存・再利用する。"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from .geo import haversine_distance_m, validate_coordinates
from .models import Candidate, Location


CONFIDENCE_TO_STATUS = {
    "確認済み": "verified",
    "複数情報から推定": "partially_verified",
    "仮説・推測": "unverified",
}


def _ensure_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS local_places (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            name TEXT NOT NULL,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL,
            category TEXT NOT NULL,
            explanation TEXT NOT NULL,
            field_checks TEXT NOT NULL,
            source_url TEXT NOT NULL,
            confidence TEXT NOT NULL,
            photo_path TEXT NOT NULL,
            memo TEXT NOT NULL
        )
        """
    )


def save_local_place(
    db_path: str | Path,
    *,
    name: str,
    latitude: float,
    longitude: float,
    category: str,
    explanation: str,
    field_checks: str,
    source_url: str,
    confidence: str,
    photo_path: str = "",
    memo: str = "",
) -> None:
    name = name.strip()
    category = category.strip()
    explanation = explanation.strip()
    field_checks = field_checks.strip()
    if not name or not category or not explanation:
        raise ValueError("名称、カテゴリー、説明は必須です。")
    validate_coordinates(float(latitude), float(longitude))
    if confidence not in CONFIDENCE_TO_STATUS:
        raise ValueError("確度の値が不正です。")
    if source_url.strip():
        parsed = urlparse(source_url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("出典URLはhttpまたはhttpsで入力してください。")
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        _ensure_table(connection)
        connection.execute(
            """
            INSERT INTO local_places (
                created_at, name, latitude, longitude, category, explanation,
                field_checks, source_url, confidence, photo_path, memo
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                datetime.now().astimezone().isoformat(timespec="seconds"),
                name,
                float(latitude),
                float(longitude),
                category,
                explanation,
                field_checks,
                source_url.strip(),
                confidence,
                photo_path.strip(),
                memo.strip(),
            ),
        )


def load_local_places(db_path: str | Path, origin: Location, radius_m: int) -> list[Candidate]:
    path = Path(db_path)
    if not path.exists():
        return []
    candidates: list[Candidate] = []
    with sqlite3.connect(path) as connection:
        _ensure_table(connection)
        rows = connection.execute(
            "SELECT id, name, latitude, longitude, category, explanation, field_checks, source_url, confidence, photo_path, memo FROM local_places"
        ).fetchall()
    for row in rows:
        record_id, name, latitude, longitude, category, explanation, field_checks, source_url, confidence, photo_path, memo = row
        distance_m = haversine_distance_m(origin.latitude, origin.longitude, float(latitude), float(longitude))
        if distance_m > radius_m * 1.25:
            continue
        status = CONFIDENCE_TO_STATUS.get(str(confidence), "unverified")
        source_records = [
            {
                "source_type": "user_local",
                "source_title": "ユーザー登録",
                "source_url": source_url,
                "source_snippet": explanation[:500],
                "verified": status == "verified" and bool(source_url),
            }
        ]
        tags = {
            "local_record_type": "user_place",
            "user_place_id": str(record_id),
            "photo_path": str(photo_path or ""),
            "memo": str(memo or ""),
        }
        candidates.append(
            Candidate(
                candidate_id=f"user:{record_id}",
                name=str(name),
                latitude=float(latitude),
                longitude=float(longitude),
                category=str(category),
                tags=tags,
                source_urls=[source_url] if source_url else [],
                distance_m=distance_m,
                source_type="user_local",
                source_title="ユーザー登録",
                source_url=str(source_url or ""),
                source_snippet=str(explanation),
                verification_status=status,
                factual_claims=[str(explanation)],
                source_records=source_records,
                topic_priority="high" if status == "verified" else "medium",
                topic_signals=["ユーザー登録", "現地メモ"],
                visible_clues=[str(field_checks)] if str(field_checks).strip() else [],
                theme_tags=[str(category)],
                local_source_ids=[f"user:{record_id}"],
                local_interest=True,
            )
        )
    return candidates
