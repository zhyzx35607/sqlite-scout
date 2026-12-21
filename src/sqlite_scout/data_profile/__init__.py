"""读取 SQLite 表的行数和字段分布。"""

from __future__ import annotations

import sqlite3
from typing import Any

_COMMON_VALUE_LIMIT = 10


def _identifier(value: str) -> str:
    """安全引用 SQLite 标识符。"""

    return '"' + value.replace('"', '""') + '"'


def _affinity(declared_type: str) -> str:
    """按 SQLite 规则推断字段亲和类型。"""

    normalized = declared_type.upper()
    if "INT" in normalized:
        return "INTEGER"
    if any(marker in normalized for marker in ("CHAR", "CLOB", "TEXT")):
        return "TEXT"
    if not normalized or "BLOB" in normalized:
        return "BLOB"
    if any(marker in normalized for marker in ("REAL", "FLOA", "DOUB")):
        return "REAL"
    return "NUMERIC"


def _require_table(connection: sqlite3.Connection, table: str) -> None:
    exists = connection.execute(
        "SELECT 1 FROM main.sqlite_master WHERE type = 'table' AND name = ? COLLATE NOCASE AND name NOT GLOB 'sqlite_*'",
        (table,),
    ).fetchone()
    if exists is None:
        raise KeyError(f"找不到数据表：{table}")


def profile_table(connection: sqlite3.Connection, table: str) -> dict[str, Any]:
    """统计表行数、字段空值与唯一值，并提取数值范围和文本常见值。

    调用方负责以只读方式创建连接。该函数只执行 ``SELECT`` 和 ``PRAGMA``，
    不会更改数据库。常见值最多返回 10 项，且只统计实际存储为文本的非空值。
    """

    _require_table(connection, table)
    quoted_table = _identifier(table)
    row_count = int(connection.execute(f"SELECT COUNT(*) FROM {quoted_table}").fetchone()[0])
    schema = connection.execute(f"PRAGMA table_xinfo({quoted_table})").fetchall()
    columns: list[dict[str, Any]] = []

    for column in schema:
        # table_xinfo 的 hidden=1 表示虚拟表内部字段，其他字段（包括生成字段）可见。
        if len(column) > 6 and int(column[6]) == 1:
            continue
        name = str(column[1])
        declared_type = str(column[2] or "")
        quoted_column = _identifier(name)
        aggregate = connection.execute(
            f"""SELECT
                    SUM({quoted_column} IS NULL),
                    COUNT(DISTINCT {quoted_column} COLLATE BINARY),
                    MIN(CASE WHEN typeof({quoted_column}) IN ('integer', 'real') THEN {quoted_column} END),
                    MAX(CASE WHEN typeof({quoted_column}) IN ('integer', 'real') THEN {quoted_column} END),
                    SUM(typeof({quoted_column}) = 'integer'),
                    SUM(typeof({quoted_column}) = 'real'),
                    SUM(typeof({quoted_column}) = 'text'),
                    SUM(typeof({quoted_column}) = 'blob')
                FROM {quoted_table}"""
        ).fetchone()
        null_count = int(aggregate[0] or 0)
        observed_types = [
            value_type
            for index, value_type in enumerate(("integer", "real", "text", "blob"), start=4)
            if int(aggregate[index] or 0) > 0
        ]
        common_values = []
        if "text" in observed_types:
            common_values = [
                {"value": str(value[0]), "count": int(value[1])}
                for value in connection.execute(
                    f"""SELECT {quoted_column}, COUNT(*)
                        FROM {quoted_table}
                        WHERE typeof({quoted_column}) = 'text'
                        GROUP BY {quoted_column} COLLATE BINARY
                        ORDER BY COUNT(*) DESC, {quoted_column} COLLATE BINARY ASC
                        LIMIT ?""",
                    (_COMMON_VALUE_LIMIT,),
                ).fetchall()
            ]

        columns.append(
            {
                "name": name,
                "type": declared_type or "未声明",
                "declared_type": declared_type or None,
                "affinity": _affinity(declared_type),
                "observed_types": observed_types,
                "null_count": null_count,
                "null_ratio": null_count / row_count if row_count else 0.0,
                "unique_count": int(aggregate[1] or 0),
                "min_value": aggregate[2],
                "max_value": aggregate[3],
                "common_values": common_values,
            }
        )

    return {"table": table, "row_count": row_count, "columns": columns}


def _sqlite_nocase(value: str) -> str:
    """Mirror SQLite's ASCII-only NOCASE handling for identifiers."""

    return "".join(chr(ord(character) + 32) if "A" <= character <= "Z" else character for character in value)


