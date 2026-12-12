"""读取 SQLite 数据库结构并生成可搜索的 Markdown 数据字典。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote


class SchemaCatalogError(RuntimeError):
    """可直接展示给用户的结构说明错误。"""


def build_catalog(connection: sqlite3.Connection, source: str = "") -> dict[str, Any]:
    """从已打开的 SQLite 连接读取表、字段、索引和外键。调用方负责管理连接。"""
    try:
        names = [
            str(row[0])
            for row in connection.execute(
                """SELECT name FROM sqlite_master
                   WHERE type = 'table' AND name NOT GLOB 'sqlite_*'
                   ORDER BY name COLLATE NOCASE, name"""
            ).fetchall()
        ]
        tables = []
        for name in names:
            identifier = _identifier(name)
            columns = [
                {
                    "cid": int(row[0]),
                    "name": str(row[1]),
                    "type": str(row[2] or ""),
                    "notnull": bool(row[3]),
                    "default": row[4],
                    "pk": int(row[5]),
                    "hidden": int(row[6]) if len(row) > 6 else 0,
                }
                for row in connection.execute(f"PRAGMA table_xinfo({identifier})").fetchall()
            ]
            indexes = []
            for row in connection.execute(f"PRAGMA index_list({identifier})").fetchall():
                index_name = str(row[1])
                terms = connection.execute(
                    f"PRAGMA index_xinfo({_identifier(index_name)})"
                ).fetchall()
                indexes.append(
                    {
                        "name": index_name,
                        "unique": bool(row[2]),
                        "origin": str(row[3]) if len(row) > 3 else "c",
                        "partial": bool(row[4]) if len(row) > 4 else False,
                        "columns": [
                            {
                                "name": None if term[2] is None else str(term[2]),
                                "descending": bool(term[3]),
                                "collation": str(term[4] or "BINARY"),
                            }
                            for term in terms
                            if len(term) < 6 or int(term[5]) == 1
                        ],
                    }
                )
            indexes.sort(key=lambda item: item["name"])

            grouped: dict[int, list[Any]] = {}
            for row in connection.execute(f"PRAGMA foreign_key_list({identifier})").fetchall():
                grouped.setdefault(int(row[0]), []).append(row)
            foreign_keys = []
            for constraint_id, rows in sorted(grouped.items()):
                rows.sort(key=lambda row: int(row[1]))
                target_table = str(rows[0][2])
                target_pk = sorted(
                    (int(row[5]), str(row[1]))
                    for row in connection.execute(
                        f"PRAGMA table_info({_identifier(target_table)})"
                    ).fetchall()
                    if int(row[5])
                )
                foreign_keys.append(
                    {
                        "id": constraint_id,
                        "to_table": target_table,
                        "columns": [
                            {
                                "from": str(row[3] or ""),
                                "to": str(row[4]) if row[4] is not None else (
                                    target_pk[int(row[1])][1]
                                    if int(row[1]) < len(target_pk) else ""
                                ),
                            }
                            for row in rows
                        ],
                        "on_update": str(rows[0][5]),
                        "on_delete": str(rows[0][6]),
                    }
                )
            tables.append(
                {
                    "name": name,
                    "columns": columns,
                    "indexes": indexes,
                    "foreign_keys": foreign_keys,
                }
            )
        relationships = [
            {
                "from_table": table["name"],
                "from": pair["from"],
                "to_table": foreign_key["to_table"],
                "to": pair["to"],
                "on_delete": foreign_key["on_delete"],
                "on_update": foreign_key["on_update"],
            }
            for table in tables
            for foreign_key in table["foreign_keys"]
            for pair in foreign_key["columns"]
        ]
        return {"source": source, "tables": tables, "relationships": relationships}
    except sqlite3.Error as exc:
        raise SchemaCatalogError(f"读取数据库结构失败：{exc}") from exc


def describe_database(database: str | Path | sqlite3.Connection) -> dict[str, Any]:
    """读取数据库结构；文件路径以 SQLite ``mode=ro`` 只读方式打开。"""
    if isinstance(database, sqlite3.Connection):
        return build_catalog(database)
    path = Path(database).expanduser().resolve()
    if not path.exists():
        raise SchemaCatalogError(f"找不到数据库文件：{path}")
    if not path.is_file():
        raise SchemaCatalogError(f"数据库路径不是文件：{path}")
    uri = f"file:{quote(path.as_posix(), safe='/:')}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
        connection.execute("PRAGMA query_only = ON")
        connection.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        try:
            return build_catalog(connection, str(path))
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise SchemaCatalogError(f"无法以只读方式打开数据库 {path}：{exc}") from exc


def search_catalog(catalog: dict[str, Any], query: str) -> dict[str, Any]:
    """按表名或字段名不区分大小写搜索，保留可直接渲染的说明书结构。"""
    term = query.strip().casefold()
    if not term:
        return catalog
    tables = []
    for table in catalog.get("tables", []):
        if term in table["name"].casefold():
            tables.append(table)
            continue
        columns = [column for column in table["columns"] if term in column["name"].casefold()]
        indexes = [
            index
            for index in table["indexes"]
            if term in index["name"].casefold()
            or any(column["name"] and term in column["name"].casefold() for column in index["columns"])
        ]
        foreign_keys = [
            foreign_key
            for foreign_key in table["foreign_keys"]
            if term in foreign_key["to_table"].casefold()
            or any(term in pair[field].casefold() for pair in foreign_key["columns"] for field in ("from", "to"))
        ]
        if columns or indexes or foreign_keys:
            tables.append({**table, "columns": columns, "indexes": indexes, "foreign_keys": foreign_keys})
    table_names = {table["name"] for table in tables}
    relationships = [
        relationship
        for relationship in catalog.get("relationships", [])
        if relationship["from_table"] in table_names or relationship["to_table"] in table_names
    ]
    return {**catalog, "tables": tables, "relationships": relationships, "query": query}


def render_markdown(catalog: dict[str, Any]) -> str:
    """生成包含字段、索引和表间关联的 Markdown 结构说明书。"""
    lines = ["# SQLite 数据库结构说明", ""]
    if catalog.get("source"):
        lines.extend([f"数据库：`{_cell(catalog['source'])}`", ""])
    if catalog.get("query"):
        lines.extend([f"搜索：`{_cell(catalog['query'])}`", ""])
    tables = catalog.get("tables", [])
    for table in tables:
        lines.extend([f"## 表：{_heading(table['name'])}", "", "### 字段", ""])
        lines.extend([
            "| 名称 | 类型 | 约束 | 默认值 |",
            "| --- | --- | --- | --- |",
        ])
        if table["columns"]:
            for column in table["columns"]:
                constraints = []
                if column["pk"]:
                    constraints.append(f"主键（第 {column['pk']} 列）")
                if column["notnull"]:
                    constraints.append("非空")
                if column["hidden"]:
                    constraints.append("生成/隐藏字段")
                lines.append(
                    f"| {_cell(column['name'])} | {_cell(column['type'] or '无类型')} | "
                    f"{_cell('、'.join(constraints) or '—')} | {_cell(column['default'] if column['default'] is not None else '—')} |"
                )
        else:
            lines.append("| — | — | — | — |")
        lines.extend(["", "### 索引", ""])
        if table["indexes"]:
            lines.extend(["| 名称 | 类型 | 字段 |", "| --- | --- | --- |"])
            for index in table["indexes"]:
                terms = ", ".join(
                    (column["name"] or "表达式") + (" 降序" if column["descending"] else "")
                    for column in index["columns"]
                ) or "—"
                kind = "唯一" if index["unique"] else "普通"
                if index["partial"]:
                    kind += "，部分索引"
                lines.append(f"| {_cell(index['name'])} | {kind} | {_cell(terms)} |")
        else:
            lines.append("无索引。")
        lines.append("")
    lines.extend(["## 表间关联", ""])
    relationships = catalog.get("relationships", [])
    if relationships:
        lines.extend(["| 来源 | 目标 | 删除动作 | 更新动作 |", "| --- | --- | --- | --- |"])
        for relationship in relationships:
            source = f"{relationship['from_table']}.{relationship['from']}"
            target = f"{relationship['to_table']}.{relationship['to']}"
            lines.append(
                f"| {_cell(source)} | {_cell(target)} | {_cell(relationship['on_delete'])} | {_cell(relationship['on_update'])} |"
            )
    else:
        lines.append("无外键关联。")
    return "\n".join(lines) + "\n"


def write_markdown(catalog: dict[str, Any], destination: str | Path) -> Path:
    """将结构说明书写入 Markdown 文件并返回目标路径。"""
    path = Path(destination).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_markdown(catalog), encoding="utf-8")
    return path


def _identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _heading(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ")


# Data dictionary is the user-facing name; retain catalog aliases for existing callers.
DataDictionaryError = SchemaCatalogError
build_data_dictionary = build_catalog
describe_data_dictionary = describe_database
search_data_dictionary = search_catalog
render_data_dictionary_markdown = render_markdown
write_data_dictionary_markdown = write_markdown


__all__ = [
    "DataDictionaryError",
    "SchemaCatalogError",
    "build_data_dictionary",
    "describe_data_dictionary",
    "search_data_dictionary",
    "render_data_dictionary_markdown",
    "write_data_dictionary_markdown",
    "build_catalog",
    "describe_database",
    "search_catalog",
    "render_markdown",
    "write_markdown",
]
