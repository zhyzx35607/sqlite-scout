"""按字段分组并计算 SQLite 汇总指标。"""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

from ..db import DatabaseError, QueryResult


def run_group_summary(
    connection: sqlite3.Connection,
    table: str,
    group_by: Sequence[str],
    metrics: Sequence[Mapping[str, Any]],
) -> tuple[str, QueryResult]:
    """执行一至两个字段的分组汇总，返回展示结果对应的 SQL 和完整数据。"""
    table_columns = _columns(connection, table)
    groups = list(group_by)
    if len(groups) not in (1, 2):
        raise DatabaseError("分组字段必须选择一至两个")
    if any(not isinstance(name, str) for name in groups):
        raise DatabaseError("分组字段名称无效")
    if len(set(groups)) != len(groups):
        raise DatabaseError("分组字段不能重复")
    for name in groups:
        _require_column(name, table_columns, "分组")
    group_names = set(groups)

    if not metrics:
        raise DatabaseError("请至少选择一项汇总指标")
    expressions: list[str] = []
    labels: set[str] = set()
    for metric in metrics:
        if not isinstance(metric, Mapping):
            raise DatabaseError("汇总指标格式无效")
        operation = metric.get("operation")
        field = metric.get("field")
        if not isinstance(operation, str):
            raise DatabaseError("汇总方式必须是 count、count_non_null、sum 或 avg")
        if operation == "count":
            if field:
                raise DatabaseError("记录数统计不需要指定字段")
            expression = "COUNT(*)"
            label = metric.get("label") or "记录数"
        elif operation in {"count_non_null", "sum", "avg"}:
            if not isinstance(field, str) or not field:
                raise DatabaseError("该汇总指标需要指定字段")
            _require_column(field, table_columns, "汇总")
            quoted_field = _quote(field)
            if operation == "count_non_null":
                expression = f"COUNT({quoted_field})"
                default_label = f"非空计数（{field}）"
            elif operation == "sum":
                expression = f"SUM({quoted_field})"
                default_label = f"合计（{field}）"
            else:
                expression = f"AVG({quoted_field})"
                default_label = f"平均值（{field}）"
            label = metric.get("label") or default_label
        else:
            raise DatabaseError("汇总方式必须是 count、count_non_null、sum 或 avg")

        if not isinstance(label, str) or not label.strip():
            raise DatabaseError("汇总列名称不能为空")
        label = label.strip()
        if label in group_names:
            raise DatabaseError(f"汇总列名称与分组字段重复：{label}")
        if label in labels:
            raise DatabaseError(f"汇总列名称重复：{label}")
        labels.add(label)
        expressions.append(f"{expression} AS {_quote(label)}")

    quoted_groups = [_quote(name) for name in groups]
    sql = (
        f"SELECT {', '.join([*quoted_groups, *expressions])} "
        f"FROM {_quote(table)} GROUP BY {', '.join(quoted_groups)} "
        f"ORDER BY {', '.join(str(index) for index in range(1, len(groups) + 1))}"
    )
    try:
        cursor = connection.execute(sql)
        result = QueryResult(
            columns=[str(description[0]) for description in (cursor.description or [])],
            rows=[list(row) for row in cursor.fetchall()],
        )
    except sqlite3.Error as exc:
        raise DatabaseError(f"分组汇总失败：{exc}") from exc
    return sql, result


def _columns(connection: sqlite3.Connection, table: str) -> list[str]:
    if not isinstance(table, str) or not table or "\x00" in table:
        raise DatabaseError("无效的表名")
    try:
        relation = connection.execute(
            "SELECT type FROM sqlite_master WHERE name = ?", (table,)
        ).fetchone()
        if relation is None or relation[0] not in {"table", "view"} or table.startswith("sqlite_"):
            raise DatabaseError(f"找不到表：{table}")
        rows = connection.execute(f"PRAGMA table_info({_quote(table)})").fetchall()
    except sqlite3.Error as exc:
        raise DatabaseError(f"读取表结构失败：{exc}") from exc
    if not rows:
        raise DatabaseError(f"表没有可汇总的字段：{table}")
    return [str(row[1]) for row in rows]


def _require_column(name: Any, available: list[str], role: str) -> None:
    if not isinstance(name, str) or name not in available:
        raise DatabaseError(f"找不到{role}字段：{name}")


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


__all__ = ["run_group_summary"]
