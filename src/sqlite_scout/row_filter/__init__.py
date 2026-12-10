"""按字段条件筛选只读 SQLite 表。"""

from __future__ import annotations

import csv
from pathlib import Path
import sqlite3
from typing import Any, Sequence


_OPERATIONS = {"eq", "contains", "range", "date_range", "is_null", "not_null"}
_CHUNK_SIZE = 500


def build_select_query(
    connection: sqlite3.Connection,
    table: str,
    filters: Sequence[dict[str, Any]] | None = None,
    columns: Sequence[str] | None = None,
    sort_by: str | None = None,
    descending: bool = False,
    page: int | None = None,
    page_size: int = 25,
    search: str = "",
) -> tuple[str, list[Any]]:
    """构造字段筛选查询。

    ``page`` 为空时查询完整结果，适用于 CSV 导出。标识符只从目标表结构中
    选择并引用，筛选值始终使用 SQLite 参数绑定。
    """

    field_names = _table_columns(connection, table)
    selected = _selected_columns(field_names, columns)
    where_sql, params = _where_clause(field_names, filters or [], search)

    sql = f"SELECT {', '.join(_identifier(name) for name in selected)} FROM {_identifier(table)}"
    if where_sql:
        sql += f" WHERE {where_sql}"
    if sort_by is not None:
        if sort_by not in field_names:
            raise ValueError(f"排序字段不存在：{sort_by}")
        direction = "DESC" if descending else "ASC"
        sql += f" ORDER BY {_identifier(sort_by)} {direction}"
    if page is not None:
        if page < 1:
            raise ValueError("页码必须大于等于 1")
        if page_size < 1 or page_size > 500:
            raise ValueError("每页数量必须在 1 到 500 之间")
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
    search: str = "",
) -> dict[str, Any]:
    """执行筛选分页查询并返回结果、总数及实际查询 SQL 和参数。"""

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
    where_sql, where_params = _where_clause(_table_columns(connection, table), filters or [], search)
    count_sql = f"SELECT COUNT(*) FROM {_identifier(table)}"
    if where_sql:
        count_sql += f" WHERE {where_sql}"
    total = int(connection.execute(count_sql, where_params).fetchone()[0])
    pages = max(1, (total + page_size - 1) // page_size)

    # 对超出末页的请求回到最后一页，避免页码和空结果状态脱节。
    page = min(page, pages)
    # build_select_query 已验证分页参数；重建查询以确保 SQL 偏移匹配修正后的页码。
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
    result_columns = [str(item[0]) for item in (cursor.description or [])]
    rows = [list(row) for row in cursor.fetchall()]
    return {
        "columns": result_columns,
        "rows": rows,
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
    search: str = "",
) -> int:
    """将完整筛选结果分批写入 UTF-8 CSV，返回导出行数。"""

    sql, params = build_select_query(
        connection, table, filters, columns, sort_by, descending, search=search
    )
    cursor = connection.execute(sql, params)
    result_columns = [str(item[0]) for item in (cursor.description or [])]
    path = Path(destination).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(result_columns)
        while rows := cursor.fetchmany(_CHUNK_SIZE):
            writer.writerows([_csv_values(row) for row in rows])
            count += len(rows)
    return count


def _table_columns(connection: sqlite3.Connection, table: str) -> list[str]:
    if not table or "\x00" in table:
        raise ValueError("无效的表名")
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') "
        "AND name = ? AND name NOT GLOB 'sqlite_*'",
        (table,),
    ).fetchone()
    if exists is None:
        raise ValueError(f"找不到表：{table}")
    rows = connection.execute(f"PRAGMA table_info({_identifier(table)})").fetchall()
    names = [str(row[1]) for row in rows]
    if not names:
        raise ValueError(f"表没有可筛选的字段：{table}")
    return names


def _selected_columns(field_names: Sequence[str], columns: Sequence[str] | None) -> list[str]:
    if columns is None:
        return list(field_names)
    selected = list(columns)
    if not selected:
        raise ValueError("请至少选择一个展示字段")
    unknown = [name for name in selected if name not in field_names]
    if unknown:
        raise ValueError(f"展示字段不存在：{unknown[0]}")
    if len(set(selected)) != len(selected):
        raise ValueError("展示字段不能重复")
    return selected


def _where_clause(
    field_names: Sequence[str], filters: Sequence[dict[str, Any]], search: str = ""
) -> tuple[str, list[Any]]:
    expressions: list[str] = []
    params: list[Any] = []
    for condition in filters:
        if not isinstance(condition, dict):
            raise ValueError("筛选条件格式错误")
        field = condition.get("field")
        operation = condition.get("op")
        if not isinstance(field, str) or field not in field_names:
            raise ValueError(f"筛选字段不存在：{field}")
        if not isinstance(operation, str) or operation not in _OPERATIONS:
            raise ValueError(f"不支持的筛选方式：{operation}")
        quoted = _identifier(field)

        if operation == "eq":
            value = _required_value(condition, "value", field)
            expressions.append(f"{quoted} = ?")
            params.append(value)
        elif operation == "contains":
            value = _required_value(condition, "value", field)
            if not isinstance(value, str):
                value = str(value)
            escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            expressions.append(f"{quoted} LIKE ? ESCAPE '\\'")
            params.append(f"%{escaped}%")
        elif operation in {"range", "date_range"}:
            minimum = condition.get("min")
            maximum = condition.get("max")
            if minimum is None and maximum is None:
                raise ValueError(f"字段“{field}”的范围条件至少需要一个边界")
            if minimum is not None:
                expressions.append(f"{quoted} >= ?")
                params.append(minimum)
            if maximum is not None:
                expressions.append(f"{quoted} <= ?")
                params.append(maximum)
        elif operation == "is_null":
            expressions.append(f"{quoted} IS NULL")
        else:
            expressions.append(f"{quoted} IS NOT NULL")
    if not isinstance(search, str):
        raise ValueError("关键词搜索内容必须是文本")
    keyword = search.strip()
    if keyword:
        escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        search_columns = " OR ".join(
            f"CAST({_identifier(name)} AS TEXT) LIKE ? ESCAPE '\\' COLLATE NOCASE"
            for name in field_names
        )
        expressions.append(f"({search_columns})")
        params.extend([f"%{escaped}%"] * len(field_names))
    return " AND ".join(expressions), params


def _required_value(condition: dict[str, Any], key: str, field: str) -> Any:
    if key not in condition or condition[key] is None:
        raise ValueError(f"字段“{field}”的筛选值不能为空")
    return condition[key]


def _identifier(value: str) -> str:
    if not value or "\x00" in value:
        raise ValueError("无效的字段名")
    return '"' + value.replace('"', '""') + '"'


def _csv_values(row: Sequence[Any]) -> list[Any]:
    return [value.hex() if isinstance(value, bytes) else value for value in row]


__all__ = ["build_select_query", "export_csv", "query_rows"]
