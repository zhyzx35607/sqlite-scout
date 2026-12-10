"""分页执行只读 SQL，并管理查询导出与本机历史记录。"""
from __future__ import annotations

import base64
import csv
import json
import os
import re
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from ..db import SQLiteReader, execute_read_only_query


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
    ) -> int:
        """将完整查询结果流式写入 CSV 或 JSON，返回数据行数。"""
        output_format = format.casefold()
        if output_format not in {"csv", "json"}:
            raise ValueError("导出格式必须是 csv 或 json")
        path = Path(destination).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)

        cursor: sqlite3.Cursor | None = None
        temporary_path: Path | None = None
        try:
            cursor = execute_read_only_query(self.reader.connection, sql, parameters)
            columns = [str(description[0]) for description in (cursor.description or [])]
            if not columns:
                raise ValueError("该语句没有可导出的查询结果")

            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8-sig" if output_format == "csv" else "utf-8",
                newline="",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary_path = Path(handle.name)
                if output_format == "csv":
                    writer = csv.writer(handle)
                    writer.writerow(columns)
                    row_count = 0
                    while rows := cursor.fetchmany(500):
                        writer.writerows(rows)
                        row_count += len(rows)
                else:
                    handle.write('{"columns":')
                    json.dump(columns, handle, ensure_ascii=False)
                    handle.write(',"rows":[')
                    row_count = 0
                    first = True
                    while rows := cursor.fetchmany(500):
                        for row in rows:
                            if not first:
                                handle.write(",")
                            json.dump([_json_value(value) for value in row], handle, ensure_ascii=False)
                            first = False
                        row_count += len(rows)
                    handle.write("]}\n")

            os.replace(temporary_path, path)
            temporary_path = None
            return row_count
        except (ValueError, sqlite3.Error) as exc:
            raise _query_error(sql, exc) from exc
        finally:
            if cursor is not None:
                cursor.close()
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)


class QueryHistoryStore:
    """在用户数据目录的独立 SQLite 文件中保存已执行 SQL。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path).expanduser() if path is not None else default_history_path()

    def record(self, sql: str, database: str | Path) -> dict[str, Any]:
        statement = sql.strip()
        if not statement:
            raise ValueError("查询内容不能为空")
        database_path = str(Path(database).expanduser().resolve())
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO query_history (database_path, sql, created_at) VALUES (?, ?, ?)",
                (database_path, statement, created_at),
            )
            query_id = int(cursor.lastrowid)
        return {
            "id": query_id,
            "database": database_path,
            "sql": statement,
            "created_at": created_at,
        }

    def list(self, database: str | Path | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if limit < 1 or limit > 500:
            raise ValueError("历史记录数量必须在 1 到 500 之间")
        database_path = str(Path(database).expanduser().resolve()) if database is not None else None
        with self._connect() as connection:
            if database_path is None:
                rows = connection.execute(
                    "SELECT id, database_path, sql, created_at FROM query_history "
                    "ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT id, database_path, sql, created_at FROM query_history "
                    "WHERE database_path = ? ORDER BY id DESC LIMIT ?",
                    (database_path, limit),
                ).fetchall()
        return [
            {"id": int(row[0]), "database": str(row[1]), "sql": str(row[2]), "created_at": str(row[3])}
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
                "database_path TEXT NOT NULL, sql TEXT NOT NULL, created_at TEXT NOT NULL)"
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


def _json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"$type": "blob", "base64": base64.b64encode(value).decode("ascii")}
    return value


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
