"""本机保存的具名 SQLite 查询及参数绑定。"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping


def parameter_names(sql: str) -> list[str]:
    """按 SQL 中首次出现顺序提取 SQLite 命名参数，忽略字符串和注释。"""

    def is_name_character(char: str) -> bool:
        return char == "_" or char == "$" or char.isalnum() or ord(char) >= 0x80

    def is_identifier_start(char: str) -> bool:
        return char == "_" or char.isalpha() or ord(char) >= 0x80

    names: list[str] = []
    found: set[str] = set()
    index = 0
    while index < len(sql):
        char = sql[index]
        following = sql[index + 1] if index + 1 < len(sql) else ""
        if char == "-" and following == "-":
            newline = sql.find("\n", index + 2)
            carriage_return = sql.find("\r", index + 2)
            if newline < 0 or (0 <= carriage_return < newline):
                newline = carriage_return
            index = len(sql) if newline < 0 else newline + 1
            continue
        if char == "/" and following == "*":
            closing = sql.find("*/", index + 2)
            index = len(sql) if closing < 0 else closing + 2
            continue
        if char in ("'", '"', "`", "["):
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
            continue
        if is_identifier_start(char):
            index += 1
            while index < len(sql) and is_name_character(sql[index]):
                index += 1
            continue
        if char == "?":
            raise ValueError("查询笔记仅支持 SQLite 命名参数，例如 :customer_id")
        if char in (":", "@", "$") and following and is_name_character(following):
            end = index + 2
            while end < len(sql) and is_name_character(sql[end]):
                end += 1

            while sql.startswith("::", end):
                end += 2
                while end < len(sql) and is_name_character(sql[end]):
                    end += 1

            if end < len(sql) and sql[end] == "(":
                suffix_end = end + 1
                while suffix_end < len(sql) and not sql[suffix_end].isspace() and sql[suffix_end] not in "()":
                    suffix_end += 1
                if suffix_end > end + 1 and suffix_end < len(sql) and sql[suffix_end] == ")":
                    end = suffix_end + 1

            name = sql[index + 1 : end]
            if name not in found:
                names.append(name)
                found.add(name)
            index = end
            continue
        index += 1
    return names


def validate_parameters(sql: str, parameters: Mapping[str, Any] | None) -> dict[str, Any]:
    """校验绑定值与查询中的命名参数一一对应。"""

    if parameters is None:
        values: dict[str, Any] = {}
    elif isinstance(parameters, Mapping):
        if any(not isinstance(name, str) for name in parameters):
            raise ValueError("查询参数名称必须是文本")
        values = dict(parameters)
    else:
        raise ValueError("查询参数必须是名称和值组成的对象")
    names = set(parameter_names(sql))
    missing = sorted(names - values.keys())
    extra = sorted(values.keys() - names)
    if missing:
        raise ValueError(f"请填写查询参数：{', '.join(missing)}")
    if extra:
        raise ValueError(f"查询中没有这些参数：{', '.join(extra)}")
    return values


def default_notebook_path() -> Path:
    """返回 SQLite Scout 本机数据目录中的查询笔记文件路径。"""

    configured = os.environ.get("SQLITE_SCOUT_DATA_DIR")
    if configured:
        data_dir = Path(configured).expanduser()
    elif os.environ.get("XDG_DATA_HOME"):
        data_dir = Path(os.environ["XDG_DATA_HOME"]).expanduser() / "sqlite-scout"
    else:
        data_dir = Path.home() / ".local" / "share" / "sqlite-scout"
    return data_dir / "query-notebook.sqlite3"


class QueryNotebookStore:
    """用独立 SQLite 文件持久保存查询定义，不触碰被查看的数据库。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path).expanduser() if path is not None else default_notebook_path()
        self.legacy_path = self.path.with_name("query-bookmarks.sqlite3")

    def list(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, name, sql, parameter_descriptions, note, database_source, "
                "created_at, updated_at "
                "FROM saved_queries ORDER BY name COLLATE NOCASE, id"
            ).fetchall()
        return [self._record(row) for row in rows]

    def get(self, query_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, name, sql, parameter_descriptions, note, database_source, "
                "created_at, updated_at "
                "FROM saved_queries WHERE id = ?",
                (query_id,),
            ).fetchone()
        return self._record(row) if row else None

    def find(self, reference: str) -> dict[str, Any] | None:
        """按编号或唯一名称查找；跨来源重名时名称无法消除歧义。"""
        query = self.get(reference)
        if query is not None:
            return query
        queries = self.list()
        exact_matches = [item for item in queries if item["name"] == reference]
        if exact_matches:
            return exact_matches[0] if len(exact_matches) == 1 else None
        folded_reference = reference.casefold()
        matches = [item for item in queries if item["name"].casefold() == folded_reference]
        return matches[0] if len(matches) == 1 else None

    def create(
        self,
        name: str,
        sql: str,
        parameter_descriptions: Mapping[str, str] | None = None,
        note: str = "",
        database_source: str | None = None,
    ) -> dict[str, Any]:
        name, sql, descriptions = self._validate_definition(name, sql, parameter_descriptions)
        note = self._validate_note(note)
        database_source = _validate_database_source(database_source)
        query_id = uuid.uuid4().hex
        timestamp = _now()
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO saved_queries "
                    "(id, name, sql, parameter_descriptions, note, database_source, "
                    "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        query_id,
                        name,
                        sql,
                        json.dumps(descriptions, ensure_ascii=False),
                        note,
                        database_source,
                        timestamp,
                        timestamp,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"查询名称已存在：{name}") from exc
        result = self.get(query_id)
        assert result is not None
        return result

    def update(
        self,
        query_id: str,
        name: str,
        sql: str,
        parameter_descriptions: Mapping[str, str] | None = None,
        note: str | None = None,
        database_source: str | None = None,
    ) -> dict[str, Any] | None:
        name, sql, descriptions = self._validate_definition(name, sql, parameter_descriptions)
        if note is not None:
            note = self._validate_note(note)
        if database_source is not None:
            database_source = _validate_database_source(database_source)
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    "UPDATE saved_queries SET name = ?, sql = ?, parameter_descriptions = ?, "
                    "note = COALESCE(?, note), database_source = COALESCE(?, database_source), "
                    "updated_at = ? "
                    "WHERE id = ?",
                    (
                        name,
                        sql,
                        json.dumps(descriptions, ensure_ascii=False),
                        note,
                        database_source,
                        _now(),
                        query_id,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"查询名称已存在：{name}") from exc
        return self.get(query_id) if cursor.rowcount else None

    def copy(self, query_id: str) -> dict[str, Any] | None:
        original = self.get(query_id)
        if original is None:
            return None
        base_name = f"{original['name']} 副本"
        name = base_name
        suffix = 2
        while self._name_exists(name, original["database_source"]):
            name = f"{base_name} {suffix}"
            suffix += 1
        return self.create(
            name,
            original["sql"],
            original["parameter_descriptions"],
            original["note"],
            original["database_source"],
        )

    def delete(self, query_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute("DELETE FROM saved_queries WHERE id = ?", (query_id,))
        return cursor.rowcount > 0

    def _name_exists(self, name: str, database_source: str = "") -> bool:
        with self._connect() as connection:
            return connection.execute(
                "SELECT 1 FROM saved_queries "
                "WHERE database_source = ? AND name = ? COLLATE NOCASE",
                (database_source, name),
            ).fetchone() is not None

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            connection.row_factory = sqlite3.Row
            table_exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'saved_queries'"
            ).fetchone()
            if table_exists is None:
                self._create_saved_queries_table(connection)
            else:
                columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(saved_queries)")
                }
                needs_source_column = "database_source" not in columns
                if needs_source_column or self._has_global_name_constraint(connection):
                    self._rebuild_saved_queries_table(connection, columns)
                else:
                    if "note" not in columns:
                        connection.execute(
                            "ALTER TABLE saved_queries ADD COLUMN note TEXT NOT NULL DEFAULT ''"
                        )
                    if "source_bookmark_id" not in columns:
                        connection.execute(
                            "ALTER TABLE saved_queries ADD COLUMN source_bookmark_id TEXT"
                        )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS saved_queries_source_name "
                "ON saved_queries (database_source, name COLLATE NOCASE)"
            )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS saved_queries_source_bookmark_id "
                "ON saved_queries (source_bookmark_id)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS migrated_query_bookmarks ("
                "bookmark_id TEXT PRIMARY KEY)"
            )
            connection.execute(
                "INSERT OR IGNORE INTO migrated_query_bookmarks (bookmark_id) "
                "SELECT source_bookmark_id FROM saved_queries "
                "WHERE source_bookmark_id IS NOT NULL"
            )
            self._migrate_legacy_bookmarks(connection)
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _create_saved_queries_table(connection: sqlite3.Connection) -> None:
        connection.execute(
            "CREATE TABLE saved_queries ("
            "id TEXT PRIMARY KEY, "
            "name TEXT NOT NULL COLLATE NOCASE, "
            "sql TEXT NOT NULL, "
            "parameter_descriptions TEXT NOT NULL, "
            "note TEXT NOT NULL DEFAULT '', "
            "source_bookmark_id TEXT, "
            "database_source TEXT NOT NULL DEFAULT '', "
            "created_at TEXT NOT NULL, "
            "updated_at TEXT NOT NULL)"
        )

    @staticmethod
    def _has_global_name_constraint(connection: sqlite3.Connection) -> bool:
        for index in connection.execute("PRAGMA index_list(saved_queries)"):
            if not index["unique"]:
                continue
            escaped_name = str(index["name"]).replace('"', '""')
            indexed_columns = [
                row["name"]
                for row in connection.execute(f'PRAGMA index_info("{escaped_name}")')
            ]
            if indexed_columns == ["name"]:
                return True
        return False

    @classmethod
    def _rebuild_saved_queries_table(
        cls, connection: sqlite3.Connection, columns: set[str]
    ) -> None:
        legacy_table = "saved_queries_legacy"
        connection.execute(f"ALTER TABLE saved_queries RENAME TO {legacy_table}")
        cls._create_saved_queries_table(connection)
        fields = (
            "id",
            "name",
            "sql",
            "parameter_descriptions",
            "note",
            "source_bookmark_id",
            "database_source",
            "created_at",
            "updated_at",
        )
        defaults = {
            "note": "''",
            "source_bookmark_id": "NULL",
            "database_source": "''",
        }
        expressions = [field if field in columns else defaults[field] for field in fields]
        selected_fields = ", ".join(fields)
        selected_values = ", ".join(expressions)
        connection.execute(
            f"INSERT INTO saved_queries ({selected_fields}) "
            f"SELECT {selected_values} FROM {legacy_table}"
        )
        connection.execute(f"DROP TABLE {legacy_table}")

    @staticmethod
    def _validate_definition(
        name: str,
        sql: str,
        parameter_descriptions: Mapping[str, str] | None,
    ) -> tuple[str, str, dict[str, str]]:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("查询名称不能为空")
        if not isinstance(sql, str) or not sql.strip():
            raise ValueError("SQL 查询不能为空")
        names = parameter_names(sql)
        if parameter_descriptions is None:
            supplied: dict[str, str] = {}
        elif isinstance(parameter_descriptions, Mapping) and all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in parameter_descriptions.items()
        ):
            supplied = dict(parameter_descriptions)
        else:
            raise ValueError("参数说明必须是参数名和值组成的对象")
        unknown = sorted(supplied.keys() - set(names))
        if unknown:
            raise ValueError(f"SQL 中没有这些参数：{', '.join(unknown)}")
        descriptions = {parameter: supplied.get(parameter, "").strip() for parameter in names}
        return name.strip(), sql.strip(), descriptions

    @staticmethod
    def _record(row: sqlite3.Row) -> dict[str, Any]:
        descriptions = json.loads(row["parameter_descriptions"])
        return {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "sql": str(row["sql"]),
            "parameter_descriptions": descriptions,
            "parameter_names": _record_parameter_names(str(row["sql"])),
            "note": str(row["note"]),
            "database_source": str(row["database_source"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _migrate_legacy_bookmarks(self, connection: sqlite3.Connection) -> None:
        if not self.legacy_path.is_file():
            return
        with sqlite3.connect(self.legacy_path, timeout=5) as legacy:
            legacy.row_factory = sqlite3.Row
            table = legacy.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'query_bookmarks'"
            ).fetchone()
            if table is None:
                return
            columns = {
                str(row["name"])
                for row in legacy.execute("PRAGMA table_info(query_bookmarks)")
            }
            source_column = "database_source" if "database_source" in columns else "''"
            migration_column = (
                "notebook_migration_enabled"
                if "notebook_migration_enabled" in columns
                else "1"
            )
            bookmarks = legacy.execute(
                "SELECT id, name, sql, note, "
                f"{source_column} AS database_source, "
                f"{migration_column} AS notebook_migration_enabled, created_at, updated_at "
                "FROM query_bookmarks ORDER BY created_at, id"
            ).fetchall()

        for bookmark in bookmarks:
            if not bookmark["notebook_migration_enabled"]:
                continue
            source_id = str(bookmark["id"])
            cursor = connection.execute(
                "INSERT OR IGNORE INTO migrated_query_bookmarks (bookmark_id) VALUES (?)",
                (source_id,),
            )
            if cursor.rowcount == 0:
                continue

            original_name = str(bookmark["name"])
            database_source = str(bookmark["database_source"])
            name = self._available_migrated_name(connection, original_name, database_source)
            sql = str(bookmark["sql"])
            try:
                names = parameter_names(sql)
            except ValueError:
                names = []
            descriptions = {parameter: "" for parameter in names}
            query_id = source_id
            if connection.execute("SELECT 1 FROM saved_queries WHERE id = ?", (query_id,)).fetchone():
                query_id = uuid.uuid4().hex
            connection.execute(
                "INSERT INTO saved_queries "
                "(id, name, sql, parameter_descriptions, note, source_bookmark_id, "
                "database_source, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    query_id,
                    name,
                    sql,
                    json.dumps(descriptions, ensure_ascii=False),
                    str(bookmark["note"]),
                    source_id,
                    database_source,
                    str(bookmark["created_at"]),
                    str(bookmark["updated_at"]),
                ),
            )

    @staticmethod
    def _available_migrated_name(
        connection: sqlite3.Connection, original_name: str, database_source: str
    ) -> str:
        if not connection.execute(
            "SELECT 1 FROM saved_queries WHERE database_source = ? "
            "AND name = ? COLLATE NOCASE",
            (database_source, original_name),
        ).fetchone():
            return original_name
        suffix = "（旧收藏）"
        candidate = original_name[: 100 - len(suffix)] + suffix
        number = 2
        while connection.execute(
            "SELECT 1 FROM saved_queries WHERE database_source = ? "
            "AND name = ? COLLATE NOCASE",
            (database_source, candidate),
        ).fetchone():
            suffix = f"（旧收藏 {number}）"
            candidate = original_name[: 100 - len(suffix)] + suffix
            number += 1
        return candidate

    @staticmethod
    def _validate_note(note: str) -> str:
        if not isinstance(note, str):
            raise ValueError("查询备注必须是文本")
        note = note.strip()
        if len(note) > 2000:
            raise ValueError("查询备注不能超过 2000 个字符")
        if "\x00" in note:
            raise ValueError("查询备注不能包含无效字符")
        return note


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate_database_source(database_source: str | None) -> str:
    if database_source is None:
        return ""
    if not isinstance(database_source, str) or "\x00" in database_source:
        raise ValueError("数据库来源必须是有效文本")
    return database_source


def _record_parameter_names(sql: str) -> list[str]:
    try:
        return parameter_names(sql)
    except ValueError:
        # Older SQL bookmarks may contain positional placeholders. Keep them
        # accessible for editing even though saved parameter queries require names.
        return []


__all__ = [
    "QueryNotebookStore",
    "default_notebook_path",
    "parameter_names",
    "validate_parameters",
]
