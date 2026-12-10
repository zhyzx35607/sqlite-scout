"""网页快照差异界面。"""

from __future__ import annotations

import base64
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, render_template, request

from ..snapshot_diff import (
    SnapshotDiffError,
    _column_changes as compare_column_changes,
    compare_databases,
    describe_database,
)


def create_blueprint() -> Blueprint:
    """创建可挂载到只读浏览器 Flask 应用的快照对比页面。"""

    blueprint = Blueprint(
        "snapshot_diff",
        __name__,
        template_folder="templates",
        static_folder="static",
    )

    @blueprint.get("/")
    def index() -> str:
        return render_template("snapshot_diff.html")

    @blueprint.post("/api/inspect")
    def inspect() -> Any:
        try:
            with _uploaded_pair() as (before, after):
                before_schema = _describe(before)
                after_schema = _describe(after)
            all_names = sorted(set(before_schema) | set(after_schema), key=str.casefold)
            structure = []
            for name in all_names:
                old_table = before_schema.get(name)
                new_table = after_schema.get(name)
                if old_table is None:
                    status = "新增表"
                    column_changes = []
                elif new_table is None:
                    status = "删除表"
                    column_changes = []
                else:
                    column_changes = compare_column_changes(
                        old_table["column_definitions"], new_table["column_definitions"]
                    )
                    status = "字段变化" if column_changes else "无结构变化"
                structure.append(
                    {
                        "name": name,
                        "status": status,
                        "before_count": old_table["count"] if old_table else None,
                        "after_count": new_table["count"] if new_table else None,
                        "column_changes": column_changes,
                    }
                )
            common = sorted(set(before_schema) & set(after_schema), key=str.casefold)
            tables = []
            for name in common:
                before_columns = before_schema[name]["columns"]
                after_columns = after_schema[name]["columns"]
                common_names = set(before_columns) & set(after_columns)
                common_columns = [column for column in after_columns if column in common_names]
                old_key = before_schema[name]["primary_key"]
                new_key = after_schema[name]["primary_key"]
                tables.append(
                    {
                        "name": name,
                        "before_count": before_schema[name]["count"],
                        "after_count": after_schema[name]["count"],
                        "columns": common_columns,
                        "primary_key": old_key if old_key == new_key else [],
                    }
                )
            return jsonify({"tables": tables, "all_tables": structure})
        except (ValueError, SnapshotDiffError, sqlite3.Error, OSError) as exc:
            return _error(exc)

    @blueprint.post("/api/compare")
    def compare() -> Any:
        body = request.form
        table = body.get("table", "")
        mode = body.get("mode", "primary")
        keys = [item.strip() for item in body.get("keys", "").split(",") if item.strip()]
        if not table:
            return jsonify({"error": "请选择一张两边都存在的表。"}), 400
        try:
            with _uploaded_pair() as (before, after):
                schema_before = _describe(before)
                schema_after = _describe(after)
                if table not in schema_before or table not in schema_after:
                    raise ValueError(f"两份数据库中都必须存在表：{table}")
                if mode == "primary":
                    old_key = schema_before[table]["primary_key"]
                    new_key = schema_after[table]["primary_key"]
                    if not old_key or old_key != new_key:
                        raise ValueError("两边没有相同的主键，请改用“指定匹配字段”。")
                    keys = old_key
                elif mode != "custom" or not keys:
                    raise ValueError("请选择自动主键，或至少指定一个匹配字段。")

                valid_columns = set(schema_before[table]["columns"]) & set(schema_after[table]["columns"])
                unknown = [column for column in keys if column not in valid_columns]
                if unknown:
                    raise ValueError(f"匹配字段必须同时存在于两边：{', '.join(unknown)}")
                specs = None if mode == "primary" else [f"{table}={','.join(keys)}"]
                result = compare_databases(before, after, tables=[table], key_specs=specs)
            compared = result["tables"][0]
            if compared["key_problem"]:
                raise ValueError(compared["key_problem"])
            if not compared["key_columns"]:
                raise ValueError(compared["data_note"] or "无法安全匹配记录。")
            records = [
                _json_safe(record)
                for record in compared["records"]
            ]
            counts = {
                status: sum(record["status"] == status for record in records)
                for status in ("新增", "删除", "修改")
            }
            return jsonify(
                {
                    "table": table,
                    "before_count": compared["before_count"],
                    "after_count": compared["after_count"],
                    "key_columns": compared["key_columns"],
                    "key_source": "自动主键" if mode == "primary" else "指定匹配字段",
                    "column_changes": _json_safe(compared["column_changes"]),
                    "records": records,
                    "counts": counts,
                }
            )
        except (ValueError, SnapshotDiffError, sqlite3.Error, OSError) as exc:
            return _error(exc)

    return blueprint


class _uploaded_pair:
    """将浏览器选择的文件临时落到当前工作目录，使用后立即清理。"""

    def __enter__(self) -> tuple[Path, Path]:
        before = request.files.get("before")
        after = request.files.get("after")
        if before is None or after is None or not before.filename or not after.filename:
            raise ValueError("请选择变化前和变化后的 SQLite 文件。")
        self._directory = tempfile.TemporaryDirectory(prefix=".sqlite-scout-diff-", dir=Path.cwd())
        try:
            root = Path(self._directory.name)
            before_path = root / "before.sqlite"
            after_path = root / "after.sqlite"
            before.save(before_path)
            after.save(after_path)
            return before_path, after_path
        except Exception:
            self._directory.cleanup()
            raise

    def __exit__(self, *_: object) -> None:
        self._directory.cleanup()


def _describe(path: Path) -> dict[str, dict[str, Any]]:
    metadata = describe_database(path)
    return {
        table["name"]: {
            "columns": [column["name"] for column in table["columns"]],
            "column_definitions": table["columns"],
            "primary_key": table["primary_key"],
            "count": table["count"],
        }
        for table in metadata["tables"]
    }


def _json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"base64": base64.b64encode(value).decode("ascii")}
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    return value


def _error(exc: Exception) -> Any:
    return jsonify({"error": str(exc)}), 400
