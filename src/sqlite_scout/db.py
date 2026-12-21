"""SQLite 只读访问工具。

所有浏览和查询连接都以 ``mode=ro`` 打开，避免网页和命令行意外修改源数据库。
"""
from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import quote

from .query_notebook import validate_parameters


class DatabaseError(RuntimeError):
    """向用户展示的数据库错误。"""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool = False


_READ_SQL = re.compile(r"^(?:\ufeff|\s)*(?:--[^\n]*(?:\n|$)|/\*.*?\*/\s*)*(select|with|pragma|explain|values)\b", re.I | re.S)


class SQLiteReader:
    """打开一个 SQLite 文件并提供表结构、分页和只读查询。"""

    def __init__(self, database: str | Path):
        self.path = Path(database).expanduser().resolve()
        if not self.path.exists():
            raise DatabaseError(f"找不到数据库文件：{self.path}")
        if not self.path.is_file():
            raise DatabaseError(f"数据库路径不是文件：{self.path}")
        # URI mode=ro 让 SQLite 在连接层面拒绝任何写入。
        uri_path = quote(self.path.as_posix(), safe="/:")
        uri = f"file:{uri_path}?mode=ro"
        try:
            self.connection = sqlite3.connect(uri, uri=True)
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA query_only = ON")
            # Opening an arbitrary file with sqlite3.connect succeeds lazily;
            # force a harmless schema read so invalid files fail immediately.
            self.connection.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        except sqlite3.Error as exc:
            connection = getattr(self, "connection", None)
            if connection is not None:
                connection.close()
            raise DatabaseError(f"无法打开 SQLite 数据库：{exc}") from exc

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "SQLiteReader":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def list_tables(self, search: str = "") -> list[str]:
        """列出用户表，search 按名称不区分大小写过滤。"""
        pattern = f"%{search}%"
        cur = self.connection.execute(
            """SELECT name FROM sqlite_master
               WHERE type = 'table' AND name NOT GLOB 'sqlite_*'
                 AND lower(name) LIKE lower(?)
               ORDER BY name""",
            (pattern,),
        )
        return [str(row[0]) for row in cur.fetchall()]

    def table_info(self, table: str) -> list[dict[str, Any]]:
        name = self._identifier(table)
        try:
            rows = self.connection.execute(f"PRAGMA table_info({name})").fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"读取表结构失败：{exc}") from exc
        return [
            {
                "cid": int(row[0]),
                "name": str(row[1]),
                "type": str(row[2] or ""),
                "notnull": bool(row[3]),
                "default": row[4],
                "pk": bool(row[5]),
                # PRAGMA table_info reports the declared position of a column
                # within a composite primary key. Preserve it separately from
                # the public boolean marker so callers can retain PK order.
                "pk_order": int(row[5]),
            }
            for row in rows
        ]

    def foreign_key_check(self, table: str | None = None) -> list[dict[str, Any]]:
        """返回外键声明、违规计数及可定位的失联原始行。"""
        tables = self.list_tables()
        if table is not None:
            row = self.connection.execute(
                """SELECT name FROM sqlite_master
                   WHERE type = 'table' AND name = ? COLLATE NOCASE
                     AND name NOT GLOB 'sqlite_*'""",
                (table,),
            ).fetchone()
            if row is None:
                raise DatabaseError(f"找不到用户表：{table}")
            tables = [str(row[0])]

        specs: list[dict[str, Any]] = []
        table_results = [{"table": name, "foreign_keys": []} for name in tables]
        try:
            for table_result in table_results:
                child_table = str(table_result["table"])
                rows = self.connection.execute(
                    f"PRAGMA foreign_key_list({self._identifier(child_table)})"
                ).fetchall()
                grouped: dict[int, list[sqlite3.Row]] = {}
                for row in rows:
                    grouped.setdefault(int(row[0]), []).append(row)

                for identifier, group in sorted(grouped.items()):
                    group.sort(key=lambda row: int(row[1]))
                    declared_parent = str(group[0][2])
                    parent_row = self.connection.execute(
                        """SELECT name FROM sqlite_master
                           WHERE type = 'table' AND name = ? COLLATE NOCASE""",
                        (declared_parent,),
                    ).fetchone()
                    parent_table = str(parent_row[0]) if parent_row else declared_parent
                    parent_primary_key = [
                        column["name"]
                        for column in sorted(
                            self.table_info(parent_table), key=lambda item: item["pk_order"]
                        )
                        if column["pk_order"] > 0
                    ] if parent_row else []
                    columns = []
                    for row in group:
                        sequence = int(row[1])
                        parent_column = row[4]
                        if parent_column is None and sequence < len(parent_primary_key):
                            parent_column = parent_primary_key[sequence]
                        columns.append(
                            {
                                "child": str(row[3]),
                                "parent": None if parent_column is None else str(parent_column),
                            }
                        )
                    spec = {
                        "table": child_table,
                        "id": identifier,
                        "parent": parent_table,
                        "columns": columns,
                        "violations": [],
                    }
                    table_result["foreign_keys"].append(spec)
                    specs.append(spec)

            pragma = "PRAGMA foreign_key_check"
            if table is not None:
                pragma += f"({self._identifier(str(tables[0]))})"
            violations = self.connection.execute(pragma).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"检查外键失败：{exc}") from exc

        specs_by_key = {
            (str(spec["table"]), int(spec["id"])): spec for spec in specs
        }
        for row in violations:
            key = (str(row[0]), int(row[3]))
            spec = specs_by_key.get(key)
            if spec is not None:
                spec["violations"].append({"rowid": row[1]})

        for spec in specs:
            violation_rows = spec["violations"]
            if not violation_rows:
                continue
            alias = self._rowid_alias(str(spec["table"]))
            if alias is not None and all(item["rowid"] is not None for item in violation_rows):
                for item in violation_rows:
                    item["raw_row"] = self._row_by_rowid(str(spec["table"]), alias, item["rowid"])
                    item["location_note"] = (
                        "SQLite rowid" if item["raw_row"] is not None
                        else "无法通过 rowid 读取该条原始行"
                    )
            else:
                raw_rows = self._unmatched_foreign_key_rows(spec)
                if raw_rows is not None and len(raw_rows) == len(violation_rows):
                    for item, raw_row in zip(violation_rows, raw_rows):
                        item["raw_row"] = raw_row
                        item["location_note"] = "无法通过 rowid 定位；已按外键字段核验并展开原始行"
                else:
                    note = "无法可靠定位具体原始行；仍保留 SQLite 检出的违规计数"
                    if raw_rows is not None:
                        note += f"（外键字段核验得到 {len(raw_rows)} 行，与 SQLite 的 {len(violation_rows)} 条违规不一致）"
                    for item in violation_rows:
                        item["raw_row"] = None
                        item["location_note"] = note

        return table_results

    def _rowid_alias(self, table: str) -> str | None:
        columns = {
            str(column[1]).casefold()
            for column in self.connection.execute(
                f"PRAGMA table_xinfo({self._identifier(table)})"
            ).fetchall()
        }
        return next(
            (name for name in ("rowid", "_rowid_", "oid") if name.casefold() not in columns),
            None,
        )

    def _row_by_rowid(self, table: str, alias: str, rowid: Any) -> dict[str, Any] | None:
        try:
            cursor = self.connection.execute(
                f"SELECT * FROM {self._identifier(table)} WHERE {self._identifier(alias)} = ?",
                (rowid,),
            )
            row = cursor.fetchone()
        except sqlite3.Error:
            return None
        if row is None:
            return None
        return {str(column[0]): row[index] for index, column in enumerate(cursor.description or [])}

    def _unmatched_foreign_key_rows(self, foreign_key: dict[str, Any]) -> list[dict[str, Any]] | None:
        parent_table = str(foreign_key["parent"])
        columns = foreign_key["columns"]
        if not columns or any(column["parent"] is None for column in columns):
            return None
        child_alias = "child_row"
        parent_alias = "parent_row"
        child_identifier = self._identifier(str(foreign_key["table"]))
        parent_identifier = self._identifier(parent_table)
        non_null = " AND ".join(
            f"{child_alias}.{self._identifier(str(column['child']))} IS NOT NULL"
            for column in columns
        )
        matches = " AND ".join(
            f"{parent_alias}.{self._identifier(str(column['parent']))} = "
            f"+{child_alias}.{self._identifier(str(column['child']))}"
            for column in columns
        )
        sql = (
            f"SELECT {child_alias}.* FROM {child_identifier} AS {child_alias} "
            f"WHERE {non_null} AND NOT EXISTS ("
            f"SELECT 1 FROM {parent_identifier} AS {parent_alias} WHERE {matches})"
        )
        try:
            cursor = self.connection.execute(sql)
            return [
                {str(column[0]): row[index] for index, column in enumerate(cursor.description or [])}
                for row in cursor.fetchall()
            ]
        except sqlite3.Error:
            return None

    def table_indexes(self, table: str) -> list[dict[str, Any]]:
        """读取索引键的声明顺序、属性和原始定义，不包含辅助存储列。"""
        name = self._identifier(table)
        try:
            indexes = []
            for row in self.connection.execute(f"PRAGMA main.index_list({name})").fetchall():
                index_name = str(row[1])
                terms = self.connection.execute(
                    f"PRAGMA main.index_xinfo({self._identifier(index_name)})"
                ).fetchall()
                definition = self.connection.execute(
                    "SELECT sql FROM main.sqlite_master WHERE type = 'index' AND name = ?",
                    (index_name,),
                ).fetchone()
                indexes.append(
                    {
                        "name": index_name,
                        "unique": bool(row[2]),
                        "origin": str(row[3]),
                        "partial": bool(row[4]),
                        "columns": [
                            {
                                "seqno": int(term[0]),
                                "cid": int(term[1]),
                                "name": None if term[2] is None else str(term[2]),
                                "descending": bool(term[3]),
                                "collation": None if term[4] is None else str(term[4]),
                            }
                            for term in sorted(terms, key=lambda term: int(term[0]))
                            if int(term[5]) == 1
                        ],
                        "sql": definition[0] if definition else None,
                    }
                )
            return sorted(indexes, key=lambda index: index["name"])
        except sqlite3.Error as exc:
            raise DatabaseError(f"读取表 {table} 的索引失败：{exc}") from exc

    def preview(self, table: str, page: int = 1, page_size: int = 50) -> QueryResult:
        if page < 1:
            raise DatabaseError("页码必须大于等于 1")
        if page_size < 1 or page_size > 500:
            raise DatabaseError("每页数量必须在 1 到 500 之间")
        name = self._identifier(table)
        offset = (page - 1) * page_size
        try:
            cur = self.connection.execute(f"SELECT * FROM {name} LIMIT ? OFFSET ?", (page_size, offset))
            rows = [list(row) for row in cur.fetchall()]
        except sqlite3.Error as exc:
            raise DatabaseError(f"读取数据失败：{exc}") from exc
        return QueryResult([str(col[0]) for col in (cur.description or [])], rows)

    def export_table_json(self, table: str, destination: str | Path) -> int:
        """将用户表导出为 UTF-8 JSON 数组，返回导出的数据行数。"""
        self._identifier(table)
        try:
            row = self.connection.execute(
                """SELECT name FROM sqlite_master
                   WHERE type = 'table' AND name = ? COLLATE NOCASE
                     AND name NOT GLOB 'sqlite_*'""",
                (table,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise DatabaseError(f"检查表失败：{exc}") from exc
        if row is None:
            raise DatabaseError(f"找不到用户表：{table}")

        name = self._identifier(str(row[0]))
        try:
            cursor = self.connection.execute(f"SELECT * FROM {name}")
        except sqlite3.Error as exc:
            raise DatabaseError(f"读取表数据失败：{exc}") from exc

        columns = [str(column[0]) for column in (cursor.description or [])]
        row_count = 0
        temporary_path: Path | None = None
        try:
            path = Path(destination).expanduser().resolve()
            if path == self.path or (
                path.exists() and os.path.samefile(path, self.path)
            ):
                raise DatabaseError("导出路径不能覆盖源数据库文件")
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary_path = Path(handle.name)
                handle.write("[")
                first_row = True
                while rows := cursor.fetchmany(500):
                    for values in rows:
                        record = {
                            column: (
                                {"$type": "blob", "base64": base64.b64encode(value).decode("ascii")}
                                if isinstance(value, bytes) else value
                            )
                            for column, value in zip(columns, values)
                        }
                        if not first_row:
                            handle.write(",\n")
                        json.dump(record, handle, ensure_ascii=False, allow_nan=False)
                        first_row = False
                        row_count += 1
                handle.write("]\n")
            os.replace(temporary_path, path)
            temporary_path = None
        except sqlite3.Error as exc:
            raise DatabaseError(f"读取表数据失败：{exc}") from exc
        except (OSError, TypeError, ValueError) as exc:
            raise DatabaseError(f"写入 JSON 文件失败：{exc}") from exc
        finally:
            cursor.close()
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
        return row_count

    def run_query(
        self,
        sql: str,
        max_rows: int = 1000,
        parameters: Mapping[str, Any] | None = None,
    ) -> QueryResult:
        """执行只读 SQL，最多读取 max_rows 行，可选绑定命名参数。"""
        statement = sql.strip()
        if not statement:
            raise DatabaseError("请输入 SQL 查询")
        if not _READ_SQL.match(statement):
            raise DatabaseError("仅支持只读查询（SELECT、WITH、PRAGMA、EXPLAIN 或 VALUES）")
        if max_rows < 1:
            raise DatabaseError("结果行数限制必须大于 0")
        try:
            cur = execute_read_only_query(self.connection, statement, parameters)
            rows = [list(row) for row in cur.fetchmany(max_rows + 1)]
        except sqlite3.Error as exc:
            raise DatabaseError(f"SQL 执行失败：{exc}") from exc
        truncated = len(rows) > max_rows
        if truncated:
            rows = rows[:max_rows]
        columns = [str(col[0]) for col in (cur.description or [])]
        return QueryResult(columns, rows, truncated)

    @staticmethod
    def _identifier(value: str) -> str:
        """仅允许真实 SQLite 标识符，使用双引号转义。"""
        if not value or "\x00" in value:
            raise DatabaseError("无效的表名")
        # sqlite_master 中的表名可以包含空格和中文，但不能包含 NUL。
        return '"' + value.replace('"', '""') + '"'


def execute_read_only_query(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Mapping[str, Any] | None = None,
) -> sqlite3.Cursor:
    """校验只读查询并使用命名参数映射执行，返回 SQLite 游标。"""
    statement = sql.strip()
    if not statement:
        raise ValueError("请输入 SQL 查询")
    if not _READ_SQL.match(statement):
        raise ValueError("仅支持只读查询（SELECT、WITH、PRAGMA、EXPLAIN 或 VALUES）")
    bound_parameters = validate_parameters(statement, parameters)
    return connection.execute(statement, bound_parameters)


def export_query_csv(
    connection: sqlite3.Connection,
    sql: str,
    destination: str | Path,
    parameters: Mapping[str, Any] | None = None,
) -> int:
    """分块执行只读查询并导出完整 CSV，返回写入的数据行数。"""
    cursor = execute_read_only_query(connection, sql, parameters)
    columns = [str(column[0]) for column in (cursor.description or [])]
    if not columns:
        raise ValueError("该语句没有可导出的查询结果。")

    path = Path(destination).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    row_count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        while rows := cursor.fetchmany(500):
            writer.writerows(rows)
            row_count += len(rows)
    return row_count


def result_to_csv(result: QueryResult, destination: str | Path | None = None) -> str | None:
    """将查询结果写入 CSV；destination 为空时返回字符串。"""
    if destination is None:
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        if result.columns:
            writer.writerow(result.columns)
        writer.writerows(result.rows)
        return output.getvalue()
    path = Path(destination).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        if result.columns:
            writer.writerow(result.columns)
        writer.writerows(result.rows)
    return None


def format_table(result: QueryResult) -> str:
    """生成适合终端查看的紧凑表格。"""
    if not result.columns:
        return "（查询没有返回列）"
    values = [[_display(value) for value in row] for row in result.rows]
    widths = [len(str(col)) for col in result.columns]
    for row in values:
        for index, value in enumerate(row):
            if index < len(widths):
                widths[index] = min(max(widths[index], len(value)), 60)
    def line(row: Sequence[str]) -> str:
        return " | ".join(str(value)[:widths[i]].ljust(widths[i]) for i, value in enumerate(row))
    separator = "-+-".join("-" * width for width in widths)
    output = [line(result.columns), separator]
    output.extend(line(row) for row in values)
    if result.truncated:
        output.append(f"（结果过多，仅显示前 {len(result.rows)} 行）")
    if not result.rows:
        output.append("（无数据）")
    return "\n".join(output)


def _display(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        return value.hex()
    return str(value)
