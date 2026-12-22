"""只读比较两个 SQLite 数据库的表、字段和索引结构。"""
from __future__ import annotations

import csv
import html
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import quote


class SchemaCompareError(RuntimeError):
    """可直接展示给用户的结构比较错误。"""


def describe_database(database: str | Path) -> dict[str, Any]:
    """读取数据库结构元信息，可用于网页中的数据库选择器。"""
    path = _resolve_database(database)
    connection = _open_database(path)
    try:
        return {
            "path": str(path),
            "tables": [
                {
                    "name": name,
                    "columns": _table_columns(connection, name),
                    "indexes": _table_indexes(connection, name),
                }
                for name in _table_names(connection)
            ],
        }
    except sqlite3.Error as exc:
        raise SchemaCompareError(f"读取数据库结构失败：{exc}") from exc
    finally:
        connection.close()


def compare_databases(
    before: str | Path,
    after: str | Path,
    tables: Sequence[str] | None = None,
) -> dict[str, Any]:
    """只读比较两个 SQLite 文件中的表、字段、声明类型和索引。"""
    before_path = _resolve_database(before)
    after_path = _resolve_database(after)
    before_db = _open_database(before_path)
    try:
        after_db = _open_database(after_path)
    except Exception:
        before_db.close()
        raise

    try:
        before_names = _table_names(before_db)
        after_names = _table_names(after_db)
        available_names = set(before_names) | set(after_names)
        if tables is None:
            selected_names = available_names
        else:
            requested_names = set(tables)
            if not requested_names or "" in requested_names:
                raise SchemaCompareError("请至少指定一个非空表名。")
            missing_names = requested_names - available_names
            if missing_names:
                missing_text = "、".join(sorted(missing_names))
                raise SchemaCompareError(f"两份数据库中均不存在指定表：{missing_text}")
            selected_names = requested_names

        comparisons = []
        for name in sorted(selected_names):
            before_exists = name in before_names
            after_exists = name in after_names
            before_columns = _table_columns(before_db, name) if before_exists else []
            after_columns = _table_columns(after_db, name) if after_exists else []
            before_indexes = _table_indexes(before_db, name) if before_exists else []
            after_indexes = _table_indexes(after_db, name) if after_exists else []
            column_changes = _compare_named_items(
                before_columns, after_columns, "name", "字段", _column_signature
            )
            column_order_change = _column_order_change(before_columns, after_columns)
            index_changes = _compare_named_items(
                before_indexes, after_indexes, "name", "索引", _index_signature
            )
            if not before_exists:
                status = "新增表"
            elif not after_exists:
                status = "删除表"
            elif (column_changes or column_order_change) and index_changes:
                status = "字段和索引变化"
            elif column_changes:
                status = "字段变化"
            elif column_order_change:
                status = "字段顺序变化"
            elif index_changes:
                status = "索引变化"
            else:
                status = "无结构变化"
            comparisons.append(
                {
                    "name": name,
                    "status": status,
                    "before_exists": before_exists,
                    "after_exists": after_exists,
                    "before_columns": before_columns,
                    "after_columns": after_columns,
                    "column_changes": column_changes,
                    "column_order_change": column_order_change,
                    "before_indexes": before_indexes,
                    "after_indexes": after_indexes,
                    "index_changes": index_changes,
                }
            )
        return {"before": str(before_path), "after": str(after_path), "tables": comparisons}
    except sqlite3.Error as exc:
        raise SchemaCompareError(f"读取数据库结构失败：{exc}") from exc
    finally:
        before_db.close()
        after_db.close()


def format_summary(result: dict[str, Any]) -> str:
    """生成适合终端审阅的简体中文结构差异报告。"""
    tables = result["tables"]
    added = sum(table["status"] == "新增表" for table in tables)
    deleted = sum(table["status"] == "删除表" for table in tables)
    changed = sum(table["status"] not in {"新增表", "删除表", "无结构变化"} for table in tables)
    unchanged = sum(table["status"] == "无结构变化" for table in tables)
    lines = [
        "SQLite 表结构对比",
        f"对比前：{result['before']}",
        f"对比后：{result['after']}",
        f"表：新增 {added}，删除 {deleted}，结构变化 {changed}，无变化 {unchanged}",
    ]
    for table in tables:
        if table["status"] == "无结构变化":
            continue
        lines.append(f"\n【{table['status']}】{table['name']}")
        for change in table["column_changes"]:
            old = _column_text(change["before"]) if change["before"] else "—"
            new = _column_text(change["after"]) if change["after"] else "—"
            lines.append(f"  {change['status']}：{change['name']}：{old} → {new}")
        order_change = table["column_order_change"]
        if order_change:
            lines.append(
                "  字段顺序变化："
                f"{', '.join(order_change['before'])} → {', '.join(order_change['after'])}"
            )
        for change in table["index_changes"]:
            old = _index_text(change["before"]) if change["before"] else "—"
            new = _index_text(change["after"]) if change["after"] else "—"
            lines.append(f"  {change['status']}：{change['name']}：{old} → {new}")
    if added + deleted + changed == 0:
        lines.append("\n两个数据库的表结构一致。")
    return "\n".join(lines)


