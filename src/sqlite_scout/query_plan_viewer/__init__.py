"""SQLite 查询计划的读取与易读解释。"""
from __future__ import annotations

import re
import sqlite3
from copy import deepcopy
from typing import Any, Mapping, Sequence

from ..query_notebook import validate_parameters


_SCAN_TARGET = re.compile(r"^(SCAN|SEARCH)\s+(.+)$", re.IGNORECASE)
_INDEX_USAGE = re.compile(
    r"^(.+)\s+USING\s+(?:(AUTOMATIC)\s+)?(?:(PARTIAL)\s+)?(?:(COVERING)\s+)?INDEX"
    r"(?:\s+(.+?))?(?:\s+\([^()]*\))?$",
    re.IGNORECASE,
)
_PRIMARY_KEY_USAGE = re.compile(r"^(.+?)\s+USING\s+PRIMARY\s+KEY(?:\s+\([^()]*\))?$", re.IGNORECASE)
_INTEGER_PRIMARY_KEY_USAGE = re.compile(
    r"^(.+?)\s+USING\s+INTEGER\s+PRIMARY\s+KEY(?:\s+\([^()]*\))?$",
    re.IGNORECASE,
)
_VIRTUAL_TABLE_USAGE = re.compile(
    r"^(.+?)\s+VIRTUAL\s+TABLE\s+INDEX\s+\d+:\S*$", re.IGNORECASE
)
_SUBQUERY_TARGET = re.compile(r"^(?:SUBQUERY\s+\S+|\(SUBQUERY-\d+\))$", re.IGNORECASE)
_MATERIALIZED_TARGET = re.compile(r"^MATERIALIZE\s+(.+)$", re.IGNORECASE)
_COROUTINE_TARGET = re.compile(r"^CO-ROUTINE\s+(.+)$", re.IGNORECASE)
_LEFT_JOIN_SUFFIX = re.compile(r"\s+LEFT-JOIN$", re.IGNORECASE)
_EXPLAIN_PREFIX = re.compile(
    r"EXPLAIN(?:\s+QUERY\s+PLAN)?(?:\s+|$)", re.IGNORECASE
)


def _comment_free_sql(sql: str) -> str:
    """返回等长的无注释 SQL，保留字符串和引用标识符内容。"""

    output: list[str] = []
    index = 0
    while index < len(sql):
        char = sql[index]
        following = sql[index + 1] if index + 1 < len(sql) else ""
        if char == "-" and following == "-":
            output.extend("  ")
            index += 2
            while index < len(sql) and sql[index] not in "\r\n":
                output.append(" ")
                index += 1
            continue
        if char == "/" and following == "*":
            output.extend("  ")
            index += 2
            while index < len(sql):
                if sql[index : index + 2] == "*/":
                    output.extend("  ")
                    index += 2
                    break
                output.append("\n" if sql[index] in "\r\n" else " ")
                index += 1
            continue
        if char in ("'", '"', "`", "["):
            closing = "]" if char == "[" else char
            output.append(char)
            index += 1
            while index < len(sql):
                quoted_char = sql[index]
                output.append(quoted_char)
                index += 1
                if quoted_char == closing:
                    if closing != "]" and index < len(sql) and sql[index] == closing:
                        output.append(sql[index])
                        index += 1
                        continue
                    break
            continue
        output.append(char)
        index += 1
    return "".join(output)


def _strip_sql_comments(sql: str) -> str:
    """移除 SQL 注释，但保留字符串和引用标识符中的注释字符。"""

    return _comment_free_sql(sql).strip().lstrip("\ufeff").strip()


def normalize_query_plan_sql(sql: str) -> tuple[str, bool]:
    """归一化查询计划输入并返回 ``(查询主体, 是否带 EXPLAIN)``。"""

    if not isinstance(sql, str):
        raise TypeError("SQL 查询必须是文本")
    comment_free = _comment_free_sql(sql)
    leading = re.match(r"(?:\ufeff|\s)*", comment_free)
    start = leading.end() if leading else 0
    candidate = comment_free[start:]
    original_candidate = sql[start:]
    explain_prefix = _EXPLAIN_PREFIX.match(candidate)
    if explain_prefix is None:
        statement = _strip_sql_comments(original_candidate)
        return statement, False
    body_start = explain_prefix.end()
    statement = _strip_sql_comments(original_candidate[body_start:])
    return statement, True


