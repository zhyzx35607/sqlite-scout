"""可复用的只读 SQLite 表浏览查询。"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path
from typing import Any, Sequence

from ..row_filter import _identifier, _selected_columns, _table_columns, _where_clause


def build_select_query(
    connection: sqlite3.Connection,
    table: str,
    filters: Sequence[dict[str, Any]] | None = None,
    columns: Sequence[str] | None = None,
    sort_by: str | None = None,
    descending: bool = False,
    page: int | None = None,
    page_size: int = 25,
    search: str | None = None,
) -> tuple[str, list[Any]]:
    """构造带字段条件和跨字段关键词搜索的查询。

    ``page=None`` 时返回完整筛选结果查询，可直接用于 CSV 导出。
    搜索按文本匹配所有表字段，字段条件与关键词条件之间取交集。
    """

    field_names = _table_columns(connection, table)
    selected = _selected_columns(field_names, columns)
    where_sql, params = _where_clause(field_names, filters or [])

    if search is not None and not isinstance(search, str):
        raise ValueError("关键词搜索内容必须是文本")
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        search_sql = " OR ".join(
            f"CAST({_identifier(field)} AS TEXT) LIKE ? ESCAPE '\\'"
            for field in field_names
        )
        where_sql = f"({where_sql}) AND ({search_sql})" if where_sql else f"({search_sql})"
        params.extend([f"%{escaped}%"] * len(field_names))

    sql = f"SELECT {', '.join(_identifier(name) for name in selected)} FROM {_identifier(table)}"
    if where_sql:
        sql += f" WHERE {where_sql}"
    if sort_by is not None:
        if sort_by not in field_names:
            raise ValueError(f"排序字段不存在：{sort_by}")
        direction = "DESC" if descending else "ASC"
        sql += f" ORDER BY {_identifier(sort_by)} {direction}"
    if page is not None:
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            raise ValueError("页码必须是大于等于 1 的整数")
        if (
            not isinstance(page_size, int)
            or isinstance(page_size, bool)
            or page_size < 1
            or page_size > 500
        ):
            raise ValueError("每页数量必须是 1 到 500 之间的整数")
        sql += " LIMIT ? OFFSET ?"
        params.extend((page_size, (page - 1) * page_size))
    return sql, params


def query_rows(
    connection: sqlite3.Connection,
    table: str,
    filters: Sequence[dict[str, Any]] | None = None,
    columns: Sequence[str] | None = None,
    sort_by: str | None = None,
    descending: bool = False,
    page: int = 1,
    page_size: int = 25,
    search: str | None = None,
) -> dict[str, Any]:
    """执行筛选、跨字段搜索和分页查询，并返回总数及实际 SQL。"""

    if not isinstance(page, int) or isinstance(page, bool) or page < 1:
        raise ValueError("页码必须是大于等于 1 的整数")
    if (
        not isinstance(page_size, int)
        or isinstance(page_size, bool)
        or page_size < 1
        or page_size > 500
    ):
        raise ValueError("每页数量必须是 1 到 500 之间的整数")

    count_sql, count_params = build_select_query(
        connection,
        table,
        filters=filters,
        columns=columns,
        search=search,
    )
    total = int(connection.execute(f"SELECT COUNT(*) FROM ({count_sql})", count_params).fetchone()[0])
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    sql, params = build_select_query(
        connection,
        table,
        filters,
        columns,
        sort_by,
        descending,
        page,
        page_size,
        search,
    )
    cursor = connection.execute(sql, params)
    return {
        "columns": [str(item[0]) for item in (cursor.description or [])],
        "rows": [list(row) for row in cursor.fetchall()],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "sql": sql,
        "params": params,
    }


def export_csv(
    connection: sqlite3.Connection,
    destination: str | Path,
    table: str,
    filters: Sequence[dict[str, Any]] | None = None,
    columns: Sequence[str] | None = None,
    sort_by: str | None = None,
    descending: bool = False,
    search: str | None = None,
) -> int:
    """分批导出完整筛选及搜索结果，返回导出的行数。"""

    sql, params = build_select_query(
        connection,
        table,
        filters,
        columns,
        sort_by,
        descending,
        search=search,
    )
    cursor = connection.execute(sql, params)
    result_columns = [str(column[0]) for column in (cursor.description or [])]
    path = Path(destination).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(result_columns)
        while rows := cursor.fetchmany(500):
            writer.writerows(
                [
                    [value.hex() if isinstance(value, bytes) else value for value in row]
                    for row in rows
                ]
            )
            count += len(rows)
    return count


__all__ = ["build_select_query", "export_csv", "query_rows"]
