"""查找 SQLite 表或视图中某个字段的重复值。"""

from __future__ import annotations

import sqlite3
from typing import Any


_DEFAULT_SAMPLE_LIMIT = 5


def find_duplicate_values(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    sample_limit: int = _DEFAULT_SAMPLE_LIMIT,
) -> dict[str, Any]:
    """返回字段中重复值的计数和每组的样例记录。

    重复值按 ``BINARY`` 规则分组，因此声明为 ``NOCASE`` 的文本字段中，
    ``A`` 和 ``a`` 仍然是两个独立的值。``NULL`` 也会参与分组；样例查询
    使用 ``IS ?``，所以重复的 ``NULL`` 能够正常返回。该函数只执行读取
    数据库结构和数据的语句，不会修改数据库。
    """

    _validate_identifier(table, "表名")
    _validate_identifier(column, "字段名")
    _validate_sample_limit(sample_limit)

    actual_table = _resolve_relation(connection, table)
    available_columns = _columns(connection, actual_table)
    actual_column = _resolve_column(column, available_columns)

    quoted_table = _quote(actual_table)
    quoted_column = _quote(actual_column)
    sql = (
        f"SELECT {quoted_column} AS value, COUNT(*) AS count "
        f"FROM {quoted_table} "
        f"GROUP BY {quoted_column} COLLATE BINARY "
        f"HAVING COUNT(*) > 1 "
        f"ORDER BY COUNT(*) DESC, {quoted_column} COLLATE BINARY ASC"
    )

    try:
        duplicate_groups = connection.execute(sql).fetchall()
        sample_cursor = connection.execute(f"SELECT * FROM {quoted_table} LIMIT 0")
        columns = [str(description[0]) for description in (sample_cursor.description or [])]
    except sqlite3.Error:
        raise

    duplicates: list[dict[str, Any]] = []
    for group in duplicate_groups:
        value = group[0]
        count = int(group[1])
        sample_sql = (
            f"SELECT * FROM {quoted_table} "
            f"WHERE {quoted_column} COLLATE BINARY IS ? LIMIT ?"
        )
        samples = connection.execute(sample_sql, (value, sample_limit)).fetchall()
        duplicates.append(
            {
                "value": value,
                "count": count,
                "sample_rows": [list(row) for row in samples],
            }
        )

    if duplicates:
        message = ""
    else:
        row_count = int(connection.execute(f"SELECT COUNT(*) FROM {quoted_table}").fetchone()[0])
        message = "表为空，未发现重复值。" if row_count == 0 else "未发现重复值。"

    return {
        "table": table,
        "column": column,
        "columns": columns,
        "duplicate_count": len(duplicates),
        "duplicate_row_count": sum(item["count"] for item in duplicates),
        "duplicates": duplicates,
        "message": message,
        "sql": sql,
    }


def run_duplicate_values(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    sample_limit: int = _DEFAULT_SAMPLE_LIMIT,
) -> dict[str, Any]:
    """兼容入口层使用的重复值查询别名。"""

    return find_duplicate_values(connection, table, column, sample_limit)


def query_duplicate_values(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    sample_limit: int = _DEFAULT_SAMPLE_LIMIT,
) -> dict[str, Any]:
    """兼容旧调用方的重复值查询别名。"""

    return find_duplicate_values(connection, table, column, sample_limit)


