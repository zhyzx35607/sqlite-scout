"""读取交互式结构图使用的 SQLite 表、字段、索引和外键。"""

from __future__ import annotations

import sqlite3
from typing import Any

from ..relationship_diagram import build_diagram as build_relationship_diagram


def build_diagram(connection: sqlite3.Connection) -> dict[str, Any]:
    """读取当前连接的主数据库；保留所有用户表，包括没有外键的表。

    调用方管理连接，网页和 CLI 均使用现有的只读 ``SQLiteReader``。
    表、字段和外键沿用关系图的元数据，额外读取普通、唯一和表达式索引。
    """
    diagram = build_relationship_diagram(connection)
    name_translation = str.maketrans(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
    )
    connected_tables = {
        str(relationship[endpoint]).translate(name_translation)
        for relationship in diagram["relationships"]
        for endpoint in ("from_table", "to_table")
    }
    for table in diagram["tables"]:
        indexes = []
        quoted_table = _identifier(table["name"])
        for row in connection.execute(f"PRAGMA index_list({quoted_table})").fetchall():
            name = str(row[1])
            terms = connection.execute(
                f"PRAGMA index_xinfo({_identifier(name)})"
            ).fetchall()
            sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?",
                (name,),
            ).fetchone()
            indexes.append(
                {
                    "name": name,
                    "unique": bool(row[2]),
                    "origin": str(row[3]),
                    "partial": bool(row[4]),
                    "columns": [
                        {
                            "name": None if term[2] is None else str(term[2]),
                            "descending": bool(term[3]),
                            "collation": str(term[4] or "BINARY"),
                        }
                        for term in terms
                        if int(term[5]) == 1
                    ],
                    "sql": sql[0] if sql else None,
                }
            )
        table["indexes"] = sorted(indexes, key=lambda index: index["name"])
        table["independent"] = (
            table["name"].translate(name_translation) not in connected_tables
        )
    return diagram


def _identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


__all__ = ["build_diagram"]
