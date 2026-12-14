"""SQLite 查询计划的读取与易读解释。"""
from __future__ import annotations

import re
import sqlite3
from copy import deepcopy
from typing import Any, Mapping, Sequence

from ..query_notebook import validate_parameters


_SCAN_TARGET = re.compile(r"^(SCAN|SEARCH)\s+(.+)$", re.IGNORECASE)
_INDEX_USAGE = re.compile(
    r"^(.+?)\s+USING\s+(?:(AUTOMATIC)\s+)?(?:(PARTIAL)\s+)?(?:(COVERING)\s+)?INDEX"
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


def read_only_authorizer(
    action: int,
    arg1: str | None,
    arg2: str | None,
    _database: str | None,
    _source: str | None,
) -> int:
    """拒绝查询计划中的写操作和可写 SQLite 扩展函数。"""
    allowed = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        getattr(sqlite3, "SQLITE_RECURSIVE", -1),
    }
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or arg1 or "").lower() in {"load_extension", "writefile"}:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY


def explain_query_plan(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """读取 SQLite 的 EXPLAIN QUERY PLAN 行并附加扫描与索引说明。

    函数只解释 SQL，不读取查询结果。参数按查询笔记约定使用 SQLite 命名参数。
    """
    statement = sql.strip()
    if not statement:
        raise ValueError("请输入 SQL 查询")
    bound_parameters = validate_parameters(statement, parameters)
    cursor = connection.execute(f"EXPLAIN QUERY PLAN {statement}", bound_parameters)
    rows = cursor.fetchall()
    materialized_targets_by_parent: dict[int, set[str]] = {}
    coroutine_targets_by_parent: dict[int, set[str]] = {}
    materialized_targets: set[str] = set()
    coroutine_targets: set[str] = set()
    for step_id, parent_id, _, raw_detail in rows:
        detail = str(raw_detail)
        if match := _MATERIALIZED_TARGET.match(detail):
            target = match.group(1).strip().upper()
            materialized_targets.add(target)
            materialized_targets_by_parent.setdefault(int(parent_id), set()).add(target)
        if match := _COROUTINE_TARGET.match(detail):
            target = match.group(1).strip().upper()
            coroutine_targets.add(target)
            coroutine_targets_by_parent.setdefault(int(parent_id), set()).add(target)
    steps: list[dict[str, Any]] = []
    for row in rows:
        step_id, parent_id, not_used, raw_detail = row
        detail = str(raw_detail)
        operation, table, index = _interpret_detail(detail)
        uses_index = index is not None
        is_subquery_scan = (
            operation == "SCAN" and bool(table) and bool(_SUBQUERY_TARGET.fullmatch(table))
        )
        is_materialized_scan = (
            operation == "SCAN"
            and bool(table)
            and table.upper() in materialized_targets_by_parent.get(int(parent_id), set())
        )
        is_coroutine_scan = (
            operation == "SCAN"
            and bool(table)
            and table.upper() in coroutine_targets_by_parent.get(int(parent_id), set())
        )
        has_synthetic_scan_name = (
            operation == "SCAN"
            and bool(table)
            and table.upper() in materialized_targets | coroutine_targets
        )
        has_unmatched_synthetic_scope = (
            operation == "SCAN"
            and bool(table)
            and (
                int(parent_id) in materialized_targets_by_parent
                or int(parent_id) in coroutine_targets_by_parent
            )
            and not is_materialized_scan
            and not is_coroutine_scan
        )
        is_ambiguous_synthetic_scan = (
            has_synthetic_scan_name or has_unmatched_synthetic_scope
        ) and not is_materialized_scan and not is_coroutine_scan
        is_virtual_table_scan = operation == "SCAN" and _VIRTUAL_TABLE_USAGE.search(detail) is not None
        full_scan = (
            operation == "SCAN"
            and not uses_index
            and table != "CONSTANT ROW"
            and not is_subquery_scan
            and not is_materialized_scan
            and not is_coroutine_scan
            and not is_ambiguous_synthetic_scan
            and not is_virtual_table_scan
        )
        if full_scan:
            kind = "full_scan"
            summary = f"全表扫描 {table}"
        elif is_subquery_scan:
            kind = "subquery_scan"
            summary = f"扫描子查询 {table.removeprefix('SUBQUERY ')}"
        elif is_materialized_scan:
            kind = "materialized_scan"
            summary = f"扫描暂存结果 {table}"
        elif is_coroutine_scan:
            kind = "coroutine_scan"
            summary = f"扫描协程结果 {table}"
        elif is_virtual_table_scan:
            kind = "virtual_table_scan"
            summary = f"扫描虚拟表 {table}"
        elif is_ambiguous_synthetic_scan:
            kind = "other"
            summary = detail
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
        elif detail.upper().startswith((
            "USE TEMP B-TREE FOR ORDER BY",
            "USE TEMP B-TREE FOR RIGHT PART OF ORDER BY",
        )):
            kind = "temporary_sort"
            summary = _explain_other_detail(detail)
        elif detail.upper().startswith("USE TEMP B-TREE FOR GROUP BY"):
            kind = "temporary_group"
            summary = _explain_other_detail(detail)
        elif detail.upper().startswith("USE TEMP B-TREE FOR DISTINCT"):
            kind = "temporary_distinct"
            summary = _explain_other_detail(detail)
        elif detail.upper().startswith("USE TEMP B-TREE"):
            kind = "temporary_operation"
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
    lines.append("计划反映 SQLite 选择的执行方式，不代表实际耗时；使用索引也不保证查询更快。")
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
        if name is not None and operation.upper() == "SEARCH":
            name = _strip_index_constraint(name)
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


def _strip_index_constraint(name: str) -> str:
    """Remove SQLite's trailing constraint list, including nested parentheses."""
    if not name.endswith(")"):
        return name
    depth = 0
    for opening in range(len(name) - 1, -1, -1):
        character = name[opening]
        if character == ")":
            depth += 1
        elif character == "(":
            depth -= 1
            if depth == 0:
                if opening > 0 and name[opening - 1].isspace():
                    return name[:opening].rstrip()
                return name
    return name


def _explain_other_detail(detail: str) -> str:
    upper_detail = detail.upper()
    if upper_detail.startswith((
        "USE TEMP B-TREE FOR ORDER BY",
        "USE TEMP B-TREE FOR RIGHT PART OF ORDER BY",
    )):
        return "使用临时 B 树排序结果"
    if upper_detail.startswith("USE TEMP B-TREE FOR GROUP BY"):
        return "使用临时 B 树对结果分组"
    if upper_detail.startswith("USE TEMP B-TREE FOR DISTINCT"):
        return "使用临时 B 树去除重复结果"
    if upper_detail.startswith("USE TEMP B-TREE"):
        return "SQLite 使用临时 B 树（用途未识别）"
    if upper_detail == "MULTI-INDEX OR":
        return "SQLite 为 OR 条件合并多个索引结果"
    if upper_detail.startswith("MATERIALIZE "):
        return f"SQLite 暂存子查询 {detail.removeprefix('MATERIALIZE ')}"
    return detail


__all__ = [
    "explain_query_plan",
    "format_query_plan",
    "query_plan_tree",
    "summarize_query_plan",
]
