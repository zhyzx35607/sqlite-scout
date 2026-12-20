"""按用户指定的匹配键比较两个 SQLite 表中的记录。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Sequence

from ..db import DatabaseError, SQLiteReader


class TableDataDiffError(RuntimeError):
    """可直接展示给用户的表数据比较错误。"""


def describe_database(database: str | Path) -> dict[str, Any]:
    """返回数据库中的表、字段和主键，供选择比较对象使用。"""
    try:
        with SQLiteReader(database) as reader:
            tables = []
            for name in reader.list_tables():
                columns = reader.table_info(name)
                tables.append(
                    {
                        "name": name,
                        "columns": [column["name"] for column in columns],
                        "primary_key": [
                            column["name"]
                            for column in sorted(columns, key=lambda item: item["pk_order"])
                            if column["pk"]
                        ],
                    }
                )
            return {"path": str(reader.path), "tables": tables}
    except DatabaseError as exc:
        raise TableDataDiffError(str(exc)) from exc


def compare_tables(
    before: str | Path,
    after: str | Path,
    before_table: str,
    after_table: str,
    keys: str | Sequence[str] | None = None,
    columns: str | Sequence[str] | None = None,
) -> dict[str, Any]:
    """按键比较两侧同名表中的记录并返回数据差异。

    省略 ``keys`` 时自动使用两侧相同且顺序一致的声明主键；显式指定时，
    可使用单个共有字段作为匹配键，或完整、同序的声明复合主键。匹配键值
    在每张表中都必须非空且唯一。两侧字段名集合及 SQLite 类型亲和性必须
    一致。未指定 ``columns`` 时，比较除匹配键外的所有字段；指定时只比较
    所选字段。NULL 与空串始终作为不同值处理。数据库以只读模式打开，比较
    过程不会更改源文件。
    """
    keys = _normalize_columns(keys)
    selected_columns = None if columns is None else _normalize_columns(columns)
    if keys is not None and not keys:
        raise TableDataDiffError("比较键不能为空；请指定一个字段。")
    if keys is not None and len(set(keys)) != len(keys):
        raise TableDataDiffError("比较键中不能重复指定同一字段。")
    if not _valid_identifier(before_table):
        raise TableDataDiffError("请选择有效的变化前表名。")
    if not _valid_identifier(after_table):
        raise TableDataDiffError("请选择有效的变化后表名。")
    if before_table != after_table:
        raise TableDataDiffError(
            "当前仅支持比较同名表；请在变化前和变化后数据库中选择同名表。"
        )
    if selected_columns is not None and len(set(selected_columns)) != len(selected_columns):
        raise TableDataDiffError("参与比较的字段中不能重复选择同一字段。")

    try:
        with SQLiteReader(before) as before_reader, SQLiteReader(after) as after_reader:
            before_names = before_reader.list_tables()
            after_names = after_reader.list_tables()
            if before_table not in before_names:
                raise TableDataDiffError(f"变化前数据库中找不到表「{before_table}」。")
            if after_table not in after_names:
                raise TableDataDiffError(f"变化后数据库中找不到表「{after_table}」。")

            before_info = before_reader.table_info(before_table)
            after_info = after_reader.table_info(after_table)
            before_columns = [item["name"] for item in before_info]
            after_columns = [item["name"] for item in after_info]
            before_set, after_set = set(before_columns), set(after_columns)

            if keys is None:
                before_primary_key = _primary_key(before_info)
                after_primary_key = _primary_key(after_info)
                if not before_primary_key or not after_primary_key:
                    missing_sides = []
                    if not before_primary_key:
                        missing_sides.append("变化前")
                    if not after_primary_key:
                        missing_sides.append("变化后")
                    raise TableDataDiffError(
                        "表「"
                        + before_table
                        + "」的"
                        + "和".join(missing_sides)
                        + "数据库未声明主键；请使用 --key 指定非 NULL 且唯一的匹配键。"
                    )
                if before_primary_key != after_primary_key:
                    raise TableDataDiffError(
                        "两侧表的主键字段或复合主键顺序不一致；请使用 --key 指定匹配键。"
                        f"变化前主键：{_format_columns(before_primary_key)}；"
                        f"变化后主键：{_format_columns(after_primary_key)}。"
                    )
                keys = before_primary_key

            before_only = [name for name in before_columns if name not in after_set]
            after_only = [name for name in after_columns if name not in before_set]
            if before_only or after_only:
                details = []
                if before_only:
                    details.append("仅变化前存在：" + "、".join(before_only))
                if after_only:
                    details.append("仅变化后存在：" + "、".join(after_only))
                raise TableDataDiffError(
                    "两侧表的字段集合不一致；当前仅支持字段名集合完全一致的表。"
                    + "；".join(details)
                    + "。"
                )

            if len(keys) > 1:
                before_primary_key = _primary_key(before_info)
                after_primary_key = _primary_key(after_info)
                if keys != before_primary_key or keys != after_primary_key:
                    raise TableDataDiffError(
                        "比较键为多个字段时，必须完整且按顺序等于两侧表的声明主键；"
                        "非主键比较仅支持指定一个字段。"
                    )

            missing_keys = [name for name in keys if name not in before_set]
            if missing_keys:
                raise TableDataDiffError(
                    "比较键字段必须是两张表共有的字段；找不到："
                    + "、".join(missing_keys)
                    + "。"
                )

            incompatible_key_types = []
            incompatible_types = []
            after_type_by_name = {column["name"]: column["type"] for column in after_info}
            for column in before_info:
                name = column["name"]
                before_type = str(column["type"] or "").strip()
                after_type = str(after_type_by_name[name] or "").strip()
                before_affinity = _type_affinity(before_type)
                after_affinity = _type_affinity(after_type)
                if before_affinity != after_affinity:
                    detail = (
                        f"{name}（变化前 {before_type or '未声明'}，"
                        f"变化后 {after_type or '未声明'}）"
                    )
                    if name in keys:
                        incompatible_key_types.append(detail)
                    else:
                        incompatible_types.append(detail)
            if incompatible_key_types:
                raise TableDataDiffError(
                    "两侧表的比较键字段类型亲和性不兼容；"
                    "当前仅支持比较键字段的 SQLite 类型亲和性一致。"
                    + "不兼容比较键字段："
                    + "、".join(incompatible_key_types)
                    + "。"
                )
            if incompatible_types:
                raise TableDataDiffError(
                    "两侧表存在 SQLite 类型亲和性不兼容的字段；当前仅支持同名字段类型亲和性一致的表。"
                    + "不兼容字段："
                    + "、".join(incompatible_types)
                    + "。"
                )

            common_columns = before_columns

            if selected_columns is None:
                compared = [name for name in common_columns if name not in keys]
            else:
                missing_columns = [name for name in selected_columns if name not in before_set]
                if missing_columns:
                    raise TableDataDiffError(
                        "参与比较的字段必须是两张表共有的字段；找不到："
                        + "、".join(missing_columns)
                        + "。"
                    )
                compared = selected_columns

            before_rows = _read_rows(before_reader, before_table)
            after_rows = _read_rows(after_reader, after_table)
            old_index = _index_rows(before_rows, keys, before_table, "变化前")
            new_index = _index_rows(after_rows, keys, after_table, "变化后")
            records = _diff_rows(old_index, new_index, keys, compared)
            counts = {
                status: sum(record["status"] == status for record in records)
                for status in ("新增", "删除", "修改")
            }
            counts["未变化"] = sum(
                _rows_unchanged(old_index[key], new_index[key], compared)
                for key in old_index.keys() & new_index.keys()
            )
            return {
                "before": str(before_reader.path),
                "after": str(after_reader.path),
                "before_table": before_table,
                "after_table": after_table,
                "key_columns": keys,
                "common_columns": common_columns,
                "compare_columns": compared,
                "records": records,
                "counts": counts,
            }
    except DatabaseError as exc:
        raise TableDataDiffError(str(exc)) from exc


def _normalize_columns(columns: str | Sequence[str] | None) -> list[str] | None:
    if columns is None:
        return None
    values = [columns] if isinstance(columns, str) else list(columns)
    return [str(value).strip() for value in values if str(value).strip()]


def _primary_key(columns: list[dict[str, Any]]) -> list[str]:
    return [
        column["name"]
        for column in sorted(columns, key=lambda item: item["pk_order"])
        if column["pk"]
    ]


def _format_columns(columns: list[str]) -> str:
    return "、".join(columns) if columns else "（无）"


def _type_affinity(declared_type: str) -> str:
    """Return SQLite's affinity category for a declared column type."""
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


