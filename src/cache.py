"""外部APIレスポンスをJSONで保存する簡易キャッシュ。"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any, Callable


logger = logging.getLogger(__name__)


class JsonCache:
    """キーをJSON化してハッシュ名にするTTL付きファイルキャッシュ。"""

    def __init__(self, root: Path, ttl_seconds: int = 7 * 24 * 60 * 60) -> None:
        self.root = Path(root)
        self.ttl_seconds = ttl_seconds

    def _path(self, namespace: str, key_data: Any) -> Path:
        serialized = json.dumps(key_data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        directory = self.root / namespace
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"{digest}.json"

    def read(self, namespace: str, key_data: Any) -> Any | None:
        path = self._path(namespace, key_data)
        try:
            if not path.exists():
                return None
            if self.ttl_seconds >= 0 and time.time() - path.stat().st_mtime > self.ttl_seconds:
                return None
            with path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("キャッシュ読み込みをスキップしました: %s (%s)", path, exc)
            return None

    def write(self, namespace: str, key_data: Any, value: Any) -> Path:
        path = self._path(namespace, key_data)
        temporary_path = path.with_suffix(".tmp")
        try:
            with temporary_path.open("w", encoding="utf-8", newline="\n") as handle:
                json.dump(value, handle, ensure_ascii=False, indent=2)
            temporary_path.replace(path)
        except OSError:
            logger.exception("キャッシュ保存に失敗しました: %s", path)
            raise
        return path

    def get_or_fetch(
        self,
        namespace: str,
        key_data: Any,
        fetcher: Callable[[], Any],
    ) -> tuple[Any, bool]:
        cached = self.read(namespace, key_data)
        if cached is not None:
            return cached, True
        value = fetcher()
        self.write(namespace, key_data, value)
        return value, False

