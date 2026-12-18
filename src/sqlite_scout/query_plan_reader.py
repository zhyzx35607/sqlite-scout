"""读取 SQLite 查询计划并生成终端和 Markdown 展示。"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any, Mapping, Sequence

from .db import DatabaseError, SQLiteReader
from .query_plan_viewer import explain_query_plan, normalize_query_plan_sql


_WRITE_ACTION_NAMES = (
    "SQLITE_ALTER_TABLE",
    "SQLITE_ANALYZE",
    "SQLITE_ATTACH",
    "SQLITE_CREATE_INDEX",
    "SQLITE_CREATE_TABLE",
    "SQLITE_CREATE_TEMP_INDEX",
    "SQLITE_CREATE_TEMP_TABLE",
    "SQLITE_CREATE_TEMP_TRIGGER",
    "SQLITE_CREATE_TEMP_VIEW",
    "SQLITE_CREATE_TRIGGER",
    "SQLITE_CREATE_VIEW",
    "SQLITE_CREATE_VTABLE",
    "SQLITE_DELETE",
    "SQLITE_DETACH",
    "SQLITE_DROP_INDEX",
    "SQLITE_DROP_TABLE",
    "SQLITE_DROP_TEMP_INDEX",
    "SQLITE_DROP_TEMP_TABLE",
    "SQLITE_DROP_TEMP_TRIGGER",
    "SQLITE_DROP_TEMP_VIEW",
    "SQLITE_DROP_TRIGGER",
    "SQLITE_DROP_VIEW",
    "SQLITE_DROP_VTABLE",
    "SQLITE_INSERT",
    "SQLITE_REINDEX",
    "SQLITE_SAVEPOINT",
    "SQLITE_TRANSACTION",
    "SQLITE_UPDATE",
)
_WRITE_ACTIONS = frozenset(
    getattr(sqlite3, name) for name in _WRITE_ACTION_NAMES if hasattr(sqlite3, name)
)
_WRITE_STATEMENTS = {"ALTER", "ATTACH", "CREATE", "DELETE", "DETACH", "DROP", "INSERT", "REINDEX", "REPLACE", "UPDATE", "VACUUM"}
_STATEMENT_KEYWORDS = _WRITE_STATEMENTS | {"SELECT", "VALUES"}
_ROWID_SEARCH = re.compile(r"\bUSING\s+INTEGER\s+PRIMARY\s+KEY\s*\([^)]*\browid\b", re.IGNORECASE)


def read_sql_file(path: str | Path) -> str:
    """以 UTF-8 读取 SQL 文件。"""
    sql_path = Path(path).expanduser()
    try:
        return sql_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise DatabaseError(f"SQL 文件不是有效的 UTF-8 文本：{sql_path}") from exc
    except OSError as exc:
        raise DatabaseError(f"无法读取 SQL 文件：{sql_path}：{exc}") from exc


def read_query_plan(
    reader: SQLiteReader,
    sql: str,
    parameters: Mapping[str, Any] | None = None,
    *,
    referenced_tables: set[str] | None = None,
) -> list[dict[str, Any]]:
    """只读编译计划，可同时收集 SQLite 授权回调确认的基表名称。"""
    statement, _had_explain = normalize_query_plan_sql(sql)
    if not statement:
        raise DatabaseError("SQL 文件中没有可分析的查询")
    if _is_write_statement(statement):
        raise DatabaseError("查询计划命令只支持只读 SQL，不能分析写入语句")

    saw_disallowed_action = False

    def authorize(
        action: int,
        argument_one: str | None,
        argument_two: str | None,
        database: str | None,
        source: str | None,
    ) -> int:
        nonlocal saw_disallowed_action
        if action in _WRITE_ACTIONS or action == sqlite3.SQLITE_PRAGMA:
            saw_disallowed_action = True
            return sqlite3.SQLITE_DENY
        if (
            referenced_tables is not None
            and action == sqlite3.SQLITE_READ
            and database in (None, "main")
            and argument_one
        ):
            referenced_tables.add(argument_one)
        return sqlite3.SQLITE_OK

    connection = reader.connection
    connection.set_authorizer(authorize)
    try:
        return explain_query_plan(connection, statement, parameters)
    except sqlite3.Error as exc:
        if saw_disallowed_action:
            raise DatabaseError("查询计划命令不支持写入语句或 PRAGMA") from exc
        raise DatabaseError(f"读取查询计划失败：{exc}") from exc
    except ValueError as exc:
        raise DatabaseError(str(exc)) from exc
    finally:
        connection.set_authorizer(None)


def format_raw_query_plan(steps: Sequence[Mapping[str, Any]]) -> str:
    """保留 SQLite 返回的四列原始计划行。"""
    lines = ["id\tparent\tnotused\tdetail"]
    lines.extend(
        f"{step['id']}\t{step['parent']}\t{step['notused']}\t{step['detail']}"
        for step in steps
    )
    return "\n".join(lines)


def format_query_plan_interpretation(steps: Sequence[Mapping[str, Any]]) -> str:
    """用中文解释 SCAN、SEARCH、临时 B 树及其他计划步骤。"""
    if not steps:
        return "SQLite 未返回查询计划步骤。"

    lines: list[str] = []
    has_non_full_scan = False
    for step in steps:
        operation = step.get("operation")
        table = str(step.get("table") or "目标")
        index = str(step.get("index") or "")
        detail = str(step.get("detail") or "")
        if operation == "SCAN":
            if step.get("full_scan"):
                explanation = f"SCAN 全表扫描 {table}，是否合适取决于查询和数据规模"
            else:
                has_non_full_scan = True
                if step.get("uses_index"):
                    index_kind = "覆盖索引" if "COVERING INDEX" in detail.upper() else "索引"
                    explanation = f"SCAN 索引扫描 {table}，使用{index_kind} {index}"
                else:
                    explanation = f"SCAN 扫描 {table}，这种扫描本身不一定表示查询有问题"
        elif operation == "SEARCH":
            if _ROWID_SEARCH.search(detail):
                explanation = f"SEARCH 通过 rowid 检索 {table}"
            elif index.startswith("自动"):
                explanation = f"SEARCH 索引查找 {table}，通过{index}检索"
            elif index:
                index_kind = "覆盖索引" if "COVERING INDEX" in detail.upper() else "索引"
                explanation = f"SEARCH 索引查找 {table}，使用{index_kind} {index}"
            else:
                explanation = f"SEARCH 按条件检索 {table}"
        elif step.get("kind") == "temporary_sort":
            explanation = str(step.get("summary") or detail)
        else:
            explanation = str(step.get("summary") or detail)
        lines.append(f"- {explanation}")

    if has_non_full_scan:
        lines.append("SCAN 表示扫描相关数据，是否合适取决于查询和数据规模。")
    return "\n".join(lines)


def format_query_plan_indexes(
    related_indexes: Mapping[str, Sequence[Mapping[str, Any]]],
    steps: Sequence[Mapping[str, Any]],
) -> str:
    """列出查询涉及基表的真实索引，不根据扫描提示猜测优化结论。"""
    if not related_indexes:
        return "未识别到可读取索引元数据的用户基表，请结合 SQLite 原始计划查看。"

    lines: list[str] = []
    origins = {"c": "显式创建", "u": "唯一约束", "pk": "主键约束"}
    for table, indexes in related_indexes.items():
        lines.append(f"表：{table}")
        if not indexes:
            lines.append("- 未声明独立索引；请结合原始计划确认 SQLite 实际采取的访问方式。")
        for index in indexes:
            name = str(index["name"])
            terms = index["columns"]
            columns = [
                str(term["name"]) if term["name"] is not None else (
                    "rowid" if term["cid"] == -1 else "表达式（未解析）" if term["cid"] == -2
                    else f"未知键项（cid={term['cid']}）"
                )
                for term in terms
            ]
            usages = []
            for step in steps:
                detail = str(step.get("detail") or "")
                if not any(
                    detail.endswith(f"{marker}{name}")
                    or f"{marker}{name} (" in detail
                    or detail.endswith(f"{marker}{name} LEFT-JOIN")
                    for marker in (" USING INDEX ", " USING COVERING INDEX ")
                ):
                    continue
                operation = "索引扫描" if step.get("operation") == "SCAN" else "索引查找"
                usages.append(f"{operation}，步骤 {step['id']}")
            status = "明确使用（" + "；".join(usages) + "）" if usages else "未明确列出"
            origin = str(index["origin"])
            lines.append(
                f"- {name}；字段顺序：{', '.join(columns) or '无法可靠解析'}；"
                f"唯一：{'是' if index['unique'] else '否'}；部分：{'是' if index['partial'] else '否'}；"
                f"来源：{origins.get(origin, origin)}；计划：{status}"
            )
            attributes = [
                f"第 {term['seqno'] + 1} 项 {column} "
                f"{'DESC' if term['descending'] else 'ASC'} COLLATE {term['collation'] or '未知'}"
                for term, column in zip(terms, columns)
            ]
            if attributes:
                lines.append("  键项：" + "；".join(attributes))
            lines.append("  原始定义：" + (index["sql"] or "SQLite 内部索引，无独立 CREATE INDEX 语句"))
    lines.append("仅展示现有索引；计划未明确列出不代表索引无用，不据此自动建议建索引或改写 SQL。")
    return "\n".join(lines)


def render_query_plan_markdown(
    sql: str,
    steps: Sequence[Mapping[str, Any]],
    related_indexes: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> str:
    """生成包含 SQL、原始计划、中文解读及相关索引的 Markdown 报告。"""
    sections = [
            "# SQLite 查询计划",
            "",
            "## SQL",
            "",
            _code_block("sql", sql.rstrip("\r\n")),
            "",
            "## SQLite 原始计划",
            "",
            _code_block("text", format_raw_query_plan(steps)),
            "",
            "## 中文解读",
            "",
            format_query_plan_interpretation(steps),
            "",
    ]
    if related_indexes is not None:
        sections.extend([
            "## 相关索引",
            "",
            _code_block("text", format_query_plan_indexes(related_indexes, steps)),
            "",
        ])
    return "\n".join(sections)


def write_query_plan_markdown(
    destination: str | Path,
    sql: str,
    steps: Sequence[Mapping[str, Any]],
    related_indexes: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> Path:
    """将查询计划报告保存为 UTF-8 Markdown。"""
    path = Path(destination).expanduser().resolve()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_query_plan_markdown(sql, steps, related_indexes), encoding="utf-8")
    except OSError as exc:
        raise DatabaseError(f"写入 Markdown 报告失败：{path}：{exc}") from exc
    return path


def _is_write_statement(sql: str) -> bool:
    keywords = _top_level_keywords(sql)
    if not keywords:
        return False
    if keywords[0] != "WITH":
        return keywords[0] in _WRITE_STATEMENTS
    return next((word for word in keywords[1:] if word in _STATEMENT_KEYWORDS), "") in _WRITE_STATEMENTS


def _top_level_keywords(sql: str) -> list[str]:
    """提取不在注释、引号或括号内的 SQL 关键字。"""
    words: list[str] = []
    depth = 0
    index = 0
    while index < len(sql):
        char = sql[index]
        following = sql[index + 1] if index + 1 < len(sql) else ""
        if char == "-" and following == "-":
            index += 2
            while index < len(sql) and sql[index] not in "\r\n":
                index += 1
        elif char == "/" and following == "*":
            index += 2
            while index < len(sql) and sql[index : index + 2] != "*/":
                index += 1
            index = min(index + 2, len(sql))
        elif char in ("'", '"', "`", "["):
            closing = "]" if char == "[" else char
            index += 1
            while index < len(sql):
                if sql[index] == closing:
                    if closing != "]" and index + 1 < len(sql) and sql[index + 1] == closing:
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
        elif char == "(":
            depth += 1
            index += 1
        elif char == ")":
            depth = max(0, depth - 1)
            index += 1
        elif depth == 0 and (char.isalpha() or char == "_"):
            start = index
            index += 1
            while index < len(sql) and (sql[index].isalnum() or sql[index] in "_$"):
                index += 1
            words.append(sql[start:index].upper())
        else:
            index += 1
    return words


def _code_block(language: str, content: str) -> str:
    longest_backtick_run = max((len(match.group()) for match in re.finditer(r"`+", content)), default=0)
    fence = "`" * max(3, longest_backtick_run + 1)
    return f"{fence}{language}\n{content}\n{fence}"


__all__ = [
    "format_query_plan_interpretation",
    "format_raw_query_plan",
    "read_query_plan",
    "read_sql_file",
    "render_query_plan_markdown",
    "write_query_plan_markdown",
]
