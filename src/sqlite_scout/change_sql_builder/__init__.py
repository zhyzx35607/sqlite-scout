"""生成可复制到 SQLite 客户端执行的记录修改 SQL。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any


def build_update_sql(
    table: str,
    original: Mapping[str, Any],
    changes: Mapping[str, Any],
    record_key: Mapping[str, Any],
    *,
    rowid_column: str = "_rowid_",
    rowid: bool = False,
) -> str:
    """按原记录主键或 rowid 生成 UPDATE；只包含实际发生变化的字段。"""

    if not changes:
        raise ValueError("请至少修改一个字段")
    unknown = [column for column in changes if column not in original]
    if unknown:
        raise ValueError(f"修改字段不存在：{unknown[0]}")
    differences = value_differences(original, changes)
    if not differences:
        raise ValueError("字段值没有变化")
    assignments = ", ".join(
        f"{_identifier(item['column'])} = {_literal(item['after'])}"
        for item in differences
    )
    where = _key_predicate(record_key, rowid_column, rowid=rowid)
    return f"UPDATE {_identifier(table)} SET {assignments} WHERE {where};"


def build_insert_sql(
    table: str,
    values: Mapping[str, Any] | Sequence[str] = (),
) -> str:
    """按字段和值生成 INSERT；传字段序列时用 NULL 生成可编辑模板。"""

    if isinstance(values, Mapping):
        columns = list(values)
        row_values = [values[column] for column in columns]
    else:
        columns = list(values)
        row_values = [None] * len(columns)
    if len(set(columns)) != len(columns):
        raise ValueError("插入字段不能重复")
    if not columns:
        return f"INSERT INTO {_identifier(table)} DEFAULT VALUES;"
    names = ", ".join(_identifier(column) for column in columns)
    literals = ", ".join(_literal(value) for value in row_values)
    return f"INSERT INTO {_identifier(table)} ({names}) VALUES ({literals});"


def build_delete_sql(
    table: str,
    record_key: Mapping[str, Any],
    *,
    rowid_column: str = "_rowid_",
    rowid: bool = False,
) -> str:
    """按完整主键或 rowid 生成当前记录的 DELETE。"""

    return f"DELETE FROM {_identifier(table)} WHERE {_key_predicate(record_key, rowid_column, rowid=rowid)};"


def value_differences(
    original: Mapping[str, Any], changes: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """返回有变化的字段及修改前后的值，适合详情页展示差异。"""

    unknown = [column for column in changes if column not in original]
    if unknown:
        raise ValueError(f"修改字段不存在：{unknown[0]}")
    return [
        {"column": column, "before": original[column], "after": value}
        for column, value in changes.items()
        if original[column] != value
    ]


def _key_predicate(record_key: Mapping[str, Any], rowid_column: str, *, rowid: bool) -> str:
    if not record_key:
        raise ValueError("记录必须包含完整主键或 rowid")
    if rowid:
        if "__rowid__" not in record_key:
            raise ValueError("rowid 定位值必须包含 rowid")
        if len(record_key) != 1:
            raise ValueError("rowid 定位值不能与主键字段混用")
        return f"{_identifier(rowid_column)} = {_literal(record_key['__rowid__'])}"
    return " AND ".join(
        f"{_identifier(column)} IS NULL"
        if value is None
        else f"{_identifier(column)} = {_literal(value)}"
        for column, value in record_key.items()
    )


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("无效的 SQL 标识符")
    return '"' + value.replace('"', '""') + '"'


def _literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("SQL 不支持 NaN 或无穷大数值")
        return repr(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "X'" + bytes(value).hex() + "'"
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("SQLite 文本值不能包含 NUL 字符")
        return "'" + value.replace("'", "''") + "'"
    raise TypeError(f"不支持生成 SQL 的值类型：{type(value).__name__}")


__all__ = [
    "build_delete_sql",
    "build_insert_sql",
    "build_update_sql",
    "value_differences",
]
