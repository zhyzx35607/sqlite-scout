"""读取 SQLite 外键和本地手动配置，并查询双向关联记录。"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

__all__ = [
    "ForeignKey",
    "list_manual_relations",
    "record_key_fields",
    "record_payload",
    "related_payload",
    "save_manual_relation",
]

_ASCII_LOWER_TRANSLATION = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
)


@dataclass(frozen=True)
class ForeignKey:
    identifier: int
    source_table: str
    table: str
    columns: tuple[tuple[str, str], ...]


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _identifier_key(value: str) -> str:
    return value.translate(_ASCII_LOWER_TRANSLATION)


def _table_names(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT GLOB 'sqlite_*' ORDER BY name"
    ).fetchall()
    return [str(row[0]) for row in rows]


def _require_table(connection: sqlite3.Connection, table: str) -> None:
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? AND name NOT GLOB 'sqlite_*'",
        (table,),
    ).fetchone()
    if exists is None:
        raise KeyError(f"找不到数据表：{table}")


def _primary_key(connection: sqlite3.Connection, table: str) -> list[str]:
    rows = connection.execute(f"PRAGMA table_info({_identifier(table)})").fetchall()
    return [str(row[1]) for row in sorted(rows, key=lambda row: int(row[5])) if int(row[5]) > 0]


def _canonical_column_names(connection: sqlite3.Connection, table: str) -> dict[str, str]:
    rows = connection.execute(f"PRAGMA table_info({_identifier(table)})").fetchall()
    return {_identifier_key(str(row[1])): str(row[1]) for row in rows}


def _rowid_alias(connection: sqlite3.Connection, table: str) -> str | None:
    columns = {
        _identifier_key(str(row[1]))
        for row in connection.execute(f"PRAGMA table_info({_identifier(table)})").fetchall()
    }
    return next(
        (name for name in ("rowid", "_rowid_", "oid") if _identifier_key(name) not in columns),
        None,
    )


def record_key_fields(connection: sqlite3.Connection, table: str) -> tuple[list[str], str | None]:
    """返回表的主键字段，或无主键表可用的 rowid 列名。"""

    primary_key = _primary_key(connection, table)
    return primary_key, None if primary_key else _rowid_alias(connection, table)


def _foreign_keys(connection: sqlite3.Connection, table: str) -> list[ForeignKey]:
    rows = connection.execute(f"PRAGMA foreign_key_list({_identifier(table)})").fetchall()
    groups: dict[int, list[sqlite3.Row | tuple[Any, ...]]] = {}
    for row in rows:
        groups.setdefault(int(row[0]), []).append(row)

    table_names = _table_names(connection)
    source_columns = _canonical_column_names(connection, table)
    foreign_keys = []
    for identifier, group in groups.items():
        group.sort(key=lambda row: int(row[1]))
        declared_target_table = str(group[0][2])
        target_table = next(
            (name for name in table_names if _identifier_key(name) == _identifier_key(declared_target_table)),
            declared_target_table,
        )
        target_columns = _canonical_column_names(connection, target_table)
        target_primary_key = _primary_key(connection, target_table)
        columns = []
        for row in group:
            source_column = str(row[3])
            target_column = row[4]
            if target_column is None:
                sequence = int(row[1])
                if sequence >= len(target_primary_key):
                    raise ValueError(f"外键目标表 {target_table} 没有匹配的主键列")
                target_column = target_primary_key[sequence]
            columns.append(
                (
                    source_columns.get(_identifier_key(source_column), source_column),
                    target_columns.get(_identifier_key(str(target_column)), str(target_column)),
                )
            )
        foreign_keys.append(ForeignKey(identifier, table, target_table, tuple(columns)))
    return foreign_keys


def _record(connection: sqlite3.Connection, table: str, key: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    _require_table(connection, table)
    primary_key, rowid = record_key_fields(connection, table)
    if primary_key and set(key) == set(primary_key):
        predicates = []
        parameters = []
        for column in primary_key:
            value = key[column]
            if value is None:
                predicates.append(f"{_identifier(column)} IS NULL")
            else:
                predicates.append(f"{_identifier(column)} = ?")
                parameters.append(value)
        predicate = " AND ".join(predicates)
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
    current_table: str,
) -> int:
    if outgoing:
        predicates = [(related, record[current]) for current, related in columns]
        from_clause = _identifier(table)
        where = " AND ".join(f"{_identifier(column)} = ?" for column, _ in predicates)
    else:
        # SQLite foreign-key comparisons use the referenced (parent) column's
        # affinity and collation. Keep that column on the left of each equality;
        # comparing child.fk = ? can silently miss valid NOCASE/type-coerced refs.
        predicates = [(parent, record[parent]) for _child, parent in columns]
        if any(value is None for _, value in predicates):
            return 0
        child_alias = _identifier("related_record")
        parent_alias = _identifier("referenced_record")
        from_clause = f"{_identifier(table)} AS {child_alias}"
        joins = " AND ".join(
            f"{parent_alias}.{_identifier(parent_column)} = "
            f"{child_alias}.{_identifier(child_column)}"
            for child_column, parent_column in columns
        )
        parent_match = " AND ".join(
            f"{parent_alias}.{_identifier(column)} = ?" for column, _ in predicates
        )
        where = (
            f"EXISTS (SELECT 1 FROM {_identifier(current_table)} AS {parent_alias} "
            f"WHERE {joins} AND {parent_match})"
        )
    if any(value is None for _, value in predicates):
        return 0
    result = connection.execute(
        f"SELECT COUNT(*) FROM {from_clause} WHERE {where}",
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

    count = _count_related(
        connection,
        related_table,
        foreign_key.columns,
        record,
        outgoing=outgoing,
        current_table=current_table,
    )
    return {
        "id": identifier,
        "direction": "outgoing" if outgoing else "incoming",
        "table": foreign_key.table if outgoing else foreign_key.source_table,
        "label": label,
        "source": "database",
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
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    relationships = [
        _relationship(connection, table, record, foreign_key, outgoing=True)
        for foreign_key in _foreign_keys(connection, table)
    ]
    for referencing_table in _table_names(connection):
        for foreign_key in _foreign_keys(connection, referencing_table):
            if _identifier_key(foreign_key.table) == _identifier_key(table):
                relationships.append(
                    _relationship(connection, table, record, foreign_key, outgoing=False)
                )
    database = Path(db_path) if db_path is not None else _connection_database_path(connection)
    if database is not None:
        for manual in list_manual_relations(database):
            if _identifier_key(manual["source_table"]) == _identifier_key(table):
                current_columns = [pair["source_column"] for pair in manual["columns"]]
                related_columns = [pair["target_column"] for pair in manual["columns"]]
                related_table = manual["target_table"]
                direction = "outgoing"
            elif _identifier_key(manual["target_table"]) == _identifier_key(table):
                current_columns = [pair["target_column"] for pair in manual["columns"]]
                related_columns = [pair["source_column"] for pair in manual["columns"]]
                related_table = manual["source_table"]
                direction = "incoming"
            else:
                continue
            count = _count_mapping_matches(
                connection,
                related_table,
                related_columns,
                [record.get(column) for column in current_columns],
            )
            relationships.append(
                {
                    "id": manual["id"],
                    "direction": direction,
                    "table": related_table,
                    "label": f"查看 {related_table}" if direction == "outgoing" else f"查看 {related_table}（反向引用）",
                    "count": count,
                    "columns": [
                        {"record_column": current, "related_column": related}
                        for current, related in zip(current_columns, related_columns)
                    ],
                    "source": "manual",
                }
            )
    return relationships


def record_payload(
    connection: sqlite3.Connection,
    table: str,
    key: dict[str, Any],
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """读取主键定位的记录及其数据库声明和用户指定的关联。"""

    primary_key, values = _record(connection, table, key)
    columns = list(values)
    return {
        "table": table,
        "columns": columns,
        "values": values,
        "primary_key": primary_key,
        "record_key": key,
        "relationships": _relationships(connection, table, values, db_path),
    }


def related_payload(
    connection: sqlite3.Connection,
    table: str,
    key: dict[str, Any],
    relation_id: str,
    page: int = 1,
    page_size: int = 25,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """按数据库声明或用户指定的关联查询正向记录或反向引用。"""

    if page < 1:
        raise ValueError("页码必须大于等于 1")
    if page_size < 1 or page_size > 100:
        raise ValueError("每页数量必须在 1 到 100 之间")

    _record_primary_key, values = _record(connection, table, key)
    relationships = _relationships(connection, table, values, db_path)
    relationship = next((item for item in relationships if item["id"] == relation_id), None)
    if relationship is None:
        raise KeyError("找不到指定的外键关系")

    related_table = relationship["table"]
    predicates = [
        (column["related_column"], values[column["record_column"]])
        for column in relationship["columns"]
    ]

    schema = connection.execute(f"PRAGMA table_xinfo({_identifier(related_table)})").fetchall()
    columns = [str(row[1]) for row in schema if int(row[6]) != 1]
    primary_key, rowid = record_key_fields(connection, related_table)
    parameters = [value for _, value in predicates]
    if relationship["direction"] == "incoming":
        # Match the FK's parent-side semantics for each component, including
        # parent-column affinity and collation, while returning child rows.
        child_alias = _identifier("related_record")
        parent_alias = _identifier("referenced_record")
        relation_columns = relationship["columns"]
        joins = " AND ".join(
            f"{parent_alias}.{_identifier(pair['record_column'])} = "
            f"{child_alias}.{_identifier(pair['related_column'])}"
            for pair in relation_columns
        )
        parent_match = " AND ".join(
            f"{parent_alias}.{_identifier(pair['record_column'])} = ?"
            for pair in relation_columns
        )
        from_clause = f"{_identifier(related_table)} AS {child_alias}"
        where = (
            f"EXISTS (SELECT 1 FROM {_identifier(table)} AS {parent_alias} "
            f"WHERE {joins} AND {parent_match})"
        )
        select_prefix = f"{child_alias}.{_identifier(rowid)}, " if rowid else ""
        select_all = f"{child_alias}.*"
        order_by_columns = [f"{child_alias}.{_identifier(column)}" for column in (primary_key or ([rowid] if rowid else []))]
    else:
        from_clause = _identifier(related_table)
        where = " AND ".join(f"{_identifier(column)} = ?" for column, _ in predicates)
        select_prefix = f"{_identifier(rowid)}, " if rowid else ""
        select_all = "*"
        order_by_columns = [_identifier(column) for column in (primary_key or ([rowid] if rowid else []))]
    total = int(
        connection.execute(
            f"SELECT COUNT(*) FROM {from_clause} WHERE {where}", parameters
        ).fetchone()[0]
    )
    order_by = " ORDER BY " + ", ".join(order_by_columns) if order_by_columns else ""
    query = (
        f"SELECT {select_prefix}{select_all} FROM {from_clause} WHERE {where}"
        f"{order_by} LIMIT ? OFFSET ?"
    )
    query_parameters = [*parameters, page_size, (page - 1) * page_size]
    row_cursor = connection.execute(query, query_parameters)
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
        "query": {"sql": query, "parameters": query_parameters},
    }


def _connection_database_path(connection: sqlite3.Connection) -> Path | None:
    """从 SQLite 主连接读取源文件路径；内存数据库没有可保存本地配置的位置。"""

    row = connection.execute("PRAGMA database_list").fetchone()
    if row is None or not row[2]:
        return None
    return Path(str(row[2])).resolve()


def _config_path(db_path: str | Path) -> Path:
    database = Path(db_path).expanduser().resolve()
    return database.with_name(database.name + ".sqlite-scout.json")


def list_manual_relations(
    db_path: str | Path,
    table: str | None = None,
) -> list[dict[str, Any]]:
    """读取该数据库对应的本地手动关联 sidecar，可按任一端表名过滤。"""

    path = _config_path(db_path)
    try:
        document = (
            json.loads(path.read_text(encoding="utf-8"))
            if path.exists()
            else {"version": 1, "relations": []}
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取本地关联配置：{exc}") from exc
    if (
        not isinstance(document, dict)
        or document.get("version") != 1
        or not isinstance(document.get("relations"), list)
    ):
        raise ValueError("本地关联配置格式不正确")
    relations = document["relations"]
    if table is not None:
        relations = [
            relation
            for relation in relations
            if isinstance(relation, dict)
            and _identifier_key(table)
            in {
                _identifier_key(str(relation.get("source_table", ""))),
                _identifier_key(str(relation.get("target_table", ""))),
            }
        ]
    return [relation for relation in relations if isinstance(relation, dict)]


def save_manual_relation(
    db_path: str | Path,
    table: str,
    related_table: str,
    columns: list[dict[str, str] | tuple[str, str]],
) -> dict[str, Any]:
    """将用户明确选择的字段映射写入源数据库旁的独立 JSON sidecar。"""

    if not columns:
        raise ValueError("至少需要选择一组关联字段")
    database = Path(db_path).expanduser().resolve()
    uri = f"file:{quote(database.as_posix(), safe='/:')}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        _require_table(connection, table)
        _require_table(connection, related_table)
        source_columns = {
            str(row[1])
            for row in connection.execute(f"PRAGMA table_info({_identifier(table)})")
        }
        target_columns = {
            str(row[1])
            for row in connection.execute(f"PRAGMA table_info({_identifier(related_table)})")
        }
    finally:
        connection.close()

    pairs: list[dict[str, str]] = []
    for pair in columns:
        if isinstance(pair, dict):
            source_column = str(pair.get("record_column", pair.get("source_column", "")))
            target_column = str(pair.get("related_column", pair.get("target_column", "")))
        else:
            source_column, target_column = map(str, pair)
        if source_column not in source_columns:
            raise ValueError(f"表 {table} 中找不到字段：{source_column}")
        if target_column not in target_columns:
            raise ValueError(f"表 {related_table} 中找不到字段：{target_column}")
        pairs.append({"source_column": source_column, "target_column": target_column})
    if (
        len({pair["source_column"] for pair in pairs}) != len(pairs)
        or len({pair["target_column"] for pair in pairs}) != len(pairs)
    ):
        raise ValueError("关联字段不能重复")

    identity = json.dumps([table, related_table, pairs], ensure_ascii=False, separators=(",", ":"))
    relation = {
        "id": "manual:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16],
        "source_table": table,
        "target_table": related_table,
        "columns": pairs,
    }
    path = _config_path(database)
    existing = list_manual_relations(database)
    existing = [item for item in existing if item.get("id") != relation["id"]]
    existing.append(relation)
    document = {"version": 1, "relations": existing}
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(document, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary_path, path)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise ValueError(f"无法保存本地关联配置：{exc}") from exc
    return relation


def _count_mapping_matches(
    connection: sqlite3.Connection,
    table: str,
    columns: list[str],
    values: list[Any],
) -> int:
    where = " AND ".join(f"{_identifier(column)} = ?" for column in columns)
    return int(
        connection.execute(
            f"SELECT COUNT(*) FROM {_identifier(table)} WHERE {where}", values
        ).fetchone()[0]
    )