def explain_query_plan(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """读取 SQLite 的 EXPLAIN QUERY PLAN 行并附加扫描与索引说明。

    函数只解释 SQL，不读取查询结果。参数按查询笔记约定使用 SQLite 命名参数。
    """
    statement, _had_explain = normalize_query_plan_sql(sql)
    if not statement:
        raise ValueError("请输入 SQL 查询")
    bound_parameters = validate_parameters(statement, parameters)
    cursor = connection.execute(f"EXPLAIN QUERY PLAN {statement}", bound_parameters)
    rows = cursor.fetchall()
    materialized_targets = {
        match.group(1).strip().upper()
        for row in rows
        if (match := _MATERIALIZED_TARGET.match(str(row[3]))) is not None
    }
    coroutine_targets = {
        match.group(1).strip().upper()
        for row in rows
        if (match := _COROUTINE_TARGET.match(str(row[3]))) is not None
    }
    steps: list[dict[str, Any]] = []
    for row in rows:
        step_id, parent_id, not_used, raw_detail = row
        detail = str(raw_detail)
        operation, table, index = _interpret_detail(detail)
        uses_index = index is not None
        is_subquery_scan = (
            operation == "SCAN" and bool(table) and bool(_SUBQUERY_TARGET.fullmatch(table))
        )
        is_coroutine_scan = (
            operation == "SCAN" and bool(table) and table.upper() in coroutine_targets
        )
        is_materialized_scan = (
            operation == "SCAN" and bool(table) and table.upper() in materialized_targets
        )
        is_virtual_table_scan = operation == "SCAN" and _VIRTUAL_TABLE_USAGE.search(detail) is not None
        full_scan = (
            operation == "SCAN"
            and not uses_index
            and table != "CONSTANT ROW"
            and not is_subquery_scan
            and not is_coroutine_scan
            and not is_materialized_scan
            and not is_virtual_table_scan
        )
        if full_scan:
            kind = "full_scan"
            summary = f"全表扫描 {table}"
        elif is_subquery_scan or is_coroutine_scan:
            kind = "subquery_scan"
            summary = f"扫描子查询 {table.removeprefix('SUBQUERY ')}"
        elif is_materialized_scan:
            kind = "materialized_scan"
            summary = f"扫描暂存结果 {table}"
        elif is_virtual_table_scan:
            kind = "virtual_table_scan"
            summary = f"扫描虚拟表 {table}"
        elif operation == "SCAN" and table == "CONSTANT ROW":
            kind = "constant_row"
            summary = "读取常量行"
        elif operation == "SEARCH" and uses_index:
            kind = "index_search"
            summary = f"通过索引 {index} 检索 {table}"
        elif operation == "SCAN" and uses_index:
            kind = "index_scan"
            summary = f"扫描索引 {index}（{table}）"
        elif operation == "SEARCH":
            kind = "search"
            summary = f"检索 {table}"
        elif detail.upper().startswith("USE TEMP B-TREE"):
            kind = "temporary_sort"
            summary = _explain_other_detail(detail)
        elif detail.upper() == "MULTI-INDEX OR":
            kind = "multi_index_or"
            summary = _explain_other_detail(detail)
        elif detail.upper().startswith("MATERIALIZE "):
            kind = "materialize"
            summary = _explain_other_detail(detail)
        else:
            kind = "other"
            summary = _explain_other_detail(detail)
        steps.append(
            {
                "id": int(step_id),
                "parent": int(parent_id),
                "notused": int(not_used),
                "detail": detail,
                "operation": operation,
                "table": table,
                "index": index,
                "uses_index": uses_index,
                "full_scan": full_scan,
                "kind": kind,
                "summary": summary,
                "explanation": summary,
                "children": [],
            }
        )
    _attach_children(steps)
    _annotate_join_steps(steps)
    return steps


def query_plan_tree(steps: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """将 EXPLAIN QUERY PLAN 的平面步骤整理为父子树，保留每步的原始 detail。"""
    by_id: dict[int, dict[str, Any]] = {}
    nodes: list[dict[str, Any]] = []
    for step in steps:
        node = {key: deepcopy(value) for key, value in step.items() if key != "children"}
        node["children"] = []
        nodes.append(node)
        by_id[int(node["id"])] = node

    roots: list[dict[str, Any]] = []
    for node in nodes:
        parent = by_id.get(int(node["parent"]))
        if parent is None or parent is node:
            roots.append(node)
        else:
            parent["children"].append(node)
    return roots


def _attach_children(steps: list[dict[str, Any]]) -> None:
    """在平面结果中保留子节点编号，供不需要复制树结构的调用方使用。"""
    children: dict[int, list[int]] = {}
    ids = {int(step["id"]) for step in steps}
    for step in steps:
        parent = int(step["parent"])
        step_id = int(step["id"])
        if parent in ids and parent != step_id:
            children.setdefault(parent, []).append(step_id)
    for step in steps:
        step["children"] = children.get(int(step["id"]), [])


def _annotate_join_steps(steps: list[dict[str, Any]]) -> None:
    by_id = {int(step["id"]): step for step in steps}
    accesses_by_parent: dict[int, list[dict[str, Any]]] = {}
    for step in steps:
        if step.get("operation") in {"SCAN", "SEARCH"} and step.get("table"):
            accesses_by_parent.setdefault(int(step["parent"]), []).append(step)

    for parent_id, accesses in accesses_by_parent.items():
        parent = by_id.get(parent_id)
        if len(accesses) < 2 or (
            parent is not None and str(parent["detail"]).upper() == "MULTI-INDEX OR"
        ):
            continue
        total = len(accesses)
        for position, step in enumerate(accesses, start=1):
            step["join_order"] = position
            step["join_total"] = total
            step["join_algorithm"] = "nested_loop"
            step["join_type"] = (
                "LEFT JOIN" if step["detail"].upper().endswith(" LEFT-JOIN") else None
            )
            join_label = f"连接步骤 {position}/{total}"
            if step["join_type"] == "LEFT JOIN":
                join_label += "（左连接）"
            step["summary"] = f"{join_label}：{step['summary']}"
            step["explanation"] = step["summary"]


def summarize_query_plan(steps: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """汇总计划是否使用索引、全表扫描表名和使用的索引名。"""
    indexes = list(dict.fromkeys(str(step["index"]) for step in steps if step.get("index")))
    scanned_tables = list(
        dict.fromkeys(str(step["table"]) for step in steps if step.get("full_scan") and step.get("table"))
    )
    join_groups: dict[int, list[Mapping[str, Any]]] = {}
    for step in steps:
        if step.get("join_order"):
            join_groups.setdefault(int(step["parent"]), []).append(step)
    joins = [
        {
            "algorithm": "nested_loop",
            "step_ids": [int(step["id"]) for step in group],
            "tables": [str(step["table"]) for step in group],
        }
        for group in join_groups.values()
    ]
    if scanned_tables and indexes:
        headline = "查询使用了索引，同时包含全表扫描"
    elif scanned_tables:
        headline = "查询包含全表扫描"
    elif indexes:
        headline = "查询使用了索引"
    else:
        headline = "计划中没有识别到索引或全表扫描"
    return {
        "uses_index": bool(indexes),
        "full_scan": bool(scanned_tables),
        "indexes": indexes,
        "scanned_tables": scanned_tables,
        "joins": joins,
        "headline": headline,
    }


def format_query_plan(steps: Sequence[Mapping[str, Any]]) -> str:
    """生成 CLI 可直接展示的简体中文计划摘要。"""
    if not steps:
        return "（SQLite 未返回查询计划步骤）"
    overview = summarize_query_plan(steps)
    lines = [overview["headline"]]
    if overview["scanned_tables"]:
        lines.append("全表扫描：" + "、".join(overview["scanned_tables"]))
    if overview["indexes"]:
        lines.append("使用索引：" + "、".join(overview["indexes"]))
    lines.extend(f"- {step['summary']}：{step['detail']}" for step in steps)
    return "\n".join(lines)


def _interpret_detail(detail: str) -> tuple[str | None, str | None, str | None]:
    match = _SCAN_TARGET.match(detail)
    if match is None:
        return None, None, None
    operation, target = match.groups()
    target = target.strip()
    target = _LEFT_JOIN_SUFFIX.sub("", target).strip()
    if operation.upper() == "SCAN" and (virtual_match := _VIRTUAL_TABLE_USAGE.match(target)):
        return operation.upper(), virtual_match.group(1).strip(), None
    index_match = _INDEX_USAGE.match(target)
    if index_match is not None:
        table, automatic, partial, _, name = index_match.groups()
        name = name.strip() if name and not name.strip().startswith("(") else None
        if name is None and not automatic:
            return operation.upper(), target, None
        index = (name or "自动索引").strip().strip('"`[]')
        if automatic and partial:
            index = f"自动部分索引（{index}）" if name else "自动部分索引"
        elif automatic and name:
            index = f"自动索引（{index}）"
        return operation.upper(), table.strip(), index
    primary_key_match = _PRIMARY_KEY_USAGE.match(target)
    if primary_key_match is not None:
        return operation.upper(), primary_key_match.group(1).strip(), "PRIMARY KEY"
    integer_primary_key_match = _INTEGER_PRIMARY_KEY_USAGE.match(target)
    if integer_primary_key_match is not None:
        return operation.upper(), integer_primary_key_match.group(1).strip(), "INTEGER PRIMARY KEY"
    return operation.upper(), target, None


def _explain_other_detail(detail: str) -> str:
    upper_detail = detail.upper()
    if upper_detail.startswith("USE TEMP B-TREE FOR ORDER BY"):
        return "使用临时 B 树排序结果"
    if upper_detail.startswith("USE TEMP B-TREE FOR GROUP BY"):
        return "使用临时 B 树对结果分组"
    if upper_detail.startswith("USE TEMP B-TREE FOR DISTINCT"):
        return "使用临时 B 树去除重复结果"
    if upper_detail.startswith("USE TEMP B-TREE"):
        return "使用临时 B 树整理结果"
    if upper_detail == "MULTI-INDEX OR":
        return "SQLite 为 OR 条件合并多个索引结果"
    if upper_detail.startswith("MATERIALIZE "):
        return f"SQLite 暂存子查询 {detail.removeprefix('MATERIALIZE ')}"
    return detail


__all__ = [
    "explain_query_plan",
    "format_query_plan",
    "normalize_query_plan_sql",
    "query_plan_tree",
    "summarize_query_plan",
]
