"""分页执行只读 SQL，并管理查询导出与本机历史记录。"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from ..db import SQLiteReader, execute_read_only_query
from ..query_export import export_query, preview_query


@dataclass
class QueryPage:
    """一次查询的分页结果。行按列顺序保存，可兼容重名字段。"""

    columns: list[str]
    rows: list[list[Any]]
    page: int
    page_size: int
    has_more: bool
    elapsed_ms: float


class QueryError(ValueError):
    """包含 SQLite 可提供的 SQL 行列位置的查询错误。"""

    def __init__(self, message: str, *, line: int | None = None, column: int | None = None):
        super().__init__(message)
        self.line = line
        self.column = column

    @property
    def location(self) -> dict[str, int] | None:
        if self.line is None or self.column is None:
            return None
        return {"line": self.line, "column": self.column}


class QueryRunner:
    """在现有只读数据库连接上执行查询并按需读取一页结果。"""

    def __init__(self, reader: SQLiteReader):
        self.reader = reader

    def run(
        self,
        sql: str,
        *,
        page: int = 1,
        page_size: int = 50,
        parameters: Mapping[str, Any] | None = None,
    ) -> QueryPage:
        if page < 1:
            raise ValueError("页码必须大于等于 1")
        if page_size < 1 or page_size > 1000:
            raise ValueError("每页数量必须在 1 到 1000 之间")

        started = time.perf_counter()
        cursor: sqlite3.Cursor | None = None
        try:
            cursor = execute_read_only_query(self.reader.connection, sql, parameters)
            remaining = (page - 1) * page_size
            while remaining:
                skipped = cursor.fetchmany(min(remaining, 1000))
                if not skipped:
                    break
                remaining -= len(skipped)
            fetched = cursor.fetchmany(page_size + 1)
            has_more = len(fetched) > page_size
            rows = [list(row) for row in fetched[:page_size]]
            columns = [str(description[0]) for description in (cursor.description or [])]
        except (ValueError, sqlite3.Error) as exc:
            raise _query_error(sql, exc) from exc
        finally:
            if cursor is not None:
                cursor.close()

        elapsed_ms = (time.perf_counter() - started) * 1000
        return QueryPage(columns, rows, page, page_size, has_more, round(elapsed_ms, 3))

    def export(
        self,
        sql: str,
        destination: str | Path,
        *,
        format: str,
        parameters: Mapping[str, Any] | None = None,
        title: str = "查询结果",
        selected_columns: Sequence[int] | None = None,
        include_header: bool = True,
    ) -> int:
        """将完整查询结果流式写入文件，返回数据行数；include_header 仅控制 CSV 表头。"""
        try:
            return export_query(
                self.reader, sql, destination, format=format, parameters=parameters,
                title=title, selected_columns=selected_columns, include_header=include_header,
            )
        except (ValueError, sqlite3.Error) as exc:
            raise _query_error(sql, exc) from exc

    def export_preview(
        self,
        sql: str,
        *,
        parameters: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """返回完整结果的列名与行数，供写入文件前展示。"""
        try:
            return preview_query(self.reader, sql, parameters=parameters)
        except (ValueError, sqlite3.Error) as exc:
            raise _query_error(sql, exc) from exc


class QueryHistoryStore:
    """在用户数据目录的独立 SQLite 文件中保存已执行 SQL。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path).expanduser() if path is not None else default_history_path()

    def record(
        self,
        sql: str,
        database: str | Path,
        parameters: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        statement = sql.strip()
        if not statement:
            raise ValueError("查询内容不能为空")
        if parameters is None:
            parameter_values: dict[str, Any] = {}
        elif isinstance(parameters, Mapping) and all(
            isinstance(name, str) for name in parameters
        ):
            parameter_values = dict(parameters)
        else:
            raise ValueError("查询参数必须是名称和值组成的对象")
        serialized_parameters = json.dumps(parameter_values, ensure_ascii=False)
        database_path = str(Path(database).expanduser().resolve())
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO query_history (database_path, sql, parameters, created_at) "
                "VALUES (?, ?, ?, ?)",
                (database_path, statement, serialized_parameters, created_at),
            )
            query_id = int(cursor.lastrowid)
        return {
            "id": query_id,
            "database": database_path,
            "sql": statement,
            "parameters": parameter_values,
            "created_at": created_at,
        }

    def list(self, database: str | Path | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if limit < 1 or limit > 500:
            raise ValueError("历史记录数量必须在 1 到 500 之间")
        database_path = str(Path(database).expanduser().resolve()) if database is not None else None
        with self._connect() as connection:
            if database_path is None:
                rows = connection.execute(
                    "SELECT id, database_path, sql, parameters, created_at FROM query_history "
                    "ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT id, database_path, sql, parameters, created_at FROM query_history "
                    "WHERE database_path = ? ORDER BY id DESC LIMIT ?",
                    (database_path, limit),
                ).fetchall()
        return [
            {
                "id": int(row[0]),
                "database": str(row[1]),
                "sql": str(row[2]),
                "parameters": json.loads(row[3]),
                "created_at": str(row[4]),
            }
            for row in rows
        ]

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS query_history ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "database_path TEXT NOT NULL, sql TEXT NOT NULL, "
                "parameters TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL)"
            )
            columns = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(query_history)")
            }
            if "parameters" not in columns:
                connection.execute(
                    "ALTER TABLE query_history ADD COLUMN parameters TEXT NOT NULL DEFAULT '{}'"
                )
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


def default_history_path() -> Path:
    """返回 SQLite Scout 的本机查询历史文件路径。"""
    configured = os.environ.get("SQLITE_SCOUT_DATA_DIR")
    if configured:
        data_dir = Path(configured).expanduser()
    elif os.environ.get("XDG_DATA_HOME"):
        data_dir = Path(os.environ["XDG_DATA_HOME"]).expanduser() / "sqlite-scout"
    else:
        data_dir = Path.home() / ".local" / "share" / "sqlite-scout"
    return data_dir / "query-history.sqlite3"


def _query_error(sql: str, error: Exception) -> QueryError:
    offset = getattr(error, "sqlite_error_offset", None)
    if isinstance(offset, int) and offset >= 0:
        trimmed = sql.lstrip()
        leading_whitespace = sql[: len(sql) - len(trimmed)]
        prefix = leading_whitespace + trimmed.encode("utf-8")[:offset].decode("utf-8", errors="ignore")
    else:
        near = re.search(r'near ["“](.+?)["”]:', str(error))
        if near is None:
            return QueryError(str(error))
        position = sql.casefold().rfind(near.group(1).casefold())
        if position < 0:
            return QueryError(str(error))
        prefix = sql[:position]
    normalized_prefix = prefix.replace("\r\n", "\n").replace("\r", "\n")
    line = normalized_prefix.count("\n") + 1
    column = len(normalized_prefix.rsplit("\n", 1)[-1]) + 1
    return QueryError(str(error), line=line, column=column)


def build_select(table: str, columns: Sequence[str] | None = None) -> str:
    """根据表名和可选字段名生成基础查询。"""
    table_name = _quote_identifier(table)
    projection = "*" if not columns else ", ".join(_quote_identifier(column) for column in columns)
    return f"SELECT {projection} FROM {table_name}"


def _quote_identifier(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("无效的表名或字段名")
    return '"' + value.replace('"', '""') + '"'


__all__ = [
    "QueryError",
    "QueryHistoryStore",
    "QueryPage",
    "QueryRunner",
    "build_select",
    "default_history_path",
]