def profile_columns(
    connection: sqlite3.Connection,
    table: str,
    columns: list[str] | tuple[str, ...] | None = None,
    top: int = 10,
) -> dict[str, Any]:
    """Count nulls, unique values, and exact common values for a main table.

    Common-value groups exclude SQL NULL and distinguish SQLite storage types,
    so values such as integer ``0``, real ``0.0``, and empty text remain separate.
    The function only issues read queries and preserves any transaction owned by
    the caller.
    """

    if isinstance(top, bool) or not isinstance(top, int) or top < 1:
        raise ValueError("top 必须是正整数")

    owns_transaction = not connection.in_transaction
    if owns_transaction:
        connection.execute("BEGIN")

    try:
        _require_table(connection, table)
        quoted_table = _identifier(table)
        schema = connection.execute(f"PRAGMA main.table_xinfo({quoted_table})").fetchall()
        visible_names = [
            str(column[1])
            for column in schema
            if len(column) <= 6 or int(column[6]) != 1
        ]

        if columns is None:
            selected_names = visible_names
        else:
            if isinstance(columns, str):
                requested_names = [columns]
            else:
                requested_names = list(columns)

            names_by_nocase = {_sqlite_nocase(name): name for name in visible_names}
            selected_names = []
            for requested_name in requested_names:
                if not isinstance(requested_name, str):
                    raise KeyError(f"找不到字段：{requested_name}（数据表：{table}）")
                actual_name = names_by_nocase.get(_sqlite_nocase(requested_name))
                if actual_name is None:
                    raise KeyError(f"找不到字段：{requested_name}（数据表：{table}）")
                selected_names.append(actual_name)

        row_count = int(connection.execute(f"SELECT COUNT(*) FROM main.{quoted_table}").fetchone()[0])
        profiled_columns: list[dict[str, Any]] = []

        for name in selected_names:
            quoted_column = _identifier(name)
            aggregate = connection.execute(
                f"SELECT COUNT(*) - COUNT({quoted_column}), COUNT({quoted_column}) "
                f"FROM main.{quoted_table}"
            ).fetchone()
            null_count = int(aggregate[0] or 0)
            non_null_count = int(aggregate[1] or 0)
            unique_count = int(
                connection.execute(
                    f"""SELECT COUNT(*) FROM (
                            SELECT 1
                            FROM main.{quoted_table}
                            WHERE {quoted_column} IS NOT NULL
                            GROUP BY typeof({quoted_column}), {quoted_column} COLLATE BINARY
                        )"""
                ).fetchone()[0]
            )
            common_values = [
                {
                    "value": value,
                    "count": int(value_count),
                    "storage_type": storage_type,
                }
                for storage_type, value, value_count in connection.execute(
                    f"""SELECT typeof({quoted_column}), {quoted_column}, COUNT(*)
                        FROM main.{quoted_table}
                        WHERE {quoted_column} IS NOT NULL
                        GROUP BY typeof({quoted_column}), {quoted_column} COLLATE BINARY
                        ORDER BY COUNT(*) DESC,
                                 typeof({quoted_column}) COLLATE BINARY ASC,
                                 {quoted_column} COLLATE BINARY ASC
                        LIMIT ?""",
                    (top,),
                ).fetchall()
            ]
            profiled_columns.append(
                {
                    "name": name,
                    "null_count": null_count,
                    "null_ratio": null_count / row_count if row_count else 0.0,
                    "non_null_count": non_null_count,
                    "unique_count": unique_count,
                    "common_values": common_values,
                }
            )

        return {"table": table, "row_count": row_count, "columns": profiled_columns}
    finally:
        if owns_transaction and connection.in_transaction:
            connection.execute("ROLLBACK")


def count_column_values(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    top: int = 10,
) -> dict[str, Any]:
    """Count the most frequent values in one main-table column.

    SQL NULL is returned as a distinct ``null`` storage-type category. The
    function only issues read queries and preserves any transaction owned by
    the caller.
    """

    if isinstance(top, bool) or not isinstance(top, int) or top < 1:
        raise ValueError("top 必须是正整数")

    owns_transaction = not connection.in_transaction
    if owns_transaction:
        connection.execute("BEGIN")

    try:
        _require_table(connection, table)
        quoted_table = _identifier(table)
        schema = connection.execute(f"PRAGMA main.table_xinfo({quoted_table})").fetchall()
        names_by_nocase = {
            _sqlite_nocase(str(schema_column[1])): str(schema_column[1])
            for schema_column in schema
            if len(schema_column) <= 6 or int(schema_column[6]) != 1
        }
        if not isinstance(column, str):
            raise KeyError(f"找不到字段：{column}（数据表：{table}）")
        actual_column = names_by_nocase.get(_sqlite_nocase(column))
        if actual_column is None:
            raise KeyError(f"找不到字段：{column}（数据表：{table}）")

        quoted_column = _identifier(actual_column)
        total_rows = int(
            connection.execute(f"SELECT COUNT(*) FROM main.{quoted_table}").fetchone()[0]
        )
        values = [
            {"value": value, "count": int(value_count), "storage_type": storage_type}
            for storage_type, value, value_count in connection.execute(
                f"""SELECT typeof({quoted_column}), {quoted_column}, COUNT(*)
                    FROM main.{quoted_table}
                    GROUP BY typeof({quoted_column}), {quoted_column} COLLATE BINARY
                    ORDER BY COUNT(*) DESC,
                             typeof({quoted_column}) COLLATE BINARY ASC,
                             {quoted_column} COLLATE BINARY ASC
                    LIMIT ?""",
                (top,),
            ).fetchall()
        ]
        remaining_count = total_rows - sum(value["count"] for value in values)
        return {
            "table": table,
            "column": actual_column,
            "total_rows": total_rows,
            "values": values,
            "remaining_count": remaining_count,
        }
    finally:
        if owns_transaction and connection.in_transaction:
            connection.execute("ROLLBACK")


__all__ = ["profile_table", "profile_columns", "count_column_values"]
