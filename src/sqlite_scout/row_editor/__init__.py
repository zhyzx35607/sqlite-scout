"""解析记录字段并安全更新一条 SQLite 记录。"""

from __future__ import annotations

import base64
import math
import sqlite3
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class UpdateResult:
    values: dict[str, Any]
    record_key: dict[str, Any]
    affected_rows: int


def parse_field_value(value: Any, original: Any, declared_type: str = "") -> Any:
    """将网页输入转换为 SQLite 值，保留文本、空值、数字和 BLOB 的区别。"""

    if not isinstance(value, str):
        return value

    if value.startswith("TEXT:"):
        return value[5:]
    if value.startswith("INTEGER:"):
        return int(value[8:])
    if value.startswith("REAL:"):
        return _finite_float(value[5:])
    if value.startswith("BLOB:"):
        try:
            return base64.b64decode(value[5:], validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError("BLOB 的 base64 编码无效") from exc
    if value.startswith("BOOLEAN:"):
        return _boolean(value[8:])
    if value.casefold() == "null":
        return None

    affinity = declared_type.upper()
    if "BOOL" in affinity:
        return _boolean(value)
    if isinstance(original, bool):
        return _boolean(value)
    if isinstance(original, int):
        return int(value)
    if isinstance(original, float):
        return _finite_float(value)

    if any(token in affinity for token in ("INT",)):
        return int(value)
    if any(token in affinity for token in ("REAL", "FLOA", "DOUB")):
        return _finite_float(value)
    if any(token in affinity for token in ("NUMERIC", "DECIMAL")):
        try:
            return int(value)
        except ValueError:
            return _finite_float(value)
    return value


def update_record(
    connection: sqlite3.Connection,
    table: str,
    record_key: Mapping[str, Any],
    changes: Mapping[str, Any],
    *,
    rowid_column: str | None = None,
    rowid: bool = False,
) -> UpdateResult:
    """更新由完整主键或 rowid 唯一定位的一条记录，并返回更新后的值。"""

    table_sql = _identifier(table)
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? AND name NOT GLOB 'sqlite_*'",
        (table,),
    ).fetchone()
    if exists is None:
        raise KeyError(f"找不到表：{table}")

    schema = connection.execute(f"PRAGMA table_xinfo({table_sql})").fetchall()
    columns = [str(column[1]) for column in schema]
    primary_key = {
        str(column[1]): int(column[5])
        for column in schema
        if int(column[5]) > 0
    }
    if rowid:
        if not rowid_column or set(record_key) != {"__rowid__"}:
            raise ValueError("记录定位值必须包含可用的 rowid")
        locator = {"__rowid__": rowid_column}
    else:
        ordered_primary_key = sorted(primary_key, key=primary_key.__getitem__)
        if not ordered_primary_key or set(record_key) != set(ordered_primary_key):
            raise ValueError("记录定位值必须完整提供该表的主键字段")
        locator = {column: column for column in ordered_primary_key}

    if not changes:
        raise ValueError("请至少修改一个字段")
    writable_columns = {
        str(column[1]) for column in schema if int(column[6]) == 0
    }
    for column in changes:
        if column not in columns:
            raise ValueError(f"修改字段不存在：{column}")
        if column not in writable_columns:
            raise ValueError(f"字段不可修改：{column}")

    where_sql, where_values = _where_clause(locator, record_key)
    matched_rows = connection.execute(
        f"SELECT * FROM {table_sql} WHERE {where_sql} LIMIT 2", where_values
    ).fetchall()
    if not matched_rows:
        raise KeyError(f"在表 {table} 中找不到指定记录")
    if len(matched_rows) != 1:
        raise ValueError("记录定位值不能唯一确定一条记录")

    assignments = ", ".join(f"{_identifier(column)} = ?" for column in changes)
    change_values = list(changes.values())
    cursor = connection.execute(
        f"UPDATE {table_sql} SET {assignments} WHERE {where_sql}",
        [*change_values, *where_values],
    )
    if cursor.rowcount != 1:
        raise ValueError(f"更新应影响 1 条记录，实际影响 {cursor.rowcount} 条")

    updated_key = dict(record_key)
    if not rowid:
        for column in primary_key:
            if column in changes:
                updated_key[column] = changes[column]
    updated_where, updated_values = _where_clause(locator, updated_key)
    updated_rows = connection.execute(
        f"SELECT * FROM {table_sql} WHERE {updated_where} LIMIT 2", updated_values
    ).fetchall()
    if len(updated_rows) != 1:
        raise ValueError("更新后无法唯一读取目标记录")

    row = updated_rows[0]
    return UpdateResult(
        values={str(column): row[column] for column in row.keys()},
        record_key=updated_key,
        affected_rows=cursor.rowcount,
    )


def _where_clause(locator: Mapping[str, str], record_key: Mapping[str, Any]) -> tuple[str, list[Any]]:
    predicates = []
    values = []
    for key_column, sql_column in locator.items():
        value = record_key[key_column]
        predicates.append(f"{_identifier(sql_column)} IS ?")
        values.append(value)
    return " AND ".join(predicates), values


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("无效的 SQL 标识符")
    return '"' + value.replace('"', '""') + '"'


def _boolean(value: str) -> bool:
    normalized = value.casefold()
    if normalized in {"true", "1"}:
        return True
    if normalized in {"false", "0"}:
        return False
    raise ValueError("布尔值必须是 true、false、0 或 1")


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("数字必须是有限值")
    return result


__all__ = ["UpdateResult", "parse_field_value", "update_record"]
