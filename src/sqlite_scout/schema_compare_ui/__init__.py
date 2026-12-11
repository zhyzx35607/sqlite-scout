"""网页端 SQLite 表结构比较。"""

from __future__ import annotations

import sqlite3
import tempfile
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from flask import Blueprint, Response, abort, jsonify, render_template, request

from ..schema_catalog import SchemaCatalogError, describe_database, search_catalog
from ..schema_compare import SchemaCompareError, compare_databases, format_report, write_csv, write_html


def create_blueprint() -> Blueprint:
    """创建通过浏览器上传两个数据库文件的只读结构比较页面。"""

    blueprint = Blueprint(
        "schema_compare",
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    snapshots = _CatalogSnapshots()

    @blueprint.get("/")
    def index() -> str:
        return render_template("schema_compare.html")

    @blueprint.post("/api/compare")
    def compare() -> Any:
        try:
            with _uploaded_pair() as (before, after, before_name, after_name):
                result = compare_databases(before, after)
                result["before"] = before_name
                result["after"] = after_name
                catalogs = {"before": describe_database(before), "after": describe_database(after)}
                catalogs["before"]["source"] = before_name
                catalogs["after"]["source"] = after_name
                result["comparison_id"] = snapshots.remember(catalogs)
                return jsonify(result)
        except (SchemaCompareError, SchemaCatalogError, ValueError, sqlite3.Error, OSError) as exc:
            return _error(exc)

    @blueprint.get("/catalog/<comparison_id>/<side>")
    def catalog(comparison_id: str, side: str) -> str:
        snapshot = snapshots.get(comparison_id, side)
        if snapshot is None:
            abort(404, description="结构说明已过期或不存在，请重新比较。")
        table_name = request.args.get("table", "")
        query = request.args.get("q", "").strip()
        selected = snapshot
        if table_name:
            tables = [table for table in snapshot["tables"] if table["name"] == table_name]
            if not tables:
                abort(404)
            selected = {**snapshot, "tables": tables}
        elif query:
            selected = search_catalog(snapshot, query)
        return render_template(
            "schema_compare_catalog.html",
            catalog=selected,
            side_label="对比前" if side == "before" else "对比后",
            query=query,
            focus_kind=request.args.get("kind", ""),
            focus_item=request.args.get("item", ""),
        )

    @blueprint.post("/api/report")
    def report() -> Any:
        try:
            with _uploaded_pair() as (before, after, before_name, after_name):
                result = compare_databases(before, after)
                result["before"] = before_name
                result["after"] = after_name
                content = write_html_to_bytes(result)
            return Response(
                content,
                mimetype="text/html; charset=utf-8",
                headers={"Content-Disposition": _attachment_header("sqlite-scout-结构比较报告.html")},
            )
        except (SchemaCompareError, ValueError, sqlite3.Error, OSError) as exc:
            return _error(exc)

    @blueprint.post("/api/csv")
    def csv_export() -> Any:
        try:
            with _uploaded_pair() as (before, after, before_name, after_name):
                result = compare_databases(before, after)
                result["before"] = before_name
                result["after"] = after_name
                content = write_csv_to_bytes(result)
            return Response(
                content,
                mimetype="text/csv; charset=utf-8",
                headers={"Content-Disposition": _attachment_header("sqlite-scout-结构差异.csv")},
            )
        except (SchemaCompareError, ValueError, sqlite3.Error, OSError) as exc:
            return _error(exc)

    return blueprint


class _CatalogSnapshots:
    """每次比较只保留结构元数据，最多 16 组、30 分钟；不保留上传文件。"""

    def __init__(self) -> None:
        self._entries: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self._lock = Lock()

    def _prune(self, now: float) -> None:
        for key in list(self._entries):
            if self._entries[key][0] <= now:
                del self._entries[key]

    def remember(self, catalogs: dict[str, Any]) -> str:
        identifier = uuid4().hex
        now = monotonic()
        with self._lock:
            self._prune(now)
            self._entries[identifier] = (now + 30 * 60, catalogs)
            while len(self._entries) > 16:
                self._entries.popitem(last=False)
        return identifier

    def get(self, identifier: str, side: str) -> dict[str, Any] | None:
        with self._lock:
            self._prune(monotonic())
            entry = self._entries.get(identifier)
            return entry[1].get(side) if entry else None


class _uploaded_pair:
    """将用户选择的文件临时写在工作区，使用后清理。"""

    def __enter__(self) -> tuple[Path, Path, str, str]:
        before_upload = request.files.get("before")
        after_upload = request.files.get("after")
        if (
            before_upload is None
            or after_upload is None
            or not before_upload.filename
            or not after_upload.filename
        ):
            raise ValueError("请选择用于对比的两份 SQLite 数据库文件。")

        self.before_name = _safe_filename(before_upload.filename)
        self.after_name = _safe_filename(after_upload.filename)
        self._directory = tempfile.TemporaryDirectory(
            prefix=".sqlite-scout-schema-compare-", dir=Path.cwd()
        )
        try:
            root = Path(self._directory.name)
            before_path = root / "before.sqlite"
            after_path = root / "after.sqlite"
            before_upload.save(before_path)
            after_upload.save(after_path)
            return before_path, after_path, self.before_name, self.after_name
        except Exception:
            self._directory.cleanup()
            raise

    def __exit__(self, *_: object) -> None:
        self._directory.cleanup()


def _safe_filename(value: str) -> str:
    # 上传文件名只用于显示报告，不参与服务器端文件路径拼接。
    return value.replace("\\", "/").rsplit("/", 1)[-1] or "SQLite 数据库"


def _attachment_header(filename: str) -> str:
    """提供兼容旧客户端的英文名，并通过 RFC 5987 保留中文文件名。"""
    fallback = "sqlite-scout-schema-report.html" if filename.endswith(".html") else "sqlite-scout-schema-diff.csv"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


def write_html_to_bytes(result: dict[str, Any]) -> bytes:
    with tempfile.TemporaryDirectory(prefix=".sqlite-scout-schema-report-", dir=Path.cwd()) as directory:
        path = write_html(result, Path(directory) / "report.html")
        return path.read_bytes()


def write_csv_to_bytes(result: dict[str, Any]) -> bytes:
    with tempfile.TemporaryDirectory(prefix=".sqlite-scout-schema-report-", dir=Path.cwd()) as directory:
        path = write_csv(result, Path(directory) / "report.csv")
        return path.read_bytes()


def _error(exc: Exception) -> Any:
    return jsonify({"error": str(exc)}), 400
