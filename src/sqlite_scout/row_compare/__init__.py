"""按用户选择的唯一键比较两个 SQLite 表中的记录。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from ..db import DatabaseError, SQLiteReader
from ..table_compare import TableCompareError as RowCompareError
from ..table_compare import compare_table as _compare_table


def describe_database(database: str | Path) -> dict[str, Any]:
    """返回可用于选择表和唯一键字段的数据库信息。"""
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
        raise RowCompareError(str(exc)) from exc


def compare_rows(
    before: str | Path,
    after: str | Path,
    table: str,
    key: str | Sequence[str],
    *,
    after_table: str | None = None,
) -> dict[str, Any]:
    """按一列或多列唯一键比较两侧记录，并附带表结构差异。

    比较只通过只读 SQLite 连接读取数据。记录按键分类为新增、删除或修改，
    修改记录包含共有字段的前后值。键必须在两侧存在、非空且唯一；不同表结构
    会列入 ``schema_changes``，并在 ``schema_warning`` 中明确说明比较范围。
    """
    result = _compare_table(before, after, table, key, after_table=after_table)
    try:
        with SQLiteReader(before) as before_reader, SQLiteReader(after) as after_reader:
            before_info = before_reader.table_info(table)
            after_info = after_reader.table_info(result["after_table"])
    except DatabaseError as exc:
        raise RowCompareError(str(exc)) from exc

    before_columns = {column["name"]: _column_definition(column) for column in before_info}
    after_columns = {column["name"]: _column_definition(column) for column in after_info}
    schema_changes: list[dict[str, Any]] = []
    for name in before_columns:
        if name not in after_columns:
            schema_changes.append(
                {"kind": "仅变化前存在", "column": name, "before": before_columns[name], "after": None}
            )
        elif before_columns[name] != after_columns[name]:
            schema_changes.append(
                {
                    "kind": "字段定义变化",
                    "column": name,
                    "before": before_columns[name],
                    "after": after_columns[name],
                }
            )
    for name in after_columns:
        if name not in before_columns:
            schema_changes.append(
                {"kind": "仅变化后存在", "column": name, "before": None, "after": after_columns[name]}
            )

    result["schema_changes"] = schema_changes
    result["schema_warning"] = (
        "两侧表结构存在差异；记录仍按所选唯一键匹配，字段值只比较同名共有字段，"
        "独有字段和定义变化请单独核对。"
        if schema_changes
        else None
    )
    return result


def _column_definition(column: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": str(column["type"] or "").strip().upper(),
        "not_null": bool(column["notnull"]),
        "default": column["default"],
        "primary_key": bool(column["pk"]),
    }


# Keep the conventional table-oriented name available to CLI and UI callers.
compare_table = compare_rows

__all__ = ["RowCompareError", "compare_rows", "compare_table", "describe_database"]