def format_report(result: dict[str, Any]) -> str:
    """生成适合终端输出的报告（与 ``format_summary`` 等价）。"""
    return format_summary(result)


def render_html(result: dict[str, Any]) -> str:
    """生成可离线查看的 HTML 报告字符串。"""
    changed_tables = [table for table in result["tables"] if table["status"] != "无结构变化"]
    sections = []
    for table in changed_tables:
        rows = []
        for change in table["column_changes"]:
            rows.append(
                "<tr><td>字段</td><td>"
                f"{_esc(change['status'])}</td><td>{_esc(change['name'])}</td><td>"
                f"{_esc(_column_text(change['before']) if change['before'] else '—')}</td><td>"
                f"{_esc(_column_text(change['after']) if change['after'] else '—')}</td></tr>"
            )
        order_change = table["column_order_change"]
        if order_change:
            rows.append(
                "<tr><td>字段</td><td>字段顺序变化</td><td>字段顺序</td><td>"
                f"{_esc(', '.join(order_change['before']))}</td><td>"
                f"{_esc(', '.join(order_change['after']))}</td></tr>"
            )
        for change in table["index_changes"]:
            rows.append(
                "<tr><td>索引</td><td>"
                f"{_esc(change['status'])}</td><td>{_esc(change['name'])}</td><td>"
                f"{_esc(_index_text(change['before']) if change['before'] else '—')}</td><td>"
                f"{_esc(_index_text(change['after']) if change['after'] else '—')}</td></tr>"
            )
        if not rows:
            # 空表的新增/删除同样要展示完整状态。
            rows.append(f"<tr><td>表</td><td>{_esc(table['status'])}</td><td>{_esc(table['name'])}</td><td>—</td><td>—</td></tr>")
        sections.append(
            f"<section><h2>{_esc(table['status'])}：{_esc(table['name'])}</h2>"
            "<table><thead><tr><th>对象</th><th>变化</th><th>名称</th><th>对比前</th><th>对比后</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></section>"
        )
    body = "".join(sections) if sections else "<p class=empty>两个数据库的表结构一致。</p>"
    total = len(changed_tables)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SQLite 表结构对比报告</title><style>
