"""按非空唯一键比较两个 SQLite 快照中的对应表。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Sequence

from ..db import DatabaseError, SQLiteReader


class TableCompareError(RuntimeError):
    """可直接展示给用户的单表比较错误。"""


def describe_database(database: str | Path) -> dict[str, Any]:
    """返回可用于选择表和匹配字段的数据库信息。"""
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
                            for column in sorted(columns, key=lambda item: item["pk"])
                            if column["pk"]
                        ],
                    }
                )
            return {"path": str(reader.path), "tables": tables}
    except DatabaseError as exc:
        raise TableCompareError(str(exc)) from exc


def compare_table(
    before: str | Path,
    after: str | Path,
    table: str,
    key: str | Sequence[str],
    *,
    after_table: str | None = None,
) -> dict[str, Any]:
    """按一列或多列匹配键比较对应表，并返回结构化差异。

    键必须在两侧表中都存在，且每行都非 NULL、非空文本/二进制值并且唯一。
    记录字段只在两侧共有的列范围内比较；独有列会单独列出。
    ``after_table`` 未指定时，变化后使用同名表。
    """
    key_columns = _normalize_key(key)
    if not table or "\x00" in table:
        raise TableCompareError("请选择有效的表名。")
    after_table = table if after_table is None else after_table
    if not after_table or "\x00" in after_table:
        raise TableCompareError("请选择有效的变化后表名。")
    if not key_columns:
        raise TableCompareError("请选择至少一个匹配键字段。")
    if len(set(key_columns)) != len(key_columns):
        raise TableCompareError("匹配键中不能重复指定同一字段。")

    try:
        with SQLiteReader(before) as before_reader, SQLiteReader(after) as after_reader:
            before_tables = before_reader.list_tables()
            after_tables = after_reader.list_tables()
            if table not in before_tables:
                raise TableCompareError(f"变化前数据库中找不到表「{table}」。")
            if after_table not in after_tables:
                raise TableCompareError(f"变化后数据库中找不到表「{after_table}」。")

            before_columns = [column["name"] for column in before_reader.table_info(table)]
            after_columns = [column["name"] for column in after_reader.table_info(after_table)]
            before_names = set(before_columns)
            after_names = set(after_columns)
            missing_keys = [name for name in key_columns if name not in before_names or name not in after_names]
            if missing_keys:
                raise TableCompareError(
                    "匹配键必须是两侧表共有的字段；找不到：" + "、".join(missing_keys) + "。"
                )

            before_rows = _read_rows(before_reader, table)
            after_rows = _read_rows(after_reader, after_table)
            before_index = _index_rows(before_rows, key_columns, table, "变化前")
            after_index = _index_rows(after_rows, key_columns, after_table, "变化后")

            common_columns = [name for name in before_columns if name in after_names]
            before_only = [name for name in before_columns if name not in after_names]
            after_only = [name for name in after_columns if name not in before_names]
            records = _compare_rows(before_index, after_index, key_columns, common_columns)
            counts = {
                status: sum(record["status"] == status for record in records)
                for status in ("新增", "删除", "修改")
            }
            return {
                "before": str(before_reader.path),
                "after": str(after_reader.path),
                "table": table,
                "after_table": after_table,
                "key_columns": key_columns,
                "common_columns": common_columns,
                "before_only_columns": before_only,
                "after_only_columns": after_only,
                "records": records,
                "counts": counts,
            }
    except DatabaseError as exc:
        raise TableCompareError(str(exc)) from exc


def _normalize_key(key: str | Sequence[str]) -> list[str]:
    if isinstance(key, str):
        return [key.strip()] if key.strip() else []
    return [str(column).strip() for column in key]


def _read_rows(reader: SQLiteReader, table: str) -> list[dict[str, Any]]:
    quoted = reader._identifier(table)
    try:
        cursor = reader.connection.execute(f"SELECT * FROM {quoted}")
        return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as exc:
        raise TableCompareError(f"读取表「{table}」失败：{exc}") from exc


def _index_rows(
    rows: list[dict[str, Any]], key_columns: list[str], table: str, side: str
) -> dict[tuple[Any, ...], dict[str, Any]]:
    indexed: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        values = tuple(row[column] for column in key_columns)
        if any(value is None or value == "" or value == b"" for value in values):
            raise TableCompareError(
                f"{side}表「{table}」的匹配键含 NULL 或空值，无法唯一对应记录；请补齐数据或更换匹配字段。"
            )
        if values in indexed:
            raise TableCompareError(
                f"{side}表「{table}」的匹配键存在重复值，无法唯一对应记录；请更换匹配字段。"
            )
        indexed[values] = row
    return indexed


def _compare_rows(
    before: dict[tuple[Any, ...], dict[str, Any]],
    after: dict[tuple[Any, ...], dict[str, Any]],
    key_columns: list[str],
    common_columns: list[str],
) -> list[dict[str, Any]]:
    records = []
    for key in sorted(set(before) | set(after), key=_key_sort):
        old_row = before.get(key)
        new_row = after.get(key)
        if old_row is None:
            status = "新增"
            changes = [
                {"column": name, "before": None, "after": new_row.get(name)}
                for name in new_row
            ]
        elif new_row is None:
            status = "删除"
            changes = [
                {"column": name, "before": old_row.get(name), "after": None}
                for name in old_row
            ]
        else:
            changes = [
                {"column": name, "before": old_row[name], "after": new_row[name]}
                for name in common_columns
                if not _same_value(old_row[name], new_row[name])
            ]
            if not changes:
                continue
            status = "修改"
        records.append(
            {
                "status": status,
                "key": dict(zip(key_columns, key)),
                "before": old_row,
                "after": new_row,
                "changes": changes,
            }
        )
    return records


def _same_value(before: Any, after: Any) -> bool:
    return type(before) is type(after) and before == after


def _key_sort(key: tuple[Any, ...]) -> tuple[tuple[str, str], ...]:
    return tuple((type(value).__name__, repr(value)) for value in key)


__all__ = ["TableCompareError", "compare_table", "describe_database"]
