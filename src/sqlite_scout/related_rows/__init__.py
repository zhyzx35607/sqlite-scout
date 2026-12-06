"""读取 SQLite 已声明的外键并查询双向关联记录。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ForeignKey:
    identifier: int
    source_table: str
    table: str
    columns: tuple[tuple[str, str], ...]


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _table_names(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [str(row[0]) for row in rows]


def _require_table(connection: sqlite3.Connection, table: str) -> None:
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? AND name NOT LIKE 'sqlite_%'",
        (table,),
    ).fetchone()
    if exists is None:
        raise KeyError(f"找不到数据表：{table}")


def _primary_key(connection: sqlite3.Connection, table: str) -> list[str]:
    rows = connection.execute(f"PRAGMA table_info({_identifier(table)})").fetchall()
    return [str(row[1]) for row in sorted(rows, key=lambda row: int(row[5])) if int(row[5]) > 0]


def _rowid_alias(connection: sqlite3.Connection, table: str) -> str | None:
    columns = {
        str(row[1]).casefold()
        for row in connection.execute(f"PRAGMA table_info({_identifier(table)})").fetchall()
    }
    return next((name for name in ("rowid", "_rowid_", "oid") if name not in columns), None)


def record_key_fields(connection: sqlite3.Connection, table: str) -> tuple[list[str], str | None]:
    """返回表的主键字段，或无主键表可用的 rowid 列名。"""

    primary_key = _primary_key(connection, table)
    return primary_key, None if primary_key else _rowid_alias(connection, table)


def _foreign_keys(connection: sqlite3.Connection, table: str) -> list[ForeignKey]:
    rows = connection.execute(f"PRAGMA foreign_key_list({_identifier(table)})").fetchall()
    groups: dict[int, list[sqlite3.Row | tuple[Any, ...]]] = {}
    for row in rows:
        groups.setdefault(int(row[0]), []).append(row)

    foreign_keys = []
    for identifier, group in groups.items():
        group.sort(key=lambda row: int(row[1]))
        target_table = str(group[0][2])
        target_primary_key = _primary_key(connection, target_table)
        columns = []
        for row in group:
            target_column = row[4]
            if target_column is None:
                sequence = int(row[1])
                if sequence >= len(target_primary_key):
                    raise ValueError(f"外键目标表 {target_table} 没有匹配的主键列")
                target_column = target_primary_key[sequence]
            columns.append((str(row[3]), str(target_column)))
        foreign_keys.append(ForeignKey(identifier, table, target_table, tuple(columns)))
    return foreign_keys


def _record(connection: sqlite3.Connection, table: str, key: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    _require_table(connection, table)
    primary_key, rowid = record_key_fields(connection, table)
    if primary_key and set(key) == set(primary_key):
        predicate = " AND ".join(f"{_identifier(column)} = ?" for column in primary_key)
        parameters = [key[column] for column in primary_key]
    elif not primary_key and set(key) == {"__rowid__"}:
        if rowid is None:
            raise ValueError(f"表 {table} 没有可用于定位记录的主键或 rowid")
        predicate = f"{_identifier(rowid)} = ?"
        parameters = [key["__rowid__"]]
    elif primary_key:
        raise ValueError("记录定位值必须完整提供该表的主键字段")
    else:
        raise ValueError("表没有主键，记录定位值必须包含 rowid")

    row = connection.execute(
        f"SELECT * FROM {_identifier(table)} WHERE {predicate} LIMIT 1", parameters
    ).fetchone()
    if row is None:
        raise KeyError(f"在表 {table} 中找不到指定记录")
    return primary_key, {str(column): row[column] for column in row.keys()}


def _count_related(
    connection: sqlite3.Connection,
    table: str,
    columns: tuple[tuple[str, str], ...],
    record: dict[str, Any],
    *,
    outgoing: bool,
) -> int:
    predicates = [
        (related if outgoing else current, record[current if outgoing else related])
        for current, related in columns
    ]
    if any(value is None for _, value in predicates):
        return 0
    where = " AND ".join(f"{_identifier(column)} = ?" for column, _ in predicates)
    result = connection.execute(
        f"SELECT COUNT(*) FROM {_identifier(table)} WHERE {where}",
        [value for _, value in predicates],
    ).fetchone()
    return int(result[0])


def _relationship(
    connection: sqlite3.Connection,
    current_table: str,
    record: dict[str, Any],
    foreign_key: ForeignKey,
    *,
    outgoing: bool,
) -> dict[str, Any]:
    if outgoing:
        related_table = foreign_key.table
        current_columns = [source for source, _ in foreign_key.columns]
        related_columns = [target for _, target in foreign_key.columns]
        label = f"查看 {related_table}"
        identifier = f"out:{foreign_key.identifier}"
    else:
        related_table = foreign_key.source_table
        current_columns = [target for _, target in foreign_key.columns]
        related_columns = [source for source, _ in foreign_key.columns]
        label = f"查看 {foreign_key.source_table}（反向引用）"
        identifier = f"in:{foreign_key.source_table}:{foreign_key.identifier}"

    count = _count_related(connection, related_table, foreign_key.columns, record, outgoing=outgoing)
    return {
        "id": identifier,
        "direction": "outgoing" if outgoing else "incoming",
        "table": foreign_key.table if outgoing else foreign_key.source_table,
        "label": label,
        "count": count,
        "columns": [
            {"record_column": current, "related_column": related}
            for current, related in zip(current_columns, related_columns)
        ],
    }


def _relationships(
    connection: sqlite3.Connection,
    table: str,
    record: dict[str, Any],
) -> list[dict[str, Any]]:
    relationships = [
        _relationship(connection, table, record, foreign_key, outgoing=True)
        for foreign_key in _foreign_keys(connection, table)
    ]
    for referencing_table in _table_names(connection):
        for foreign_key in _foreign_keys(connection, referencing_table):
            if foreign_key.table.casefold() == table.casefold():
                relationships.append(
                    _relationship(connection, table, record, foreign_key, outgoing=False)
                )
    return relationships


def record_payload(connection: sqlite3.Connection, table: str, key: dict[str, Any]) -> dict[str, Any]:
    """读取主键定位的记录及其所有已声明外键关系。"""

    primary_key, values = _record(connection, table, key)
    columns = list(values)
    return {
        "table": table,
        "columns": columns,
        "values": values,
        "primary_key": primary_key,
        "record_key": key,
        "relationships": _relationships(connection, table, values),
    }


def related_payload(
    connection: sqlite3.Connection,
    table: str,
    key: dict[str, Any],
    relation_id: str,
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    """按一条已声明的外键查询正向关联或反向引用记录。"""

    if page < 1:
        raise ValueError("页码必须大于等于 1")
    if page_size < 1 or page_size > 100:
        raise ValueError("每页数量必须在 1 到 100 之间")

    _record_primary_key, values = _record(connection, table, key)
    relationships = _relationships(connection, table, values)
    relationship = next((item for item in relationships if item["id"] == relation_id), None)
    if relationship is None:
        raise KeyError("找不到指定的外键关系")

    if relationship["direction"] == "outgoing":
        identifier = int(relation_id.removeprefix("out:"))
        foreign_key = next(fk for fk in _foreign_keys(connection, table) if fk.identifier == identifier)
        related_table = foreign_key.table
        predicates = [(target, values[source]) for source, target in foreign_key.columns]
    else:
        prefix, identifier_text = relation_id.rsplit(":", 1)
        referencing_table = prefix.removeprefix("in:")
        identifier = int(identifier_text)
        foreign_key = next(
            fk
            for fk in _foreign_keys(connection, referencing_table)
            if fk.identifier == identifier and fk.table.casefold() == table.casefold()
        )
        related_table = referencing_table
        predicates = [(source, values[target]) for source, target in foreign_key.columns]

    schema = connection.execute(f"PRAGMA table_info({_identifier(related_table)})").fetchall()
    columns = [str(row[1]) for row in schema]
    primary_key, rowid = record_key_fields(connection, related_table)
    if any(value is None for _, value in predicates):
        rows: list[dict[str, Any]] = []
        record_keys: list[dict[str, Any] | None] = []
        total = 0
    else:
        where = " AND ".join(f"{_identifier(column)} = ?" for column, _ in predicates)
        parameters = [value for _, value in predicates]
        total = int(
            connection.execute(
                f"SELECT COUNT(*) FROM {_identifier(related_table)} WHERE {where}", parameters
            ).fetchone()[0]
        )
        prefix = f"{_identifier(rowid)}, " if rowid else ""
        row_cursor = connection.execute(
            f"SELECT {prefix}* FROM {_identifier(related_table)} WHERE {where} LIMIT ? OFFSET ?",
            [*parameters, page_size, (page - 1) * page_size],
        )
        fetched_rows = row_cursor.fetchall()
        if rowid:
            record_keys = [{"__rowid__": row[0]} for row in fetched_rows]
            rows = [
                {column: row[index + 1] for index, column in enumerate(columns)}
                for row in fetched_rows
            ]
        else:
            record_keys = [
                {column: row[column] for column in primary_key} if primary_key else None
                for row in fetched_rows
            ]
            rows = [{column: row[column] for column in columns} for row in fetched_rows]

    return {
        "relation": relationship,
        "table": related_table,
        "columns": columns,
        "primary_key": primary_key,
        "rows": rows,
        "record_keys": record_keys if total else [],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, (total + page_size - 1) // page_size),
    }
