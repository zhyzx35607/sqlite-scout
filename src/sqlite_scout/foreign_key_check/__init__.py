"""只读检查 SQLite 中已声明外键的悬空引用。"""

from __future__ import annotations

import sqlite3
from typing import Any


_ASCII_LOWER_TRANSLATION = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
)


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _identifier_key(value: str) -> str:
    return value.translate(_ASCII_LOWER_TRANSLATION)


def _user_tables(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT name FROM main.sqlite_master "
        "WHERE type = 'table' AND name NOT GLOB 'sqlite_*' ORDER BY name"
    ).fetchall()
    return [str(row[0]) for row in rows]


def _resolve_table(connection: sqlite3.Connection, table: str) -> str:
    key = _identifier_key(table)
    match = next(
        (name for name in _user_tables(connection) if _identifier_key(name) == key),
        None,
    )
    if match is None:
        raise KeyError(f"找不到数据表：{table}")
    return match


def _table_columns(connection: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    rows = connection.execute(f"PRAGMA main.table_info({_quote(table)})").fetchall()
    return [
        {"name": str(row[1]), "pk_order": int(row[5])}
        for row in rows
    ]


def _foreign_keys(connection: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    rows = connection.execute(f"PRAGMA main.foreign_key_list({_quote(table)})").fetchall()
    groups: dict[int, list[sqlite3.Row | tuple[Any, ...]]] = {}
    for row in rows:
        groups.setdefault(int(row[0]), []).append(row)

    table_names = _user_tables(connection)
    source_columns = {
        _identifier_key(column["name"]): column["name"]
        for column in _table_columns(connection, table)
    }
    foreign_keys = []
    for identifier, group in sorted(groups.items()):
        group.sort(key=lambda row: int(row[1]))
        declared_parent = str(group[0][2])
        parent_table = next(
            (
                name for name in table_names
                if _identifier_key(name) == _identifier_key(declared_parent)
            ),
            declared_parent,
        )
        parent_info = _table_columns(connection, parent_table)
        parent_columns = {
            _identifier_key(column["name"]): column["name"]
            for column in parent_info
        }
        parent_primary_key = [
            column["name"]
            for column in sorted(parent_info, key=lambda item: item["pk_order"])
            if column["pk_order"] > 0
        ]
        mappings = []
        for row in group:
            source = str(row[3])
            target = row[4]
            if target is None and int(row[1]) < len(parent_primary_key):
                target = parent_primary_key[int(row[1])]
            target_name = str(target) if target is not None else ""
            mappings.append(
                (
                    source_columns.get(_identifier_key(source), source),
                    parent_columns.get(_identifier_key(target_name), target_name),
                )
            )
        foreign_keys.append(
            {
                "id": identifier,
                "source_table": table,
                "target_table": parent_table,
                "columns": mappings,
            }
        )
    return foreign_keys


def _is_without_rowid(connection: sqlite3.Connection, table: str) -> bool:
    try:
        rows = connection.execute("PRAGMA main.table_list").fetchall()
        for row in rows:
            if len(row) >= 5 and str(row[1]) == table:
                return bool(row[4])
    except sqlite3.Error:
        pass
    row = connection.execute(
        "SELECT sql FROM main.sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    sql = "" if row is None or row[0] is None else str(row[0])
    return "WITHOUT ROWID" in sql.upper()


def _rowid_alias(connection: sqlite3.Connection, table: str) -> str | None:
    columns = {
        _identifier_key(column["name"])
        for column in _table_columns(connection, table)
    }
    return next(
        (name for name in ("rowid", "_rowid_", "oid") if _identifier_key(name) not in columns),
        None,
    )


def _row_as_dict(row: sqlite3.Row | tuple[Any, ...], names: list[str]) -> dict[str, Any]:
    return {name: row[index] for index, name in enumerate(names)}


def _locate_without_rowid_rows(
    connection: sqlite3.Connection,
    foreign_key: dict[str, Any],
) -> list[dict[str, Any]]:
    source_table = str(foreign_key["source_table"])
    target_table = str(foreign_key["target_table"])
    mappings = foreign_key["columns"]
    source_alias = _quote("foreign_key_child")
    target_alias = _quote("foreign_key_parent")
    non_null = " AND ".join(
        f"{source_alias}.{_quote(source)} IS NOT NULL" for source, _target in mappings
    )
    parent_match = " AND ".join(
        f"{target_alias}.{_quote(target)} = {source_alias}.{_quote(source)}"
        for source, target in mappings
    )
    sql = (
        f"SELECT {source_alias}.* FROM {_quote(source_table)} AS {source_alias} "
        f"WHERE {non_null} AND NOT EXISTS ("
        f"SELECT 1 FROM {_quote(target_table)} AS {target_alias} "
        f"WHERE {parent_match})"
    )
    cursor = connection.execute(sql)
    names = [str(item[0]) for item in (cursor.description or [])]
    return [_row_as_dict(row, names) for row in cursor.fetchall()]


def _primary_key_values(connection: sqlite3.Connection, table: str, row: dict[str, Any]) -> dict[str, Any]:
    primary_key = [
        column["name"]
        for column in sorted(_table_columns(connection, table), key=lambda item: item["pk_order"])
        if column["pk_order"] > 0
    ]
    return {column: row[column] for column in primary_key}


def inspect_foreign_keys(
    connection: sqlite3.Connection,
    table: str | None = None,
) -> dict[str, Any]:
    """返回各子表外键组及 SQLite 检出的引用错误，不修改数据库。"""

    tables = [_resolve_table(connection, table)] if table is not None else _user_tables(connection)
    metadata = {name: _foreign_keys(connection, name) for name in tables}
    table_by_key = {_identifier_key(name): name for name in tables}
    pragma = "PRAGMA main.foreign_key_check"
    if table is not None:
        pragma += f"({_quote(tables[0])})"
    violations = connection.execute(pragma).fetchall()
    violation_groups: dict[tuple[str, int], list[sqlite3.Row | tuple[Any, ...]]] = {}
    for violation in violations:
        source_table = table_by_key.get(_identifier_key(str(violation[0])), str(violation[0]))
        violation_groups.setdefault((source_table, int(violation[3])), []).append(violation)

    table_results = []
    total_violations = 0
    for source_table in tables:
        foreign_keys = metadata[source_table]
        table_details = []
        table_violation_count = 0
        for foreign_key in foreign_keys:
            rows = violation_groups.get((source_table, foreign_key["id"]), [])
            total_violations += len(rows)
            table_violation_count += len(rows)
            row_details = []
            if rows and _is_without_rowid(connection, source_table):
                try:
                    located_rows = _locate_without_rowid_rows(connection, foreign_key)
                except sqlite3.Error:
                    located_rows = []
                if len(located_rows) == len(rows):
                    for row in located_rows:
                        row_details.append(
                            {
                                "identity_type": "primary_key",
                                "identity": _primary_key_values(connection, source_table, row),
                                "row": row,
                                "identification_note": "",
                            }
                        )
                else:
                    row_details.extend(
                        {
                            "identity_type": "unavailable",
                            "identity": None,
                            "row": None,
                            "identification_note": "SQLite 检出了引用错误，但无法可靠定位对应的 WITHOUT ROWID 子行。",
                        }
                        for _ in rows
                    )
            else:
                rowid = _rowid_alias(connection, source_table)
                if rows and rowid is None:
                    row_details.extend(
                        {
                            "identity_type": "rowid",
                            "identity": int(violation[1]),
                            "row": None,
                            "identification_note": "表的 rowid、_rowid_、oid 字段名均被占用，无法读取该行的字段值。",
                        }
                        for violation in rows
                    )
                elif rows:
                    quoted_rowid = _quote(rowid or "rowid")
                    cursor = connection.execute(f"SELECT * FROM {_quote(source_table)} LIMIT 0")
                    column_names = [str(item[0]) for item in (cursor.description or [])]
                    for violation in rows:
                        row = connection.execute(
                            f"SELECT * FROM {_quote(source_table)} "
                            f"WHERE {quoted_rowid} = ? LIMIT 1",
                            (violation[1],),
                        ).fetchone()
                        row_dict = None if row is None else _row_as_dict(row, column_names)
                        row_details.append(
                            {
                                "identity_type": "rowid",
                                "identity": int(violation[1]),
                                "row": row_dict,
                                "identification_note": (
                                    "SQLite 提供了 rowid，但无法重新读取该行。"
                                    if row_dict is None else ""
                                ),
                            }
                        )
            table_details.append({**foreign_key, "violations": row_details})
        table_results.append(
            {
                "table": source_table,
                "foreign_key_count": len(foreign_keys),
                "violation_count": table_violation_count,
                "foreign_keys": table_details,
            }
        )

    return {
        "tables": table_results,
        "foreign_key_count": sum(item["foreign_key_count"] for item in table_results),
        "violation_count": total_violations,
        "has_foreign_keys": any(item["foreign_key_count"] for item in table_results),
    }


__all__ = ["inspect_foreign_keys"]
