"""Search literal text across ordinary user tables in a SQLite database."""

from __future__ import annotations

import base64
import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class SearchMatch:
    table: str
    column: str
    value: str
    locator: dict[str, Any] | None
    locator_kind: str | None = None


@dataclass(frozen=True)
class SearchResult:
    matches: list[SearchMatch]
    truncated: bool


__all__ = ["SearchMatch", "SearchResult", "search_text"]


_ASCII_LOWER_TRANSLATION = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
)
_VIRTUAL_TABLE_SQL = re.compile(r"\bCREATE\s+VIRTUAL\s+TABLE\b", re.IGNORECASE)
_WITHOUT_ROWID_SQL = re.compile(r"\bWITHOUT\s+ROWID\b", re.IGNORECASE)


def search_text(
    connection: sqlite3.Connection,
    keyword: str,
    tables: Iterable[str] | str | None = None,
    limit: int = 100,
) -> SearchResult:
    """Find text cells containing ``keyword`` using a SQLite connection.

    Matches are returned in table and declared-column order. ``locator`` is a
    structured locator containing a safe primary key or an available rowid.
    """

    if not isinstance(keyword, str):
        raise ValueError("关键字必须是文本")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("结果数量限制必须是正整数")

    table_names = _selected_tables(connection, tables)
    matches: list[SearchMatch] = []

    for table in table_names:
        quoted_table = _identifier(table)
        columns = _table_columns(connection, table)
        primary_key, rowid_column = _table_locator(connection, table, columns)
        locator_expressions = [_identifier(column) for column in primary_key]
        if rowid_column is not None:
            locator_expressions.append(_identifier(rowid_column))

        for column in columns:
            quoted_column = _identifier(column)
            select_parts = [quoted_column, *locator_expressions]
            remaining = limit - len(matches)
            query_limit = remaining + 1
            sql = (
                f"SELECT {', '.join(select_parts)} FROM {quoted_table} "
                f"WHERE typeof({quoted_column}) = 'text' "
                f"AND instr({quoted_column}, ?) > 0 LIMIT ?"
            )
            rows = connection.execute(sql, (keyword, query_limit)).fetchall()
            if len(rows) > remaining:
                rows = rows[:remaining]
                truncated = True
            else:
                truncated = False

            for row in rows:
                locator = None
                locator_kind = None
                primary_key_values = row[1 : len(primary_key) + 1]
                if primary_key and all(value is not None for value in primary_key_values):
                    locator = _encode_locator(
                        dict(zip(primary_key, primary_key_values))
                    )
                    locator_kind = "primary_key"
                elif rowid_column is not None:
                    locator = _encode_locator(
                        {"__rowid__": row[len(primary_key) + 1]}
                    )
                    locator_kind = "rowid"
                matches.append(
                    SearchMatch(table, column, str(row[0]), locator, locator_kind)
                )

            if truncated:
                return SearchResult(matches, True)

    return SearchResult(matches, False)


def _selected_tables(
    connection: sqlite3.Connection, tables: Iterable[str] | str | None
) -> list[str]:
    eligible = _ordinary_user_tables(connection)
    if tables is None:
        return eligible

    requested = [tables] if isinstance(tables, str) else list(tables)
    by_key = {_identifier_key(name): name for name in eligible}
    selected: list[str] = []
    seen: set[str] = set()
    for name in requested:
        if not isinstance(name, str) or not name or "\x00" in name:
            raise ValueError("表名必须是有效文本")
        key = _identifier_key(name)
        if key not in by_key:
            raise KeyError(f"找不到普通用户表：{name}")
        if key not in seen:
            selected.append(by_key[key])
            seen.add(key)
    return selected


def _ordinary_user_tables(connection: sqlite3.Connection) -> list[str]:
    table_kinds: dict[str, str] = {}
    try:
        rows = connection.execute("PRAGMA main.table_list").fetchall()
    except sqlite3.Error:
        rows = []
    for row in rows:
        if len(row) >= 3 and str(row[0]) == "main":
            table_kinds[_identifier_key(str(row[1]))] = str(row[2])

    rows = connection.execute(
        "SELECT name, sql FROM main.sqlite_master WHERE type = 'table' ORDER BY name"
    ).fetchall()
    tables = []
    for row in rows:
        name = str(row[0])
        if _identifier_key(name).startswith("sqlite_"):
            continue
        kind = table_kinds.get(_identifier_key(name))
        if kind in {"virtual", "shadow"}:
            continue
        definition = row[1]
        if isinstance(definition, str) and _VIRTUAL_TABLE_SQL.search(definition):
            continue
        tables.append(name)
    return tables


def _table_columns(connection: sqlite3.Connection, table: str) -> list[str]:
    rows = connection.execute(f"PRAGMA main.table_xinfo({_identifier(table)})").fetchall()
    return [str(row[1]) for row in rows if int(row[6]) != 1]


def _table_locator(
    connection: sqlite3.Connection, table: str, columns: list[str]
) -> tuple[list[str], str | None]:
    rows = connection.execute(f"PRAGMA main.table_xinfo({_identifier(table)})").fetchall()
    primary_key_rows = sorted(
        (row for row in rows if int(row[5]) > 0), key=lambda row: int(row[5])
    )
    primary_key = [str(row[1]) for row in primary_key_rows]

    if _is_without_rowid(connection, table):
        return primary_key, None

    occupied = {_identifier_key(column) for column in columns}
    rowid_column = next(
        (name for name in ("rowid", "_rowid_", "oid") if _identifier_key(name) not in occupied),
        None,
    )
    return primary_key, rowid_column


def _encode_locator(values: dict[str, Any]) -> dict[str, Any]:
    def encode(value: Any) -> Any:
        if isinstance(value, bytes):
            return {"$blob": base64.b64encode(value).decode("ascii")}
        return value

    return {key: encode(value) for key, value in values.items()}


def _is_without_rowid(connection: sqlite3.Connection, table: str) -> bool:
    try:
        rows = connection.execute("PRAGMA main.table_list").fetchall()
        for row in rows:
            if len(row) >= 5 and str(row[0]) == "main" and _identifier_key(str(row[1])) == _identifier_key(table):
                return bool(row[4])
    except sqlite3.Error:
        pass
    row = connection.execute(
        "SELECT sql FROM main.sqlite_master WHERE type = 'table' AND name = ? COLLATE NOCASE",
        (table,),
    ).fetchone()
    definition = "" if row is None or row[0] is None else str(row[0])
    return _WITHOUT_ROWID_SQL.search(definition) is not None


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _identifier_key(value: str) -> str:
    return value.translate(_ASCII_LOWER_TRANSLATION)
