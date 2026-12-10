"""在 SQLite Scout 本机数据目录中保存命名表格视图。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterator
import uuid


def default_saved_views_path() -> Path:
    """返回 SQLite Scout 本机数据目录中的已保存视图文件路径。"""

    configured = os.environ.get("SQLITE_SCOUT_DATA_DIR")
    if configured:
        data_dir = Path(configured).expanduser()
    elif os.environ.get("XDG_DATA_HOME"):
        data_dir = Path(os.environ["XDG_DATA_HOME"]).expanduser() / "sqlite-scout"
    else:
        data_dir = Path.home() / ".local" / "share" / "sqlite-scout"
    return data_dir / "saved-views.sqlite3"


class SavedTableViewsStore:
    """在独立 SQLite 文件中保存命名视图，不修改被浏览的数据库。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path).expanduser() if path is not None else default_saved_views_path()

    def list(self, database: str | Path) -> list[dict[str, Any]]:
        database_path = _database_path(database)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, name, state, created_at, updated_at FROM saved_views "
                "WHERE database_path = ? ORDER BY name COLLATE NOCASE, id",
                (database_path,),
            ).fetchall()
        return [self._record(row) for row in rows]

    def get(self, database: str | Path, view_id: str) -> dict[str, Any] | None:
        database_path = _database_path(database)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, name, state, created_at, updated_at FROM saved_views "
                "WHERE database_path = ? AND id = ?",
                (database_path, view_id),
            ).fetchone()
        return self._record(row) if row else None

    def create(self, database: str | Path, name: str, state: dict[str, Any]) -> dict[str, Any]:
        database_path = _database_path(database)
        name = _validate_name(name)
        state_json = json.dumps(_validate_state(state), ensure_ascii=False, allow_nan=False)
        view_id = uuid.uuid4().hex
        timestamp = _now()
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO saved_views "
                    "(id, database_path, name, state, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (view_id, database_path, name, state_json, timestamp, timestamp),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"视图名称已存在：{name}") from exc
        record = self.get(database_path, view_id)
        assert record is not None
        return record

    def rename(self, database: str | Path, view_id: str, name: str) -> dict[str, Any] | None:
        database_path = _database_path(database)
        name = _validate_name(name)
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    "UPDATE saved_views SET name = ?, updated_at = ? "
                    "WHERE database_path = ? AND id = ?",
                    (name, _now(), database_path, view_id),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"视图名称已存在：{name}") from exc
        return self.get(database_path, view_id) if cursor.rowcount else None

    def delete(self, database: str | Path, view_id: str) -> bool:
        database_path = _database_path(database)
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM saved_views WHERE database_path = ? AND id = ?",
                (database_path, view_id),
            )
        return cursor.rowcount > 0

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute(
                "CREATE TABLE IF NOT EXISTS saved_views ("
                "id TEXT PRIMARY KEY, "
                "database_path TEXT NOT NULL, "
                "name TEXT NOT NULL COLLATE NOCASE, "
                "state TEXT NOT NULL, "
                "created_at TEXT NOT NULL, "
                "updated_at TEXT NOT NULL, "
                "UNIQUE(database_path, name))"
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
            "state": json.loads(str(row["state"])),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }


def _database_path(database: str | Path) -> str:
    if not isinstance(database, (str, Path)) or not str(database).strip():
        raise ValueError("数据库路径不能为空")
    if str(database) == ":memory:":
        raise ValueError("内存数据库不能保存视图")
    return str(Path(database).expanduser().resolve())


def _validate_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("视图名称不能为空")
    name = name.strip()
    if len(name) > 100 or "\x00" in name:
        raise ValueError("视图名称不能超过 100 个字符")
    return name


def _validate_state(state: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(state, dict):
        raise ValueError("视图状态格式错误")
    table = state.get("table")
    if not isinstance(table, str) or not table.strip():
        raise ValueError("视图必须指定数据表")
    filters = state.get("filters", [])
    if not isinstance(filters, list) or any(not isinstance(item, dict) for item in filters):
        raise ValueError("视图筛选条件格式错误")
    search = state.get("search", "")
    sort_by = state.get("sort_by")
    descending = state.get("descending", False)
    columns = state.get("columns")
    column_order = state.get("column_order")
    if not isinstance(search, str):
        raise ValueError("视图关键词必须是文本")
    if sort_by is not None and not isinstance(sort_by, str):
        raise ValueError("视图排序字段格式错误")
    if not isinstance(descending, bool):
        raise ValueError("视图排序方向格式错误")
    if columns is not None and (
        not isinstance(columns, list)
        or any(not isinstance(column, str) for column in columns)
        or len(columns) != len(set(columns))
    ):
        raise ValueError("视图展示字段格式错误")
    if column_order is not None and (
        not isinstance(column_order, list)
        or any(not isinstance(column, str) for column in column_order)
        or len(column_order) != len(set(column_order))
        or columns is not None and not set(columns).issubset(column_order)
    ):
        raise ValueError("视图字段顺序格式错误")
    return {
        "table": table.strip(),
        "filters": filters,
        "search": search,
        "sort_by": sort_by,
        "descending": descending,
        "columns": columns,
        "column_order": column_order,
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# 保留现有 Python 调用方使用的名称。
SavedViewsStore = SavedTableViewsStore

__all__ = [
    "SavedTableViewsStore",
    "SavedViewsStore",
    "default_saved_views_path",
]
