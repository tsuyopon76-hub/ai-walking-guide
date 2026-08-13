"""街歩き候補へのユーザー評価をSQLiteへ保存する。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from .models import Candidate, GuideResult


def save_feedback(
    db_path: str | Path,
    result: GuideResult,
    candidate: Candidate,
    rating: str,
) -> None:
    """候補評価を1行保存する。"""

    allowed = {"面白い", "普通", "つまらない", "情報が怪しい"}
    if rating not in allowed:
        raise ValueError(f"未知の評価です: {rating}")
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS candidate_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                search_query TEXT NOT NULL,
                location_name TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                candidate_id TEXT NOT NULL,
                candidate_name TEXT NOT NULL,
                category TEXT NOT NULL,
                rating TEXT NOT NULL,
                mode TEXT NOT NULL,
                radius_m INTEGER NOT NULL,
                source_urls_json TEXT NOT NULL,
                guide_text TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO candidate_feedback (
                created_at, search_query, location_name, latitude, longitude,
                candidate_id, candidate_name, category, rating, mode, radius_m,
                source_urls_json, guide_text
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                datetime.now().astimezone().isoformat(timespec="seconds"),
                result.input_query,
                result.location.display_name,
                result.location.latitude,
                result.location.longitude,
                candidate.candidate_id,
                candidate.name,
                candidate.category,
                rating,
                result.mode,
                result.radius_m,
                json.dumps(candidate.source_urls, ensure_ascii=False),
                candidate.description,
            ),
        )

