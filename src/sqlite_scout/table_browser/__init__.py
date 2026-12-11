"""浏览 SQLite 表格数据并执行分页、排序和字段筛选。"""

from __future__ import annotations

import base64
import sqlite3
from typing import Any, Sequence

from ..related_records import record_key_fields


def list_tables(connection: sqlite3.Connection) -> list[dict[str, str]]:
    """返回数据库中的用户表和视图。"""

    rows = connection.execute(
        """
        SELECT name, type
        FROM sqlite_master
        WHERE type IN ('table', 'view') AND name NOT GLOB 'sqlite_*'
        ORDER BY name COLLATE NOCASE
        """
    ).fetchall()
    return [{"name": str(row[0]), "type": str(row[1])} for row in rows]


def browse_table(
    connection: sqlite3.Connection,
    table: str,
    page: int = 1,
    page_size: int = 25,
    sort_by: str | None = None,
    descending: bool = False,
    search: str = "",
    filters: Sequence[dict[str, Any]] | None = None,
    columns: Sequence[str] | None = None,
) -> dict[str, Any]:
    """返回表格页及其字段筛选、关键词搜索后的总行数。"""

    if not isinstance(page, int) or isinstance(page, bool):
        raise ValueError("页码必须是整数")
    if not isinstance(page_size, int) or isinstance(page_size, bool):
        raise ValueError("每页数量必须是整数")
    page = max(1, page)
    page_size = min(100, max(1, page_size))

    _object_type, schema, all_columns, primary_key, rowid = _table_schema(connection, table)
    selected_columns = _selected_columns(all_columns, columns)
    where_sql, parameters = _where_clause(all_columns, filters or [])
    where_sql, parameters = _add_search(where_sql, parameters, all_columns, search)
    ordering = _ordering(all_columns, primary_key, rowid, sort_by, descending)

    quoted_table = _identifier(table)
    count_sql = f"SELECT COUNT(*) FROM {quoted_table}"
    if where_sql:
        count_sql += f" WHERE {where_sql}"
    total = int(connection.execute(count_sql, parameters).fetchone()[0])
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)

    extra_key_columns = [column for column in primary_key if column not in selected_columns]
    query_columns = [*selected_columns, *extra_key_columns]
    rowid_prefix = f"{_identifier(rowid)}, " if rowid else ""
    sql = f"SELECT {rowid_prefix}{', '.join(_identifier(column) for column in query_columns)} FROM {quoted_table}"
    if where_sql:
        sql += f" WHERE {where_sql}"
    if ordering:
        sql += " ORDER BY " + ", ".join(ordering)
    sql += " LIMIT ? OFFSET ?"
    raw_rows = connection.execute(
        sql,
        [*parameters, page_size, (page - 1) * page_size],
    ).fetchall()

    value_offset = 1 if rowid else 0
    rows = [row[value_offset : value_offset + len(selected_columns)] for row in raw_rows]
    if rowid:
        record_keys = [{"__rowid__": _json_value(row[0])} for row in raw_rows]
    else:
        key_indexes = {
            column: selected_columns.index(column) if column in selected_columns
            else len(selected_columns) + extra_key_columns.index(column)
            for column in primary_key
        }
        record_keys = [
            {
                column: _json_value(row[value_offset + key_indexes[column]])
                for column in primary_key
            } if primary_key else None
            for row in raw_rows
        ]

    return {
        "table": table,
        "fields": [
            {
                "name": str(column[1]),
                "type": str(column[2] or "（未声明）"),
                "notnull": bool(column[3]),
                "pk": bool(column[5]),
            }
            for column in schema
        ],
        "primary_key": primary_key,
        "record_keys": record_keys,
        "columns": selected_columns,
        "rows": [[_json_value(value) for value in row] for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": pages,
    }


def build_browse_query(
    connection: sqlite3.Connection,
    table: str,
    sort_by: str | None = None,
    descending: bool = False,
    search: str = "",
    filters: Sequence[dict[str, Any]] | None = None,
    columns: Sequence[str] | None = None,
) -> tuple[str, list[Any], list[str]]:
    """构造完整筛选结果查询，供 CSV 分批导出使用。"""

    _object_type, _schema, all_columns, primary_key, rowid = _table_schema(connection, table)
    selected_columns = _selected_columns(all_columns, columns)
    where_sql, parameters = _where_clause(all_columns, filters or [])
    where_sql, parameters = _add_search(where_sql, parameters, all_columns, search)
    ordering = _ordering(all_columns, primary_key, rowid, sort_by, descending)

    sql = f"SELECT {', '.join(_identifier(column) for column in selected_columns)} FROM {_identifier(table)}"
    if where_sql:
        sql += f" WHERE {where_sql}"
    if ordering:
        sql += " ORDER BY " + ", ".join(ordering)
    return sql, parameters, selected_columns


def _table_schema(
    connection: sqlite3.Connection, table: str
) -> tuple[str, list[sqlite3.Row | tuple[Any, ...]], list[str], list[str], str | None]:
    object_row = connection.execute(
        """
        SELECT type FROM sqlite_master
        WHERE type IN ('table', 'view') AND name = ? AND name NOT GLOB 'sqlite_*'
        """,
        (table,),
    ).fetchone()
    if object_row is None:
        raise KeyError(f"找不到表：{table}")
    object_type = str(object_row[0])
    schema = connection.execute(f"PRAGMA table_xinfo({_identifier(table)})").fetchall()
    schema = [column for column in schema if int(column[6]) != 1]
    columns = [str(column[1]) for column in schema]
    if not columns:
        raise ValueError(f"表没有可浏览的字段：{table}")
    primary_key, rowid = record_key_fields(connection, table) if object_type == "table" else ([], None)
    return object_type, schema, columns, primary_key, rowid


def _selected_columns(
    field_names: Sequence[str], columns: Sequence[str] | None
) -> list[str]:
    if columns is None:
        return list(field_names)
    selected = list(columns)
    if not selected:
        raise ValueError("请至少选择一个展示字段")
    unknown = [column for column in selected if column not in field_names]
    if unknown:
        raise ValueError(f"展示字段不存在：{unknown[0]}")
    if len(set(selected)) != len(selected):
        raise ValueError("展示字段不能重复")
    return selected


def _add_search(
    where_sql: str, parameters: list[Any], columns: Sequence[str], search: str
) -> tuple[str, list[Any]]:
    keyword = search.strip() if isinstance(search, str) else str(search or "")
    if not keyword:
        return where_sql, parameters
    pattern = f"%{_escape_like(keyword)}%"
    search_expression = " OR ".join(
        f"CAST({_identifier(column)} AS TEXT) LIKE ? ESCAPE '\\' COLLATE NOCASE"
        for column in columns
    )
    where_sql = f"({where_sql}) AND ({search_expression})" if where_sql else f"({search_expression})"
    return where_sql, [*parameters, *([pattern] * len(columns))]


def _ordering(
    columns: Sequence[str],
    primary_key: Sequence[str],
    rowid: str | None,
    sort_by: str | None,
    descending: bool,
) -> list[str]:
    if sort_by is not None and sort_by not in columns:
        raise ValueError(f"排序字段不存在：{sort_by}")
    ordering = []
    if sort_by is not None:
        ordering.append(f"{_identifier(sort_by)} {'DESC' if descending else 'ASC'}")
    if rowid:
        ordering.append(_identifier(rowid))
    else:
        ordering.extend(_identifier(column) for column in primary_key if column != sort_by)
    return ordering


def _where_clause(
    columns: Sequence[str], filters: Sequence[dict[str, Any]]
) -> tuple[str, list[Any]]:
    expressions: list[str] = []
    parameters: list[Any] = []
    for condition in filters:
        if not isinstance(condition, dict):
            raise ValueError("筛选条件格式错误")
        field = condition.get("field")
        operation = condition.get("op")
        if not isinstance(field, str) or field not in columns:
            raise ValueError(f"筛选字段不存在：{field}")
        quoted = _identifier(field)
        if operation == "eq":
            if "value" not in condition or condition["value"] is None:
                raise ValueError(f"字段“{field}”的筛选值不能为空")
            expressions.append(f"{quoted} = ?")
            parameters.append(condition["value"])
        elif operation == "contains":
            if "value" not in condition or condition["value"] is None:
                raise ValueError(f"字段“{field}”的筛选值不能为空")
            value = str(condition["value"])
            expressions.append(f"CAST({quoted} AS TEXT) LIKE ? ESCAPE '\\' COLLATE NOCASE")
            parameters.append(f"%{_escape_like(value)}%")
        elif operation == "is_null":
            expressions.append(f"{quoted} IS NULL")
        elif operation == "not_null":
            expressions.append(f"{quoted} IS NOT NULL")
        elif operation in {"range", "date_range"}:
            minimum = condition.get("min")
            maximum = condition.get("max")
            if minimum is None and maximum is None:
                raise ValueError(f"字段“{field}”的范围条件至少需要一个边界")
            if minimum is not None:
                expressions.append(f"{quoted} >= ?")
                parameters.append(minimum)
            if maximum is not None:
                expressions.append(f"{quoted} <= ?")
                parameters.append(maximum)
        else:
            raise ValueError(f"不支持的筛选方式：{operation}")
    return " AND ".join(expressions), parameters


def _identifier(value: str) -> str:
    if not value or "\x00" in value:
        raise ValueError("无效的标识符")
    return '"' + value.replace('"', '""') + '"'


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return {"base64": base64.b64encode(value).decode("ascii")}
    return str(value)


def csv_value(value: Any) -> Any:
    """避免电子表格把以公式符号开头的文本解释为公式。"""

    if isinstance(value, str) and value.lstrip()[:1] in {"=", "+", "-", "@"}:
        return "'" + value
    return value


__all__ = ["browse_table", "build_browse_query", "csv_value", "list_tables"]
