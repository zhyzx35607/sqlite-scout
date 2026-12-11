"""两份 SQLite 表的数据差异页面。"""

from __future__ import annotations

import base64
import math
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, render_template, request

from ..table_data_diff import TableDataDiffError, compare_tables, describe_database


def create_blueprint() -> Blueprint:
    """创建可挂载到 SQLite Scout 的只读表数据差异界面。"""

    blueprint = Blueprint(
        "table_data_diff",
        __name__,
        template_folder="templates",
        static_folder="static",
    )

    @blueprint.get("/")
    def index() -> str:
        return render_template("table_data_diff.html")

    @blueprint.post("/api/inspect")
    def inspect() -> Any:
        try:
            with _uploaded_pair() as (before, after):
                old_tables = _table_map(describe_database(before))
                new_tables = _table_map(describe_database(after))
            return jsonify(
                {
                    "before_tables": list(old_tables.values()),
                    "after_tables": list(new_tables.values()),
                }
            )
        except (TableDataDiffError, ValueError, sqlite3.Error, OSError) as exc:
            return _error(exc)

    @blueprint.post("/api/compare")
    def compare() -> Any:
        before_table = request.form.get("before_table", "")
        after_table = request.form.get("after_table", "")
        keys = [item for item in request.form.getlist("keys") if item]
        columns = [item for item in request.form.getlist("compare_columns") if item]
        if not before_table or not after_table:
            return jsonify({"error": "请分别选择变化前和变化后的表。"}), 400
        if not keys:
            return jsonify({"error": "请选择一个或多个比较键字段。"}), 400
        try:
            with _uploaded_pair() as (before, after):
                result = compare_tables(
                    before,
                    after,
                    before_table,
                    after_table,
                    keys,
                    columns,
                )
            return jsonify(_json_safe(result))
        except (TableDataDiffError, ValueError, sqlite3.Error, OSError) as exc:
            return _error(exc)

    return blueprint


class _uploaded_pair:
    """将浏览器选择的两份数据库暂存到工作区，处理后立即清理。"""

    def __enter__(self) -> tuple[Path, Path]:
        before_upload = request.files.get("before")
        after_upload = request.files.get("after")
        if (
            before_upload is None
            or after_upload is None
            or not before_upload.filename
            or not after_upload.filename
        ):
            raise ValueError("请先选择变化前和变化后的 SQLite 数据库文件。")
        self._directory = tempfile.TemporaryDirectory(
            prefix=".sqlite-scout-table-data-diff-", dir=Path.cwd()
        )
        try:
            root = Path(self._directory.name)
            before_path = root / "before.sqlite"
            after_path = root / "after.sqlite"
            before_upload.save(before_path)
            after_upload.save(after_path)
            return before_path, after_path
        except Exception:
            self._directory.cleanup()
            raise

    def __exit__(self, *_: object) -> None:
        self._directory.cleanup()


def _table_map(metadata: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        table["name"]: {
            "name": table["name"],
            "columns": table["columns"],
            "primary_key": table["primary_key"],
        }
        for table in metadata["tables"]
    }


def _json_safe(value: Any) -> Any:
    if isinstance(value, int) and abs(value) > 2**53 - 1:
        return {"integer": str(value)}
    if isinstance(value, float) and not math.isfinite(value):
        return {"real": str(value)}
    if isinstance(value, bytes):
        return {"base64": base64.b64encode(value).decode("ascii")}
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _error(exc: Exception) -> Any:
    return jsonify({"error": str(exc)}), 400


__all__ = ["create_blueprint"]