def _valid_identifier(value: str) -> bool:
    return bool(value and "\x00" not in value)


def _read_rows(reader: SQLiteReader, table: str) -> list[dict[str, Any]]:
    quoted = reader._identifier(table)
    try:
        cursor = reader.connection.execute(f"SELECT * FROM {quoted}")
        return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as exc:
        raise TableDataDiffError(f"读取表「{table}」失败：{exc}") from exc


def _index_rows(
    rows: list[dict[str, Any]], keys: list[str], table: str, side: str
) -> dict[tuple[Any, ...], dict[str, Any]]:
    indexed = {}
    for row in rows:
        value = tuple(row[name] for name in keys)
        if any(item is None for item in value):
            raise TableDataDiffError(
                f"{side}表「{table}」存在 NULL 比较键值，无法唯一对应记录；请补全键值。"
            )
        if any(isinstance(item, str) and not item.strip() for item in value):
            raise TableDataDiffError(
                f"{side}表「{table}」存在空或纯空白比较键值，无法唯一对应记录；请补全键值。"
            )
        if value in indexed:
            raise TableDataDiffError(
                f"{side}表「{table}」存在重复的比较键值，无法唯一对应记录；请检查键值数据。"
            )
        indexed[value] = row
    return indexed


def _diff_rows(
    before: dict[tuple[Any, ...], dict[str, Any]],
    after: dict[tuple[Any, ...], dict[str, Any]],
    keys: list[str],
    columns: list[str],
) -> list[dict[str, Any]]:
    records = []
    for key in sorted(set(before) | set(after), key=_key_sort):
        old_row = before.get(key)
        new_row = after.get(key)
        if old_row is None:
            status = "新增"
            changes = [
                {"column": name, "before": None, "after": new_row[name]}
                for name in columns
            ]
        elif new_row is None:
            status = "删除"
            changes = [
                {"column": name, "before": old_row[name], "after": None}
                for name in columns
            ]
        else:
            changes = [
                {"column": name, "before": old_row[name], "after": new_row[name]}
                for name in columns
                if not _same_value(old_row[name], new_row[name])
            ]
            if not changes:
                continue
            status = "修改"
        records.append(
            {
                "status": status,
                "key": dict(zip(keys, key)),
                "before": old_row,
                "after": new_row,
                "changes": changes,
            }
        )
    return records


def _same_value(before: Any, after: Any) -> bool:
    # SQLite's NULL values are both represented by None; equal NULLs mean unchanged.
    return type(before) is type(after) and before == after


def _rows_unchanged(before: dict[str, Any], after: dict[str, Any], columns: list[str]) -> bool:
    return all(_same_value(before[name], after[name]) for name in columns)


def _key_sort(key: tuple[Any, ...]) -> tuple[tuple[str, str], ...]:
    return tuple((type(value).__name__, repr(value)) for value in key)


__all__ = ["TableDataDiffError", "compare_tables", "describe_database"]