body{{font:15px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#17212b;background:#f7f9fb}}
h1{{font-size:1.8rem}}h2{{font-size:1.2rem;margin:0 0 .6rem}}section{{background:white;border:1px solid #dce3ea;border-radius:8px;padding:1rem;margin:1rem 0}}
.meta,.empty{{color:#5c6873}}table{{border-collapse:collapse;width:100%;font-size:.93rem}}th,td{{border:1px solid #d9e0e7;padding:.45rem .55rem;text-align:left;vertical-align:top;overflow-wrap:anywhere}}th{{background:#f0f4f7}}
</style></head><body><h1>SQLite 表结构对比报告</h1>
<p class="meta">对比前：{_esc(result['before'])}<br>对比后：{_esc(result['after'])}<br>结构变化的表：{total}</p>
{body}<p class="meta">报告在本地生成；两个源数据库均以只读模式打开。</p></body></html>"""


def write_html(result: dict[str, Any], destination: str | Path) -> Path:
    """将离线 HTML 报告写入指定路径。"""
    path = _report_path(result, destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html(result), encoding="utf-8")
    return path


def write_csv(result: dict[str, Any], destination: str | Path) -> Path:
    """导出表、字段和索引的结构差异，每项差异各占一行。"""
    path = _report_path(result, destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["对象", "表", "名称", "变化", "对比前", "对比后"])
        for table in result["tables"]:
            if table["status"] in {"新增表", "删除表"}:
                writer.writerow(["表", table["name"], table["name"], table["status"], "存在" if table["before_exists"] else "不存在", "存在" if table["after_exists"] else "不存在"])
            for change in table["column_changes"]:
                writer.writerow(["字段", table["name"], change["name"], change["status"], _json(change["before"]), _json(change["after"])])
            order_change = table["column_order_change"]
            if order_change:
                writer.writerow(["字段", table["name"], "字段顺序", "字段顺序变化", ", ".join(order_change["before"]), ", ".join(order_change["after"])])
            for change in table["index_changes"]:
                writer.writerow(["索引", table["name"], change["name"], change["status"], _json(change["before"]), _json(change["after"])])
    return path


def _resolve_database(database: str | Path) -> Path:
    path = Path(database).expanduser().resolve()
    if not path.exists():
        raise SchemaCompareError(f"找不到数据库文件：{path}")
    if not path.is_file():
        raise SchemaCompareError(f"数据库路径不是文件：{path}")
    return path


def _open_database(path: Path) -> sqlite3.Connection:
    uri = f"file:{quote(path.as_posix(), safe='/:')}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
        connection.execute("PRAGMA query_only = ON")
        connection.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        return connection
    except sqlite3.Error as exc:
        if "connection" in locals():
            connection.close()
        raise SchemaCompareError(f"无法以只读方式打开数据库 {path}：{exc}") from exc


def _table_names(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*' ORDER BY name"
    ).fetchall()
    return [str(row[0]) for row in rows]


def _identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _table_columns(connection: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    # table_xinfo includes generated/hidden columns, which are part of the schema.
    rows = connection.execute(f"PRAGMA table_xinfo({_identifier(table)})").fetchall()
    generated_expressions = _generated_column_expressions(connection, table)
    return [
        {
            "cid": int(row[0]),
            "name": str(row[1]),
            "type": str(row[2] or ""),
            "notnull": bool(row[3]),
            "default": row[4],
            "pk": int(row[5]),
            "hidden": int(row[6]) if len(row) > 6 else 0,
            "generated_expression": generated_expressions.get(str(row[1])),
        }
        for row in rows
    ]


def _generated_column_expressions(connection: sqlite3.Connection, table: str) -> dict[str, str]:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    if not row or not row[0]:
        return {}
    sql = str(row[0])
    opening = _find_sql_character(sql, "(")
    if opening is None:
        return {}
    closing = _matching_parenthesis(sql, opening)
    if closing is None:
        return {}
    expressions = {}
    for definition in _split_definitions(sql[opening + 1:closing]):
        column_name, remainder = _read_leading_identifier(definition)
        if column_name is None:
            continue
        expression = _generated_expression(remainder)
        if expression is not None:
            expressions[column_name] = expression
    return expressions


def _find_sql_character(sql: str, target: str, start: int = 0) -> int | None:
    index = start
    while index < len(sql):
        skipped = _skip_sql_literal_or_comment(sql, index)
        if skipped != index:
            index = skipped
            continue
        if sql[index] == target:
            return index
        index += 1
    return None


def _matching_parenthesis(sql: str, opening: int) -> int | None:
    depth = 0
    index = opening
    while index < len(sql):
        skipped = _skip_sql_literal_or_comment(sql, index)
        if skipped != index:
            index = skipped
            continue
        if sql[index] == "(":
            depth += 1
        elif sql[index] == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _split_definitions(sql: str) -> list[str]:
    definitions = []
    depth = 0
    start = 0
    index = 0
    while index < len(sql):
        skipped = _skip_sql_literal_or_comment(sql, index)
        if skipped != index:
            index = skipped
            continue
        if sql[index] == "(":
            depth += 1
        elif sql[index] == ")":
            depth -= 1
        elif sql[index] == "," and depth == 0:
            definitions.append(sql[start:index].strip())
            start = index + 1
        index += 1
    definitions.append(sql[start:].strip())
    return definitions


def _read_leading_identifier(sql: str) -> tuple[str | None, str]:
    index = _skip_sql_space_and_comments(sql, 0)
    if index >= len(sql):
        return None, ""
    opening = sql[index]
    if opening in {'"', "'", "`", "["}:
        closing = "]" if opening == "[" else opening
        end = index + 1
        value = []
        while end < len(sql):
            if sql[end] == closing:
                if closing != "]" and end + 1 < len(sql) and sql[end + 1] == closing:
                    value.append(closing)
                    end += 2
                    continue
                return "".join(value), sql[end + 1:]
            value.append(sql[end])
            end += 1
        return None, ""
    match = re.match(r"[^\s(),]+", sql[index:])
    if not match:
        return None, ""
    identifier = match.group(0)
    return identifier, sql[index + len(identifier):]


def _generated_expression(definition: str) -> str | None:
    depth = 0
    index = 0
    while index < len(definition):
        skipped = _skip_sql_literal_or_comment(definition, index)
        if skipped != index:
            index = skipped
            continue
        if definition[index] == "(":
            depth += 1
            index += 1
            continue
        if definition[index] == ")":
            depth -= 1
            index += 1
            continue
        if depth == 0 and (definition[index].isalpha() or definition[index] == "_"):
            match = re.match(r"[A-Za-z_][A-Za-z_0-9$]*", definition[index:])
            token = match.group(0)
            end = index + len(token)
            if token.upper() == "AS":
                expression_opening = _skip_sql_space_and_comments(definition, end)
                if expression_opening < len(definition) and definition[expression_opening] == "(":
                    expression_closing = _matching_parenthesis(definition, expression_opening)
                    if expression_closing is not None:
                        return definition[expression_opening + 1:expression_closing].strip()
            index = end
            continue
        index += 1
    return None


def _skip_sql_space_and_comments(sql: str, start: int) -> int:
    index = start
    while index < len(sql):
        if sql[index].isspace():
            index += 1
            continue
        skipped = _skip_sql_comment(sql, index)
        if skipped != index:
            index = skipped
            continue
        break
    return index


def _skip_sql_literal_or_comment(sql: str, start: int) -> int:
    skipped = _skip_sql_comment(sql, start)
    if skipped != start:
        return skipped
    opening = sql[start]
    if opening not in {"'", '"', "`", "["}:
        return start
    closing = "]" if opening == "[" else opening
    index = start + 1
    while index < len(sql):
        if sql[index] == closing:
            if closing != "]" and index + 1 < len(sql) and sql[index + 1] == closing:
                index += 2
                continue
            return index + 1
        index += 1
    return len(sql)


def _skip_sql_comment(sql: str, start: int) -> int:
    if sql.startswith("--", start):
        newline = sql.find("\n", start + 2)
        return len(sql) if newline == -1 else newline + 1
    if sql.startswith("/*", start):
        closing = sql.find("*/", start + 2)
        return len(sql) if closing == -1 else closing + 2
    return start


def _normalize_expression(expression: str) -> tuple[str, ...]:
    ascii_lowercase = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
    tokens = []
    index = 0
    while index < len(expression):
        if expression[index].isspace():
            index += 1
            continue
        skipped = _skip_sql_comment(expression, index)
        if skipped != index:
            index = skipped
            continue
        if expression[index] in {'"', "'", "`", "["}:
            end = _skip_sql_literal_or_comment(expression, index)
            tokens.append(expression[index:end])
            index = end
            continue
        if expression[index].isalnum() or expression[index] in "_$":
            end = index + 1
            while end < len(expression) and (expression[end].isalnum() or expression[end] in "_$"):
                end += 1
            tokens.append(expression[index:end].translate(ascii_lowercase))
            index = end
            continue
        operator = next(
            (candidate for candidate in ("->>", "||", "->", "<=", ">=", "!=", "<>", "==", "<<", ">>")
             if expression.startswith(candidate, index)),
            expression[index],
        )
        tokens.append(operator)
        index += len(operator)
    return tuple(tokens)


def _table_indexes(connection: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    rows = connection.execute(f"PRAGMA index_list({_identifier(table)})").fetchall()
    indexes = []
    for row in rows:
        name = str(row[1])
        unique = bool(row[2])
        origin = str(row[3]) if len(row) > 3 else "c"
        partial = bool(row[4]) if len(row) > 4 else False
        terms = connection.execute(f"PRAGMA index_xinfo({_identifier(name)})").fetchall()
        # index_xinfo's final column marks key terms; auxiliary rowid columns
        # are implementation details and do not define the user index.
        key_terms = [term for term in terms if len(term) < 6 or int(term[5]) == 1]
        definition = connection.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone()
        indexes.append(
            {
                "name": name,
                "unique": unique,
                "origin": origin,
                "partial": partial,
                "columns": [
                    {
                        "name": None if term[2] is None else str(term[2]),
                        "cid": int(term[1]),
                        "descending": bool(term[3]),
                        "collation": str(term[4] or "BINARY"),
                    }
                    for term in key_terms
                ],
                # SQL captures expression terms and partial-index predicates,
                # neither of which is fully exposed by index_xinfo.
                "sql": str(definition[0]) if definition and definition[0] and (partial or any(int(term[1]) == -2 for term in key_terms)) else None,
            }
        )
    return sorted(indexes, key=lambda item: item["name"])


def _compare_named_items(
    before_items: list[dict[str, Any]],
    after_items: list[dict[str, Any]],
    key: str,
    kind: str,
    signature,
) -> list[dict[str, Any]]:
    before_map = {item[key]: item for item in before_items}
    after_map = {item[key]: item for item in after_items}
    changes = []
    for name in sorted(set(before_map) | set(after_map)):
        old, new = before_map.get(name), after_map.get(name)
        if old is None:
            status = f"新增{kind}"
        elif new is None:
            status = f"删除{kind}"
        elif signature(old) != signature(new):
            status = f"{kind}属性变化" if kind == "字段" else "索引定义变化"
        else:
            continue
        changes.append({"name": name, "status": status, "before": old, "after": new})
    return changes


def _column_signature(column: dict[str, Any]) -> tuple[Any, ...]:
    return (
        *(column[key] for key in ("type", "notnull", "default", "pk", "hidden")),
        _normalize_expression(column["generated_expression"])
        if column["generated_expression"] is not None
        else None,
    )


def _index_signature(index: dict[str, Any]) -> tuple[Any, ...]:
    return index["unique"], index["origin"], index["partial"], tuple(
        (item["name"], item["descending"], item["collation"]) for item in index["columns"]
    ), _normalize_expression(index["sql"]) if index["sql"] is not None else None


def _column_order_change(
    before_columns: list[dict[str, Any]], after_columns: list[dict[str, Any]]
) -> dict[str, list[str]] | None:
    """Report reordering among shared fields without mistaking insertions for moves."""
    shared = {column["name"] for column in before_columns} & {column["name"] for column in after_columns}
    before_order = [column["name"] for column in before_columns if column["name"] in shared]
    after_order = [column["name"] for column in after_columns if column["name"] in shared]
    if len(shared) > 1 and before_order != after_order:
        return {"before": before_order, "after": after_order}
    return None


def _column_text(column: dict[str, Any]) -> str:
    if column is None:
        return "—"
    pieces = [column["name"], column["type"] or "无类型"]
    if column["notnull"]:
        pieces.append("非空")
    else:
        pieces.append("未声明 NOT NULL")
    if column["default"] is not None:
        pieces.append(f"默认 {column['default']}")
    if column["pk"]:
        pieces.append(f"主键({column['pk']})")
    if column["hidden"]:
        pieces.append("生成/隐藏字段")
    if column.get("generated_expression") is not None:
        pieces.append(f"生成式 ({column['generated_expression']})")
    return "，".join(pieces)


def _index_text(index: dict[str, Any]) -> str:
    if index is None:
        return "—"
    columns = ", ".join(
        (column["name"] or "表达式")
        + (f" COLLATE {column['collation']}" if column["collation"] else "")
        + (" 降序" if column["descending"] else "")
        for column in index["columns"]
    ) or "无字段"
    expression_index = any(column["name"] is None for column in index["columns"])
    if index["unique"]:
        flags = ["唯一"]
    elif expression_index or index["partial"]:
        flags = ["非唯一"]
    else:
        flags = ["普通"]
    if expression_index:
        flags.append("表达式索引")
    flags.append(columns)
    if index["partial"]:
        flags.append("部分索引")
    if index["sql"]:
        flags.append(f"定义 SQL：{index['sql']}")
    return "，".join(flags)


def _json(value: Any) -> str:
    return "" if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True)


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _report_path(result: dict[str, Any], destination: str | Path) -> Path:
    path = Path(destination).expanduser().resolve()
    databases = (Path(result["before"]).resolve(), Path(result["after"]).resolve())
    aliases_database = path.exists() and any(
        path.samefile(database) for database in databases
    )
    if path in databases or aliases_database:
        raise SchemaCompareError("报告路径不能覆盖输入数据库文件。")
    return path


__all__ = [
    "SchemaCompareError",
    "describe_database",
    "compare_databases",
    "format_summary",
    "format_report",
    "render_html",
    "write_html",
    "write_csv",
]
