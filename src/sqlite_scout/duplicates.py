"""按业务字段查找重复组，并保留完整原始行及可靠定位信息。"""

from __future__ import annotations

import sqlite3
from typing import Any

from .duplicate_values import (
    _columns,
    _primary_key_columns,
    _quote,
    _relation_type,
    _resolve_column,
    _resolve_relation,
    _validate_identifier,
)


def find_duplicates(
    connection: sqlite3.Connection,
    table: str,
    fields: list[str] | tuple[str, ...],
) -> dict[str, Any]:
    """使用字段声明的 SQLite 比较规则返回重复组及全部原始行。

    ``NULL`` 按 SQLite 的原生分组规则参与比较。文本值保留原样，字段
    声明的 ``NOCASE``、``RTRIM`` 或其他排序规则同时用于分组和取回行。
    读取使用同一条查询，因此每组计数和完整行来自同一份读取快照。
    """

    _validate_identifier(table, "表名")
    if not isinstance(fields, (list, tuple)) or not fields:
        raise ValueError("至少需要一个分组字段")
    for field in fields:
        _validate_identifier(field, "字段名")

    actual_table = _resolve_relation(connection, table)
    columns = _columns(connection, actual_table)
    actual_fields = [_resolve_column(field, columns) for field in fields]
    if len(set(actual_fields)) != len(actual_fields):
        raise ValueError("分组字段不能重复")

    relation_type = _relation_type(connection, actual_table)
    primary_key_columns = (
        _primary_key_columns(connection, actual_table)
        if relation_type == "table"
        else []
    )
    rowid_column = (
        _rowid_column(connection, actual_table)
        if relation_type == "table"
        else None
    )

    quoted_table = _quote(actual_table)
    quoted_groups = _quote(f"{actual_table}__duplicate_groups")
    quoted_fields = [_quote(field) for field in actual_fields]
    group_columns = [f"key_{index}" for index in range(len(actual_fields))]
    group_select = [f"g.{_quote(column)}" for column in group_columns]
    predicates = " AND ".join(
        f"s.{field} IS {group_field}"
        for field, group_field in zip(quoted_fields, group_select)
    )
    source_select = "s.*"
    if rowid_column is not None:
        source_select += f", s.{_quote(rowid_column)}"

    order_columns = ["g.\"count\" DESC", *group_select]
    order_columns.extend(f"s.{_quote(column)}" for column in primary_key_columns)
    if rowid_column is not None:
        order_columns.append(f"s.{_quote(rowid_column)}")

    aggregate_columns = ", ".join(_quote(column) for column in [*group_columns, "count"])
    sql = (
        f"WITH {quoted_groups} ({aggregate_columns}) AS ("
        f"SELECT {', '.join(quoted_fields)}, COUNT(*) "
        f"FROM {quoted_table} "
        f"GROUP BY {', '.join(quoted_fields)} HAVING COUNT(*) > 1"
        f") SELECT {', '.join(group_select)}, g.\"count\", {source_select} "
        f"FROM {quoted_table} AS s "
        f"JOIN {quoted_groups} AS g ON {predicates} "
        f"ORDER BY {', '.join(order_columns)}"
    )

    duplicates: list[dict[str, Any]] = []
    group: dict[str, Any] | None = None
    previous_key: tuple[Any, ...] | None = None
    field_count = len(actual_fields)
    row_start = field_count + 1
    row_end = row_start + len(columns)
    for source_row in connection.execute(sql):
        key_values = tuple(source_row[:field_count])
        if group is None or key_values != previous_key:
            group = {
                "key": dict(zip(actual_fields, key_values)),
                "count": int(source_row[field_count]),
                "records": [],
            }
            duplicates.append(group)
            previous_key = key_values

        row = dict(zip(columns, source_row[row_start:row_end]))
        primary_key = {column: row[column] for column in primary_key_columns}
        record: dict[str, Any] = {"row": row}
        if primary_key and all(value is not None for value in primary_key.values()):
            record["locator"] = {"kind": "primary_key", "values": primary_key}
        elif rowid_column is not None:
            record["locator"] = {"kind": "rowid", "values": int(source_row[row_end])}
        else:
            record["locator"] = None
            record["identification_note"] = (
                "声明主键包含 NULL，且没有可访问的 rowid，无法可靠定位此原始行。"
                if primary_key_columns
                else "未提供可用于定位原始行的主键或可访问的 rowid。"
            )
        group["records"].append(record)

    return {
        "table": actual_table,
        "fields": actual_fields,
        "columns": columns,
        "primary_key_columns": primary_key_columns,
        "duplicate_count": len(duplicates),
        "duplicate_row_count": sum(group["count"] for group in duplicates),
        "duplicates": duplicates,
        "message": "" if duplicates else "未发现重复记录。",
        "sql": sql,
    }


def _rowid_column(connection: sqlite3.Connection, table: str) -> str | None:
    """返回未被声明字段遮蔽的真实 rowid 别名。"""

    schema = connection.execute(f"PRAGMA table_xinfo({_quote(table)})").fetchall()
    columns = {str(column[1]).lower() for column in schema}
    alias = next(
        (name for name in ("rowid", "_rowid_", "oid") if name not in columns),
        None,
    )
    if alias is None:
        return None
    try:
        connection.execute(
            f"SELECT s.{_quote(alias)} FROM {_quote(table)} AS s LIMIT 0"
        )
    except sqlite3.OperationalError:
        return None
    return alias


__all__ = ["find_duplicates"]