def find_duplicate_records(
    connection: sqlite3.Connection,
    table: str,
    fields: list[str] | tuple[str, ...],
) -> dict[str, Any]:
    """按一个或多个字段查找重复组，并返回组内完整原始行。

    分组键使用 ``BINARY`` 文本比较，``NULL`` 参与分组。每行只在存在
    非空声明主键时携带可靠定位键；不会使用隐式 rowid 代替主键。
    """

    _validate_identifier(table, "表名")
    if not isinstance(fields, (list, tuple)) or not fields:
        raise ValueError("至少需要一个分组字段")
    for field in fields:
        _validate_identifier(field, "字段名")
    if len(set(fields)) != len(fields):
        raise ValueError("分组字段不能重复")

    actual_table = _resolve_relation(connection, table)
    relation_type = _relation_type(connection, actual_table)
    available_columns = _columns(connection, actual_table)
    actual_fields = [_resolve_column(field, available_columns) for field in fields]
    if len(set(actual_fields)) != len(actual_fields):
        raise ValueError("分组字段不能重复")
    primary_key_columns = (
        _primary_key_columns(connection, actual_table)
        if relation_type == "table"
        else []
    )

    quoted_table = _quote(actual_table)
    quoted_fields = [_quote(field) for field in actual_fields]
    group_sql = ", ".join(f"{field} COLLATE BINARY" for field in quoted_fields)
    sql = (
        f"SELECT {', '.join(quoted_fields)}, COUNT(*) AS count "
        f"FROM {quoted_table} "
        f"GROUP BY {group_sql} "
        f"HAVING COUNT(*) > 1 "
        f"ORDER BY COUNT(*) DESC, {group_sql}"
    )
    duplicate_groups = connection.execute(sql).fetchall()
    sample_cursor = connection.execute(f"SELECT * FROM {quoted_table} LIMIT 0")
    columns = [str(description[0]) for description in (sample_cursor.description or [])]

    duplicates: list[dict[str, Any]] = []
    for group in duplicate_groups:
        key_values = list(group[: len(actual_fields)])
        predicates = " AND ".join(
            f"{quoted_field} COLLATE BINARY IS ?" for quoted_field in quoted_fields
        )
        row_sql = f"SELECT * FROM {quoted_table} WHERE {predicates}"
        if primary_key_columns:
            row_sql += " ORDER BY " + ", ".join(_quote(name) for name in primary_key_columns)
        source_rows = connection.execute(row_sql, key_values).fetchall()
        records = []
        for source_row in source_rows:
            row = dict(zip(columns, source_row))
            primary_key = {name: row[name] for name in primary_key_columns}
            reliable = bool(primary_key_columns) and all(
                value is not None for value in primary_key.values()
            )
            records.append(
                {
                    "primary_key": primary_key if reliable else None,
                    "identification_note": (
                        ""
                        if reliable
                        else _unreliable_identification_note(primary_key_columns)
                    ),
                    "row": row,
                }
            )
        duplicates.append(
            {
                "key": dict(zip(actual_fields, key_values)),
                "count": int(group[len(actual_fields)]),
                "records": records,
            }
        )

    if duplicates:
        message = ""
    else:
        row_count = int(connection.execute(f"SELECT COUNT(*) FROM {quoted_table}").fetchone()[0])
        message = "表为空，未发现重复记录。" if row_count == 0 else "未发现重复记录。"

    return {
        "table": table,
        "fields": actual_fields,
        "columns": columns,
        "primary_key_columns": primary_key_columns,
        "duplicate_count": len(duplicates),
        "duplicate_row_count": sum(item["count"] for item in duplicates),
        "duplicates": duplicates,
        "message": message,
        "sql": sql,
    }


def _resolve_relation(connection: sqlite3.Connection, table: str) -> str:
    if table.casefold().startswith("sqlite_"):
        raise KeyError(f"找不到表：{table}")
    relation = connection.execute(
        """
        SELECT name
        FROM sqlite_master
        WHERE type IN ('table', 'view')
          AND name = ? COLLATE NOCASE
          AND name NOT GLOB 'sqlite_*'
        LIMIT 1
        """,
        (table,),
    ).fetchone()
    if relation is None:
        raise KeyError(f"找不到表：{table}")
    return str(relation[0])


def _relation_type(connection: sqlite3.Connection, table: str) -> str:
    relation = connection.execute(
        "SELECT type FROM sqlite_master WHERE name = ? COLLATE NOCASE LIMIT 1",
        (table,),
    ).fetchone()
    return str(relation[0]) if relation else ""


def _primary_key_columns(connection: sqlite3.Connection, table: str) -> list[str]:
    rows = connection.execute(f"PRAGMA table_xinfo({_quote(table)})").fetchall()
    primary_key = [(int(row[5]), str(row[1])) for row in rows if len(row) > 5 and int(row[5]) > 0]
    return [name for _, name in sorted(primary_key)]


def _unreliable_identification_note(primary_key_columns: list[str]) -> str:
    if primary_key_columns:
        return "声明主键包含 NULL，无法可靠定位此原始行；未生成替代 ID。"
    return "未声明可靠显式主键，无法可靠定位此原始行；未生成替代 ID。"


def _columns(connection: sqlite3.Connection, table: str) -> list[str]:
    rows = connection.execute(f"PRAGMA table_xinfo({_quote(table)})").fetchall()
    columns = [str(row[1]) for row in rows if len(row) < 7 or int(row[6]) != 1]
    if not columns:
        raise ValueError(f"表没有可分析的字段：{table}")
    return columns


def _resolve_column(column: str, available: list[str]) -> str:
    if column in available:
        return column
    folded = column.casefold()
    matches = [name for name in available if name.casefold() == folded]
    if matches:
        return matches[0]
    raise KeyError(f"找不到字段：{column}")


def _validate_identifier(value: Any, label: str) -> None:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError(f"无效的{label}")


def _validate_sample_limit(value: Any) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError("样例数量必须是大于等于 1 的整数")


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


__all__ = [
    "find_duplicate_values",
    "run_duplicate_values",
    "query_duplicate_values",
    "find_duplicate_records",
]
