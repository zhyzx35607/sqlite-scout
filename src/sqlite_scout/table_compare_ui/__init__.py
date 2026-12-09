"""网页端 SQLite 表数据快照比较。"""

from __future__ import annotations

import base64
import math
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify, render_template, request

from ..table_compare import TableCompareError, compare_table, describe_database


def create_blueprint() -> Blueprint:
    """创建通过浏览器选择两份 SQLite 文件的只读比较页面。"""

    blueprint = Blueprint(
        "table_compare",
        __name__,
        template_folder="templates",
        static_folder="static",
    )

    @blueprint.get("/")
    def index() -> str:
        return render_template("table_compare.html")

    @blueprint.post("/api/inspect")
    def inspect() -> Any:
        try:
            with _uploaded_pair() as (before, after):
                old_tables = _table_map(describe_database(before))
                new_tables = _table_map(describe_database(after))
            return jsonify(
                {
                    "before_tables": [{"name": name, **details} for name, details in old_tables.items()],
                    "after_tables": [{"name": name, **details} for name, details in new_tables.items()],
                }
            )
        except (TableCompareError, ValueError, sqlite3.Error, OSError) as exc:
            return _error(exc)

    @blueprint.post("/api/compare")
    def compare() -> Any:
        table = request.form.get("table", "")
        after_table = request.form.get("after_table", "")
        keys = [item for item in request.form.getlist("keys") if item]
        if not table or not after_table:
            return jsonify({"error": "请分别选择变化前和变化后的表。"}), 400
        if not keys:
            return jsonify({"error": "请选择至少一个匹配字段。首版要求匹配键在两边都非空且唯一。"}), 400
        try:
            with _uploaded_pair() as (before, after):
                result = compare_table(before, after, table, keys, after_table=after_table)
            return jsonify(_json_safe(result))
        except (TableCompareError, ValueError, sqlite3.Error, OSError) as exc:
            return _error(exc)

    return blueprint


class _uploaded_pair:
    """将浏览器选中的快照暂存到工作区，比较完成后立即删除。"""

    def __enter__(self) -> tuple[Path, Path]:
        before_upload = request.files.get("before")
        after_upload = request.files.get("after")
        if (
            before_upload is None
            or after_upload is None
            or not before_upload.filename
            or not after_upload.filename
        ):
            raise ValueError("请先选择变化前和变化后的 SQLite 文件。")
        self._directory = tempfile.TemporaryDirectory(
            prefix=".sqlite-scout-table-compare-", dir=Path.cwd()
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
            "columns": [column["name"] if isinstance(column, dict) else column for column in table["columns"]],
            "primary_key": table["primary_key"],
            "count": table.get("count"),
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
