"""本机持久保存的具名只读 SQL 查询收藏。"""
from __future__ import annotations

import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def default_query_bookmarks_path() -> Path:
    """返回 SQLite Scout 本机数据目录中的查询收藏文件路径。"""

    configured = os.environ.get("SQLITE_SCOUT_DATA_DIR")
    if configured:
        data_dir = Path(configured).expanduser()
    elif os.environ.get("XDG_DATA_HOME"):
        data_dir = Path(os.environ["XDG_DATA_HOME"]).expanduser() / "sqlite-scout"
    else:
        data_dir = Path.home() / ".local" / "share" / "sqlite-scout"
    return data_dir / "query-bookmarks.sqlite3"


class QueryBookmarkStore:
    """在独立 SQLite 文件中保存 SQL 收藏，不修改被查看的数据库。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path).expanduser() if path is not None else default_query_bookmarks_path()

    def list(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, name, sql, note, created_at, updated_at "
                "FROM query_bookmarks ORDER BY name COLLATE NOCASE, id"
            ).fetchall()
        return [self._record(row) for row in rows]

    def get(self, bookmark_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, name, sql, note, created_at, updated_at "
                "FROM query_bookmarks WHERE id = ?",
                (bookmark_id,),
            ).fetchone()
        return self._record(row) if row else None

    def find(self, reference: str) -> dict[str, Any] | None:
        """按编号或名称查找收藏，重名的大小写变体需精确匹配。"""

        bookmark = self.get(reference)
        if bookmark is not None:
            return bookmark
        bookmarks = self.list()
        exact_match = next((item for item in bookmarks if item["name"] == reference), None)
        if exact_match is not None:
            return exact_match
        folded_reference = reference.casefold()
        matches = [item for item in bookmarks if item["name"].casefold() == folded_reference]
        return matches[0] if len(matches) == 1 else None

    def create(self, name: str, sql: str, note: str = "") -> dict[str, Any]:
        name, sql, note = _validate_fields(name, sql, note)
        bookmark_id = uuid.uuid4().hex
        timestamp = _now()
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO query_bookmarks "
                    "(id, name, sql, note, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (bookmark_id, name, sql, note, timestamp, timestamp),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"查询收藏名称已存在：{name}") from exc
        bookmark = self.get(bookmark_id)
        assert bookmark is not None
        return bookmark

    def update(
        self, bookmark_id: str, name: str, sql: str, note: str = ""
    ) -> dict[str, Any] | None:
        name, sql, note = _validate_fields(name, sql, note)
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    "UPDATE query_bookmarks SET name = ?, sql = ?, note = ?, updated_at = ? "
                    "WHERE id = ?",
                    (name, sql, note, _now(), bookmark_id),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"查询收藏名称已存在：{name}") from exc
        return self.get(bookmark_id) if cursor.rowcount else None

    def delete(self, bookmark_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM query_bookmarks WHERE id = ?", (bookmark_id,)
            )
        return cursor.rowcount > 0

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute(
                "CREATE TABLE IF NOT EXISTS query_bookmarks ("
                "id TEXT PRIMARY KEY, "
                "name TEXT NOT NULL COLLATE NOCASE UNIQUE, "
                "sql TEXT NOT NULL, "
                "note TEXT NOT NULL, "
                "created_at TEXT NOT NULL, "
                "updated_at TEXT NOT NULL)"
            )
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _record(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "sql": str(row["sql"]),
            "note": str(row["note"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }


def _validate_fields(name: str, sql: str, note: str) -> tuple[str, str, str]:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("查询名称不能为空")
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("SQL 查询不能为空")
    if not isinstance(note, str):
        raise ValueError("查询备注必须是文本")
    name = name.strip()
    sql = sql.strip()
    note = note.strip()
    if len(name) > 100:
        raise ValueError("查询名称不能超过 100 个字符")
    if "\x00" in name:
        raise ValueError("查询名称不能包含无效字符")
    if "\x00" in sql:
        raise ValueError("SQL 查询不能包含无效字符")
    if len(note) > 2000:
        raise ValueError("查询备注不能超过 2000 个字符")
    if "\x00" in note:
        raise ValueError("查询备注不能包含无效字符")
    return name, sql, note


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


__all__ = ["QueryBookmarkStore", "default_query_bookmarks_path"]
