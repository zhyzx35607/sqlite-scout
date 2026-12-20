"""本地只读 SQLite 浏览器。

这个模块只依赖 Flask 和 Python 标准库。:func:`create_app` 返回一个可测试的
Flask 应用，命令行入口可以直接调用 ``app.run`` 在本机启动网页。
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
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from flask import Flask, Response, jsonify, redirect, render_template, request

from .db import DatabaseError, SQLiteReader, execute_read_only_query
from .change_sql_builder import build_delete_sql, build_insert_sql, build_update_sql, value_differences
from .group_summary import run_group_summary
from .related_records import record_payload as _record_payload
from .related_records import record_key_fields as _record_key_fields
from .related_records import related_payload as _related_payload
from .related_records import _foreign_keys as _foreign_keys
from .row_filter_ui import stream_csv as _stream_filter_csv
from .row_filter import build_select_query as _build_table_query
from .row_filter import query_rows as _query_table_rows
from .related_records import save_manual_relation as _save_manual_relation
from .query_notebook import QueryNotebookStore
from .query_bookmarks import QueryBookmarkStore
from .relationship_diagram import _name_key
from .saved_table_views import SavedTableViewsStore
from .data_profile import profile_columns, profile_table
from .duplicate_values import find_duplicate_values
from .schema_diagram import build_diagram
from .schema_diagram.render import render_html as render_schema_diagram_html
from .schema_diagram.render import render_svg as render_schema_diagram_svg
from .query_plan_viewer import explain_query_plan, normalize_query_plan_sql, summarize_query_plan
from .query_runner import QueryError, QueryHistoryStore, QueryRunner, build_select
from .table_browser import browse_table as _browse_table
from .table_browser import build_browse_query as _build_browse_query
from .table_browser import csv_value as _csv_browser_value
from .table_browser import list_tables as _list_browser_tables
from .row_editor import parse_field_value as _parse_field_value
from .row_editor import update_record as _update_record

_QUERY_PREVIEW_LIMIT = 2000
_CSV_CHUNK_SIZE = 500

_READ_ONLY_START = re.compile(r"^(select|with|explain|values)\b", re.IGNORECASE)


def _sqlite_uri(path: str | Path) -> str:
    """生成 SQLite URI，确保连接以 ``mode=ro`` 打开。"""

    absolute = Path(path).expanduser().resolve()
    return f"file:{quote(str(absolute), safe='/')}?mode=ro"


def _connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(_sqlite_uri(path), uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def _connect_writable(path: str | Path) -> sqlite3.Connection:
    """为确认后的单条记录更新打开可写连接。"""

    connection = sqlite3.connect(Path(path).expanduser().resolve(), timeout=5)
    connection.row_factory = sqlite3.Row
    return connection


def _identifier(value: str) -> str:
    """安全引用 SQLite 标识符（表名可能包含空格或引号）。"""

    return '"' + value.replace('"', '""') + '"'


def _attachment_header(filename: str) -> str:
    """生成兼容 WSGI 的下载名，同时保留浏览器可读的 UTF-8 文件名。"""

    filename = re.sub(r"[\x00-\x1f\x7f/\\]", "_", filename)
    extension = Path(filename).suffix or ".bin"
    encoded_name = quote(filename.encode("utf-8"), safe="")
    return (
        f'attachment; filename="sqlite-scout{extension}"; '
        f"filename*=UTF-8''{encoded_name}"
    )


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return {"base64": base64.b64encode(value).decode("ascii")}
    return str(value)


def _decode_record_key(key: dict[str, Any]) -> dict[str, Any]:
    """将浏览接口使用的 JSON BLOB 编码还原为 SQLite 可绑定值。"""

    decoded = {}
    for column, value in key.items():
        if isinstance(value, dict):
            if set(value) != {"base64"} or not isinstance(value["base64"], str):
                raise ValueError("BLOB 主键必须使用 base64 编码")
            try:
                value = base64.b64decode(value["base64"], validate=True)
            except (ValueError, TypeError) as exc:
                raise ValueError("BLOB 主键的 base64 编码无效") from exc
        elif isinstance(value, (list, tuple)):
            raise ValueError("记录主键值格式无效")
        decoded[column] = value
    return decoded


def _read_only_authorizer(action: int, arg1: str | None, arg2: str | None, _db: str | None, _source: str | None) -> int:
    """SQLite 层面的只读白名单，挡住查询语句中隐藏的写操作。"""

    allowed = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        getattr(sqlite3, "SQLITE_RECURSIVE", -1),
    }
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or arg1 or "").lower() in {"load_extension", "writefile"}:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY


def _validate_read_only(sql: str) -> str:
    """只允许单条查询语句，并挡住可改变状态的 SQL。"""

    cleaned, had_explain = normalize_query_plan_sql(sql or "")
    if not cleaned:
        raise ValueError("请输入 SQL 查询。")

    if not had_explain and not _READ_ONLY_START.match(cleaned):
        raise ValueError("为保护源数据库，只允许 SELECT、WITH、EXPLAIN 或 VALUES 查询。")
    # Keep comments and whitespace intact so SQLite's error offsets still point
    # into the SQL shown in the editor.
    return sql


def _table_names(connection: sqlite3.Connection) -> list[dict[str, str]]:
    return _list_browser_tables(connection)


def _ensure_table(connection: sqlite3.Connection, table: str) -> None:
    exists = connection.execute(
        """
        SELECT 1 FROM sqlite_master
        WHERE type IN ('table', 'view') AND name = ? AND name NOT GLOB 'sqlite_*'
        """,
        (table,),
    ).fetchone()
    if exists is None:
        raise KeyError(f"找不到表：{table}")


def _table_payload(
    path: str | Path,
    table: str,
    page: int,
    page_size: int,
    *,
    sort_by: str | None = None,
    descending: bool = False,
    search: str = "",
    filters: list[dict[str, Any]] | None = None,
    columns: list[str] | None = None,
) -> dict[str, Any]:
    with _connect(path) as connection:
        return _browse_table(
            connection,
            table,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            descending=descending,
            search=search,
            filters=filters,
            columns=columns,
        )


def _profile_csv_response(payload: dict[str, Any]) -> Response:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "字段名", "声明类型", "实际存储类型", "行数", "空值数", "空值比例",
        "唯一值数量", "最小值", "最大值", "常见值", "出现次数",
    ])
    for column in payload["columns"]:
        common_values = column.get("common_values") or [{}]
        for common_value in common_values:
            writer.writerow([
                column.get("name", ""),
                column.get("type", ""),
                ", ".join(column.get("observed_types", [])),
                payload.get("row_count", 0),
                column.get("null_count", 0),
                column.get("null_ratio", 0),
                column.get("unique_count", 0),
                column.get("min_value"),
                column.get("max_value"),
                common_value.get("value"),
                common_value.get("count"),
            ])
    return Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=sqlite-scout-profile.csv"},
    )


def _filter_options(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ValueError("筛选请求格式错误")
    table = body.get("table")
    filters = body.get("filters", [])
    columns = body.get("columns")
    sort_by = body.get("sort_by")
    descending = body.get("descending", False)
    search = body.get("search", "")
    page = body.get("page", 1)
    page_size = body.get("page_size", 25)
    if not isinstance(table, str) or not table:
        raise ValueError("请选择要筛选的数据表")
    if not isinstance(filters, list):
        raise ValueError("筛选条件格式错误")
    if columns is not None and (
        not isinstance(columns, list) or any(not isinstance(column, str) for column in columns)
    ):
        raise ValueError("展示字段格式错误")
    if sort_by is not None and not isinstance(sort_by, str):
        raise ValueError("排序字段格式错误")
    if not isinstance(descending, bool):
        raise ValueError("排序方向格式错误")
    if not isinstance(search, str):
        raise ValueError("关键词搜索内容必须是文本")
    if not isinstance(page, int) or isinstance(page, bool):
        raise ValueError("页码格式错误")
    if not isinstance(page_size, int) or isinstance(page_size, bool):
        raise ValueError("每页数量格式错误")
    return {
        "table": table,
        "filters": filters,
        "columns": columns,
        "sort_by": sort_by,
        "descending": descending,
        "search": search,
        "page": page,
        "page_size": page_size,
    }


def _browser_options(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ValueError("浏览请求格式错误")
    table = body.get("table")
    page = body.get("page", 1)
    page_size = body.get("page_size", 25)
    search = body.get("search", "")
    filters = body.get("filters", [])
    columns = body.get("columns")
    sort_by = body.get("sort_by")
    descending = body.get("descending", False)
    if not isinstance(table, str) or not table:
        raise ValueError("请选择要浏览的数据表")
    if not isinstance(page, int) or isinstance(page, bool):
        raise ValueError("页码格式错误")
    if not isinstance(page_size, int) or isinstance(page_size, bool):
        raise ValueError("每页数量格式错误")
    if not isinstance(search, str):
        raise ValueError("关键词格式错误")
    if not isinstance(filters, list):
        raise ValueError("筛选条件格式错误")
    if columns is not None and (
        not isinstance(columns, list) or any(not isinstance(column, str) for column in columns)
    ):
        raise ValueError("展示字段格式错误")
    if sort_by is not None and not isinstance(sort_by, str):
        raise ValueError("排序字段格式错误")
    if not isinstance(descending, bool):
        raise ValueError("排序方向格式错误")
    return {
        "table": table,
        "page": page,
        "page_size": page_size,
        "search": search,
        "filters": filters,
        "columns": columns,
        "sort_by": sort_by,
        "descending": descending,
    }


def _browse_csv_response(path: str | Path, options: dict[str, Any]) -> Response:
    connection = _connect(path)
    try:
        sql, parameters, columns = _build_browse_query(
            connection,
            options["table"],
            sort_by=options["sort_by"],
            descending=options["descending"],
            search=options["search"],
            filters=options["filters"],
            columns=options["columns"],
        )
        cursor = connection.execute(sql, parameters)
    except Exception:
        connection.close()
        raise

    def chunks():
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        try:
            writer.writerow(columns)
            yield "\ufeff" + output.getvalue()
            while rows := cursor.fetchmany(_CSV_CHUNK_SIZE):
                output.seek(0)
                output.truncate(0)
                writer.writerows(
                    [
                        [value.hex() if isinstance(value, bytes) else _csv_browser_value(value) for value in row]
                        for row in rows
                    ]
                )
                yield output.getvalue()
        finally:
            cursor.close()
            connection.close()

    response = Response(chunks(), mimetype="text/csv; charset=utf-8")
    response.headers["Content-Disposition"] = "attachment; filename=sqlite-scout-table.csv"
    return response


def _query_payload(
    path: str | Path,
    sql: str,
    page: int = 1,
    page_size: int = 50,
    parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    statement = _validate_read_only(sql)
    with SQLiteReader(path) as reader:
        reader.connection.set_authorizer(_read_only_authorizer)
        result = QueryRunner(reader).run(
            statement, page=page, page_size=page_size, parameters=parameters
        )
        query_plan = None
        if page == 1:
            plan_sql, had_explain = normalize_query_plan_sql(statement)
            if plan_sql and not had_explain:
                steps = explain_query_plan(reader.connection, plan_sql, parameters)
                query_plan = {
                    "steps": steps,
                    "summary": summarize_query_plan(steps),
                }
        if not result.columns:
            raise ValueError("该语句没有可显示的查询结果。")
        return {
            "sql": statement,
            "columns": result.columns,
            "rows": [[_json_value(value) for value in row] for row in result.rows],
            "integer_cells": [
                [row_index, column_index, str(value)]
                for row_index, row in enumerate(result.rows)
                for column_index, value in enumerate(row)
                if isinstance(value, int) and abs(value) > 2**53 - 1
            ],
            "count": len(result.rows),
            "page": result.page,
            "page_size": result.page_size,
            "has_more": result.has_more,
            "elapsed_ms": result.elapsed_ms,
            "query_plan": query_plan,
        }


def _query_export_request(body: Any) -> tuple[str, dict[str, Any]]:
    """解析 JSON 或原生表单下载请求。"""
    if not isinstance(body, Mapping):
        raise ValueError("查询请求格式无效。")

    sql = body.get("sql", "")
    if not isinstance(sql, str):
        raise ValueError("查询请求格式无效。")
    parameters = body.get("parameters", {})
    if isinstance(parameters, str):
        try:
            parameters = json.loads(parameters or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError("查询参数格式无效。") from exc
    if not isinstance(parameters, dict) or any(
        isinstance(value, (dict, list)) for value in parameters.values()
    ):
        raise ValueError("查询参数格式无效。")
    return sql, parameters


def _export_filename(value: Any, output_format: str) -> str:
    """保留用户指定的文件名，同时剥离路径与不匹配的扩展名。"""
    extension = {"csv": ".csv", "json": ".json", "markdown": ".md", "html": ".html"}.get(output_format)
    if extension is None:
        raise ValueError("导出格式必须是 CSV、JSON、Markdown 或 HTML。")
    candidate = value if isinstance(value, str) else ""
    candidate = re.sub(r"[\x00-\x1f\x7f]", "_", candidate).replace("\\", "/").split("/")[-1]
    if not candidate:
        return f"query{extension}"
    stem = Path(candidate).stem.strip(" .") or "query"
    return f"{stem}{extension}"


def _query_export_response(
    database: str | Path,
    sql: str,
    parameters: dict[str, Any],
    output_format: str,
    filename: str,
    *,
    title: str = "查询结果",
    selected_columns: list[int] | None = None,
) -> Response:
    """先分块写入临时文件，再由 WSGI 文件响应交给浏览器保存。"""
    statement = _validate_read_only(sql)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix="sqlite-scout-query-", suffix=Path(filename).suffix
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        with SQLiteReader(database) as reader:
            reader.connection.set_authorizer(_read_only_authorizer)
            row_count = QueryRunner(reader).export(
                statement,
                temporary_path,
                format=output_format,
                parameters=parameters,
                title=title,
                selected_columns=selected_columns,
            )
        mimetype = {
            "csv": "text/csv; charset=utf-8",
            "json": "application/json; charset=utf-8",
            "markdown": "text/markdown; charset=utf-8",
            "html": "text/html; charset=utf-8",
        }[output_format]
        def chunks():
            try:
                with temporary_path.open("rb") as handle:
                    while chunk := handle.read(64 * 1024):
                        yield chunk
            finally:
                temporary_path.unlink(missing_ok=True)

        response = Response(chunks(), mimetype=mimetype)
        response.content_length = temporary_path.stat().st_size
        response.headers["Content-Disposition"] = _attachment_header(filename)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-SQLite-Scout-Row-Count"] = str(row_count)
        response.call_on_close(lambda: temporary_path.unlink(missing_ok=True))
        return response
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def _group_summary_csv_response(result: Any) -> Response:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(result.columns)
    writer.writerows(
        [value.hex() if isinstance(value, bytes) else value for value in row]
        for row in result.rows
    )
    response = Response("\ufeff" + output.getvalue(), mimetype="text/csv; charset=utf-8")
    response.headers["Content-Disposition"] = "attachment; filename=sqlite-scout-group-summary.csv"
    return response


def _group_summary_request(body: Any) -> tuple[str, list[str], list[dict[str, str]]]:
    if not isinstance(body, dict):
        raise ValueError("汇总请求格式无效。")
    table = body.get("table", "")
    group_by = body.get("group_by", [])
    metrics = body.get("metrics", [])
    if not isinstance(table, str) or not isinstance(group_by, list) or not isinstance(metrics, list):
        raise ValueError("汇总请求中的表名、分组字段或统计项格式无效。")
    return table, group_by, metrics


def _group_summary_sql(database: Path, body: Any) -> tuple[str, Any]:
    table, group_by, metrics = _group_summary_request(body)
    with _connect(database) as connection:
        return run_group_summary(connection, table, group_by, metrics)


def _duplicate_values_request(table: str, arguments: Mapping[str, str]) -> tuple[str, str, int]:
    table = table or arguments.get("table", "")
    column = arguments.get("column") or arguments.get("field", "")
    sample_limit_text = (
        arguments.get("sample_limit")
        or arguments.get("max_samples")
        or arguments.get("samples")
        or arguments.get("limit")
    )
    if sample_limit_text is None:
        sample_limit = 5
    else:
        try:
            sample_limit = int(sample_limit_text)
        except (TypeError, ValueError) as exc:
            raise ValueError("样例数量必须是大于等于 1 的整数") from exc
    return table, column, sample_limit


def _duplicate_values_payload(result: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **result,
        "duplicates": [
            {
                **duplicate,
                "value": _json_value(duplicate.get("value")),
                "sample_rows": [
                    [_json_value(value) for value in row]
                    for row in duplicate.get("sample_rows", [])
                ],
            }
            for duplicate in result.get("duplicates", [])
        ],
    }


def create_app(db_path: str | Path) -> Flask:
    """创建绑定到 ``db_path`` 的只读网页应用。"""

    database = Path(db_path).expanduser().resolve()
    if not database.is_file():
        raise FileNotFoundError(f"数据库文件不存在或路径不是文件：{database}")
    # 提前验证可读性和 SQLite 格式，让 CLI 启动时就显示清晰错误。
    try:
        with _connect(database) as connection:
            connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.Error as exc:
        raise RuntimeError(f"无法读取 SQLite 数据库：{exc}") from exc

    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["SQLITE_SCOUT_DB"] = str(database)
    query_history = QueryHistoryStore()
    query_bookmarks = QueryBookmarkStore()
    saved_table_views = SavedTableViewsStore()
    from .snapshot_diff_ui import create_blueprint
    from .query_notebook_ui import create_blueprint as create_query_notebook_blueprint
    from .schema_compare_ui import create_blueprint as create_schema_compare_blueprint
    from .schema_catalog_ui import create_blueprint as create_schema_catalog_blueprint
    from .table_compare_ui import create_blueprint as create_table_compare_blueprint
    from .table_data_diff_ui import create_blueprint as create_table_data_diff_blueprint

    app.register_blueprint(create_blueprint(), url_prefix="/snapshot-diff")
    app.register_blueprint(create_schema_compare_blueprint(), url_prefix="/schema-compare")
    app.register_blueprint(create_schema_catalog_blueprint(database), url_prefix="/schema-catalog")
    app.register_blueprint(create_table_compare_blueprint(), url_prefix="/table-compare")
    app.register_blueprint(create_table_data_diff_blueprint(), url_prefix="/table-data-diff")

    @app.get("/database-compare/")
    @app.get("/database-compare")
    def database_compare_alias() -> Response:
        return redirect("/snapshot-diff/", code=302)

    def run_notebook_query(
        query: dict[str, Any], parameters: dict[str, Any], page: int, page_size: int
    ) -> dict[str, Any]:
        statement = _validate_read_only(query["sql"])
        with _connect(database) as connection:
            connection.set_authorizer(_read_only_authorizer)
            cursor = execute_read_only_query(connection, statement, parameters)
            columns = [description[0] for description in (cursor.description or [])]
            if not columns:
                raise ValueError("该语句没有可显示的查询结果。")
            rows = cursor.fetchmany(_QUERY_PREVIEW_LIMIT + 1)
        truncated = len(rows) > _QUERY_PREVIEW_LIMIT
        rows = rows[:_QUERY_PREVIEW_LIMIT]
        pages = max(1, (len(rows) + page_size - 1) // page_size)
        page = min(page, pages)
        start = (page - 1) * page_size
        page_rows = rows[start : start + page_size]
        return {
            "columns": columns,
            "rows": [[_json_value(value) for value in row] for row in page_rows],
            "count": len(page_rows),
            "page": page,
            "pages": pages,
            "truncated": truncated,
        }

    def export_notebook_query(query: dict[str, Any], parameters: dict[str, Any]) -> Response:
        return _query_export_response(
            database, query["sql"], parameters, "csv", "sqlite-scout-query.csv"
        )

    app.register_blueprint(
        create_query_notebook_blueprint(QueryNotebookStore(), run_notebook_query, export_notebook_query),
        url_prefix="/query-notebook",
    )

    @app.get("/")
    def index() -> str:
        with _connect(database) as connection:
            tables = _table_names(connection)
        requested_table = request.args.get("table")
        return render_template(
            "index.html",
            db_path=str(database),
            tables=tables,
            selected_table=next((table["name"] for table in tables if table["name"] == requested_table), None),
            initial_sql=request.args.get("sql", ""),
        )

    def schema_diagram_for_web() -> dict[str, Any]:
        with _connect(database) as connection:
            return build_diagram(connection)

    def schema_diagram_urls(
        *, absolute: bool = False
    ) -> tuple[Callable[[str], str], Callable[[str], str]]:
        base_url = request.url_root.rstrip("/") if absolute else ""

        def table_url(table: str) -> str:
            return f"{base_url}/?table={quote(table, safe='')}"

        def sql_url(table: str) -> str:
            identifier = table.replace('"', '""')
            sql = f'SELECT * FROM "{identifier}" LIMIT 100;'
            return f"{base_url}/?table={quote(table, safe='')}&sql={quote(sql, safe='')}#query-panel"

        return table_url, sql_url

    @app.get("/schema-diagram/")
    @app.get("/relationship-diagram/")
    def relationship_diagram_page() -> str | tuple[Response, int]:
        diagram = schema_diagram_for_web()
        focus_table = request.args.get("table") or None
        if focus_table and not any(
            _name_key(str(table.get("name", ""))) == _name_key(focus_table)
            for table in diagram.get("tables", [])
        ):
            return jsonify({"error": f"数据库中不存在数据表：{focus_table}"}), 404
        table_url, sql_url = schema_diagram_urls()
        return render_schema_diagram_html(
            diagram,
            title=f"{database.name} · SQLite 数据库结构图",
            focus_table=focus_table,
            table_url=table_url,
            sql_url=sql_url,
            # The page is served with a trailing slash.  A parent-relative
            # link reaches the export endpoints and also works for the
            # relationship-diagram alias.
            export_base="../schema-diagram",
        )

    @app.get("/schema-diagram.svg")
    def schema_diagram_svg() -> Response:
        diagram = schema_diagram_for_web()
        table_url, sql_url = schema_diagram_urls(absolute=True)
        filename = f"{database.stem}-结构图.svg"
        return Response(
            render_schema_diagram_svg(
                diagram, table_url=table_url, sql_url=sql_url
            ),
            mimetype="image/svg+xml",
            headers={"Content-Disposition": _attachment_header(filename)},
        )

    @app.get("/schema-diagram.html")
    def schema_diagram_html_export() -> Response:
        diagram = schema_diagram_for_web()
        table_url, sql_url = schema_diagram_urls(absolute=True)
        filename = f"{database.stem}-结构图.html"
        document = render_schema_diagram_html(
            diagram,
            title=f"{database.name} · SQLite 数据库结构图",
            table_url=table_url,
            sql_url=sql_url,
            # Preserve the database-specific filename for offline downloads.
            export_base=quote(Path(filename).stem, safe=""),
        )
        return Response(
            document,
            mimetype="text/html; charset=utf-8",
            headers={"Content-Disposition": _attachment_header(filename)},
        )

    @app.get("/api/tables")
    def tables_api() -> Response:
        with _connect(database) as connection:
            return jsonify({"tables": _table_names(connection)})

    def saved_view_payload(view: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": view["id"],
            "name": view["name"],
            **view["state"],
            "created_at": view["created_at"],
            "updated_at": view["updated_at"],
        }

    @app.get("/api/saved-views")
    def list_saved_views_api() -> Response:
        return jsonify({"views": [saved_view_payload(view) for view in saved_table_views.list(database)]})

    @app.post("/api/saved-views")
    def create_saved_view_api() -> Response:
        body = request.get_json(silent=True)
        try:
            if not isinstance(body, dict):
                raise ValueError("保存视图请求格式错误")
            options = _browser_options(body)
            column_order = body.get("column_order", options["columns"])
            if column_order is not None and (
                not isinstance(column_order, list)
                or any(not isinstance(column, str) for column in column_order)
                or len(column_order) != len(set(column_order))
                or options["columns"] is not None
                and not set(options["columns"]).issubset(column_order)
            ):
                raise ValueError("视图字段顺序格式错误")
            _table_payload(
                database,
                options["table"],
                1,
                25,
                sort_by=options["sort_by"],
                descending=options["descending"],
                search=options["search"],
                filters=options["filters"],
                columns=options["columns"],
            )
            view = saved_table_views.create(
                database,
                body.get("name"),
                {**options, "column_order": column_order},
            )
        except (KeyError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"view": saved_view_payload(view)}), 201

    @app.patch("/api/saved-views/<view_id>")
    def rename_saved_view_api(view_id: str) -> Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "重命名请求格式错误"}), 400
        try:
            view = saved_table_views.rename(database, view_id, body.get("name"))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        if view is None:
            return jsonify({"error": "找不到已保存的视图"}), 404
        return jsonify({"view": saved_view_payload(view)})

    @app.delete("/api/saved-views/<view_id>")
    def delete_saved_view_api(view_id: str) -> Response:
        if not saved_table_views.delete(database, view_id):
            return jsonify({"error": "找不到已保存的视图"}), 404
        return jsonify({"deleted": True})

    @app.get("/api/table/<path:table>")
    def table_api(table: str) -> Response:
        try:
            payload = _table_payload(
                database,
                table,
                request.args.get("page", 1, type=int),
                request.args.get("page_size", 25, type=int),
                sort_by=request.args.get("sort_by") or None,
                descending=request.args.get("descending", "false").lower() in {"1", "true", "yes"},
                search=request.args.get("search", ""),
            )
        except (KeyError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(payload)

    @app.get("/api/foreign-keys/<path:table>")
    def foreign_keys_api(table: str) -> Response:
        try:
            with _connect(database) as connection:
                _ensure_table(connection, table)
                foreign_keys = _foreign_keys(connection, table)
            return jsonify({
                "table": table,
                "foreign_keys": [
                    {
                        "id": f"out:{foreign_key.identifier}",
                        "table": foreign_key.table,
                        "columns": [
                            {"source_column": source, "target_column": target}
                            for source, target in foreign_key.columns
                        ],
                    }
                    for foreign_key in foreign_keys
                ],
            })
        except (KeyError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/table-browser")
    def browse_table_api() -> Response:
        try:
            options = _browser_options(request.get_json(silent=True))
            payload = _table_payload(database, **options)
        except (KeyError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(payload)

    @app.post("/api/table-browser.csv")
    def browse_table_csv_api() -> Response:
        try:
            options = _browser_options(request.get_json(silent=True))
            return _browse_csv_response(database, options)
        except (KeyError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/profile")
    @app.get("/api/profile/<path:table>")
    def profile_api(table: str = "") -> Response:
        table = table or request.args.get("table", "")
        try:
            with _connect(database) as connection:
                if "column" in request.args:
                    try:
                        top = int(request.args.get("top", "10"))
                    except ValueError as exc:
                        raise ValueError("top 必须是正整数") from exc
                    connection.execute("BEGIN")
                    payload = profile_columns(connection, table, columns=[request.args.get("column", "")], top=top)
                    declared_types = {
                        str(field[1]): str(field[2] or "")
                        for field in connection.execute(f"PRAGMA main.table_xinfo({_identifier(table)})")
                    }
                    for column in payload["columns"]:
                        quoted_column = _identifier(column["name"])
                        details = connection.execute(
                            f"""SELECT
                                    MIN(CASE WHEN typeof({quoted_column}) IN ('integer', 'real') THEN {quoted_column} END),
                                    MAX(CASE WHEN typeof({quoted_column}) IN ('integer', 'real') THEN {quoted_column} END),
                                    MAX(typeof({quoted_column}) = 'integer'),
                                    MAX(typeof({quoted_column}) = 'real'),
                                    MAX(typeof({quoted_column}) = 'text'),
                                    MAX(typeof({quoted_column}) = 'blob')
                                FROM main.{_identifier(table)}"""
                        ).fetchone()
                        column.update({
                            "type": declared_types[column["name"]] or "未声明",
                            "declared_type": declared_types[column["name"]] or None,
                            "observed_types": [
                                storage_type
                                for index, storage_type in enumerate(("integer", "real", "text", "blob"), start=2)
                                if details[index]
                            ],
                            "min_value": _json_value(details[0]),
                            "max_value": _json_value(details[1]),
                        })
                    payload["columns"] = [
                        {
                            **column,
                            "common_values": [
                                {**item, "value": _json_value(item.get("value"))}
                                for item in column.get("common_values", [])
                            ],
                        }
                        for column in payload["columns"]
                    ]
                else:
                    payload = profile_table(connection, table)
                    payload["columns"] = [
                        {
                            **column,
                            "min_value": _json_value(column.get("min_value")),
                            "max_value": _json_value(column.get("max_value")),
                            "common_values": [
                                {**item, "value": _json_value(item.get("value"))}
                                for item in column.get("common_values", [])
                            ],
                        }
                        for column in payload["columns"]
                    ]
        except (KeyError, ValueError, OverflowError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(payload)

    @app.get("/api/duplicate-values")
    @app.get("/api/duplicate-values/<path:table>")
    @app.get("/api/duplicates")
    @app.get("/api/duplicates/<path:table>")
    def duplicate_values_api(table: str = "") -> Response:
        try:
            table, column, sample_limit = _duplicate_values_request(table, request.args)
            with _connect(database) as connection:
                payload = find_duplicate_values(connection, table, column, sample_limit)
            return jsonify(_duplicate_values_payload(payload))
        except (KeyError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/profile.csv")
    def profile_csv() -> Response:
        table = request.args.get("table", "")
        try:
            with _connect(database) as connection:
                payload = profile_table(connection, table)
            return _profile_csv_response(payload)
        except (KeyError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/group-summary")
    def group_summary_api() -> Response:
        try:
            sql, result = _group_summary_sql(database, request.get_json(silent=True))
        except (DatabaseError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({
            "sql": sql,
            "columns": result.columns,
            "rows": [[_json_value(value) for value in row] for row in result.rows],
            "count": len(result.rows),
        })

    @app.post("/api/group-summary/csv")
    def group_summary_csv() -> Response:
        try:
            _sql, result = _group_summary_sql(database, request.get_json(silent=True))
            return _group_summary_csv_response(result)
        except (DatabaseError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/record/<path:table>")
    def record_api(table: str) -> Response:
        try:
            encoded_key = json.loads(request.args.get("key", ""))
            if not isinstance(encoded_key, dict):
                raise ValueError("记录主键必须是 JSON 对象")
            key = _decode_record_key(encoded_key)
            with _connect(database) as connection:
                payload = _record_payload(connection, table, key, db_path=database)
                payload["writable_columns"] = [
                    str(column[1])
                    for column in connection.execute(f"PRAGMA table_xinfo({_identifier(table)})")
                    if int(column[6]) == 0
                ]
                primary_key, rowid_column = _record_key_fields(connection, table)
                if primary_key:
                    locator_columns = primary_key
                    locator_values = [key[column] for column in primary_key]
                    locator = " AND ".join(f"{_identifier(column)} IS ?" for column in locator_columns)
                elif rowid_column and set(key) == {"__rowid__"}:
                    locator = f"{_identifier(rowid_column)} IS ?"
                    locator_values = [key["__rowid__"]]
                else:
                    locator = ""
                    locator_values = []
                matches = (
                    connection.execute(
                        f"SELECT 1 FROM {_identifier(table)} WHERE {locator} LIMIT 2",
                        locator_values,
                    ).fetchall()
                    if locator
                    else []
                )
                object_type = connection.execute(
                    "SELECT type FROM sqlite_master WHERE name = ? AND name NOT GLOB 'sqlite_*'",
                    (table,),
                ).fetchone()
                payload["can_edit"] = bool(
                    object_type and object_type[0] == "table" and len(matches) == 1
                    and payload["writable_columns"]
                )
            payload["values"] = {
                column: _json_value(value) for column, value in payload["values"].items()
            }
            payload["record_key"] = {
                column: _json_value(value) for column, value in payload["record_key"].items()
            }
        except (KeyError, ValueError, json.JSONDecodeError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(payload)

    @app.post("/api/record/<path:table>/update")
    def record_update_api(table: str) -> Response:
        body = request.get_json(silent=True)
        try:
            if not isinstance(body, dict):
                raise ValueError("请求内容必须是 JSON 对象")
            encoded_key = body.get("key")
            changes = body.get("changes")
            if not isinstance(encoded_key, dict):
                raise ValueError("记录主键必须是 JSON 对象")
            if not isinstance(changes, dict):
                raise ValueError("修改值必须是 JSON 对象")
            key = _decode_record_key(encoded_key)

            with _connect_writable(database) as connection:
                original = _record_payload(connection, table, key, db_path=database)
                primary_key, rowid_column = _record_key_fields(connection, table)
                schema = connection.execute(
                    f"PRAGMA table_xinfo({_identifier(table)})"
                ).fetchall()
                writable_columns = {
                    str(column[1]) for column in schema if int(column[6]) == 0
                }
                declared_types = {
                    str(column[1]): str(column[2] or "") for column in schema
                }
                normalized = {}
                for column, value in changes.items():
                    if column not in writable_columns:
                        raise ValueError(f"字段不可修改：{column}")
                    normalized[column] = _parse_field_value(
                        value,
                        original["values"].get(column),
                        declared_types.get(column, ""),
                    )

                differences = value_differences(original["values"], normalized)
                if not differences:
                    raise ValueError("字段值没有变化")
                updated = _update_record(
                    connection,
                    table,
                    key,
                    {item["column"]: item["after"] for item in differences},
                    rowid_column=rowid_column,
                    rowid=not primary_key,
                )
                record = _record_payload(
                    connection, table, updated.record_key, db_path=database
                )
                record["writable_columns"] = [
                    str(column[1]) for column in schema if int(column[6]) == 0
                ]
                record["can_edit"] = bool(record["writable_columns"])
                record["values"] = {
                    column: _json_value(value)
                    for column, value in record["values"].items()
                }
                record["record_key"] = {
                    column: _json_value(value)
                    for column, value in record["record_key"].items()
                }
                serialized_differences = [
                    {
                        "column": item["column"],
                        "before": _json_value(item["before"]),
                        "after": _json_value(item["after"]),
                    }
                    for item in differences
                ]
                result = {
                    "record": record,
                    "affected_rows": updated.affected_rows,
                    "differences": serialized_differences,
                }
        except (KeyError, ValueError, TypeError, json.JSONDecodeError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(result)

    @app.post("/api/change-sql/record/<path:table>")
    def record_change_sql_api(table: str) -> Response:
        body = request.get_json(silent=True)
        try:
            if not isinstance(body, dict):
                raise ValueError("请求内容必须是 JSON 对象")
            action = body.get("action")
            key = body.get("key")
            if not isinstance(key, dict):
                raise ValueError("记录主键必须是 JSON 对象")
            key = _decode_record_key(key)
            with _connect(database) as connection:
                # 复用详情查询校验完整主键/rowid，并确认目标记录仍存在。
                record = _record_payload(connection, table, key, db_path=database)
                primary_key, rowid_column = _record_key_fields(connection, table)
                if action == "delete":
                    sql = build_delete_sql(
                        table,
                        key,
                        rowid_column=rowid_column or "_rowid_",
                        rowid=not primary_key,
                    )
                    result = {"sql": sql, "differences": []}
                elif action == "update":
                    changes = body.get("changes")
                    if not isinstance(changes, dict):
                        raise ValueError("修改值必须是 JSON 对象")
                    writable_columns = {
                        str(column[1])
                        for column in connection.execute(
                            f"PRAGMA table_xinfo({_identifier(table)})"
                        )
                        if int(column[6]) == 0
                    }
                    readonly = [column for column in changes if column not in writable_columns]
                    if readonly:
                        raise ValueError(f"字段不可修改：{readonly[0]}")
                    original = record["values"]
                    declared_types = {
                        str(column[1]): str(column[2] or "")
                        for column in connection.execute(
                            f"PRAGMA table_xinfo({_identifier(table)})"
                        )
                    }
                    normalized = {}
                    for column, value in changes.items():
                        normalized[column] = _parse_field_value(
                            value, original.get(column), declared_types.get(column, "")
                        )
                    sql = build_update_sql(
                        table,
                        original,
                        normalized,
                        key,
                        rowid_column=rowid_column or "_rowid_",
                        rowid=not primary_key,
                    )
                    from .change_sql_builder import value_differences

                    result = {
                        "sql": sql,
                        "differences": [
                            {
                                **difference,
                                "before": _json_value(difference["before"]),
                                "after": _json_value(difference["after"]),
                            }
                            for difference in value_differences(original, normalized)
                        ],
                    }
                else:
                    raise ValueError("操作必须是 update 或 delete")
        except (KeyError, ValueError, TypeError, json.JSONDecodeError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(result)

    @app.get("/api/change-sql/insert/<path:table>")
    def insert_change_sql_api(table: str) -> Response:
        try:
            with _connect(database) as connection:
                object_type = connection.execute(
                    "SELECT type FROM sqlite_master WHERE name = ? AND name NOT GLOB 'sqlite_*'",
                    (table,),
                ).fetchone()
                if object_type is None or object_type[0] != "table":
                    raise KeyError(f"找不到数据表：{table}")
                schema = connection.execute(f"PRAGMA table_xinfo({_identifier(table)})").fetchall()
                columns = [str(column[1]) for column in schema if int(column[6]) == 0]
                sql = build_insert_sql(table, columns)
        except (KeyError, ValueError, TypeError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"sql": sql, "columns": columns})

    @app.get("/api/related/<path:table>")
    def related_api(table: str) -> Response:
        try:
            key = json.loads(request.args.get("key", ""))
            if not isinstance(key, dict):
                raise ValueError("记录主键必须是 JSON 对象")
            key = _decode_record_key(key)
            relation_id = request.args.get("relation", "")
            with _connect(database) as connection:
                payload = _related_payload(
                    connection,
                    table,
                    key,
                    relation_id,
                    request.args.get("page", 1, type=int),
                    request.args.get("page_size", 25, type=int),
                    db_path=database,
                )
            payload["rows"] = [
                {column: _json_value(value) for column, value in row.items()}
                for row in payload["rows"]
            ]
            payload["record_keys"] = [
                {
                    column: _json_value(value)
                    for column, value in record_key.items()
                }
                if record_key is not None
                else None
                for record_key in payload.get("record_keys", [])
            ]
            if payload.get("query"):
                payload["query"]["parameters"] = [
                    _json_value(value) for value in payload["query"].get("parameters", [])
                ]
        except (KeyError, ValueError, json.JSONDecodeError, sqlite3.Error, StopIteration) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(payload)

    @app.post("/api/filter")
    def row_filter_api() -> Response:
        try:
            options = _filter_options(request.get_json(silent=True))
            with _connect(database) as connection:
                payload = _query_table_rows(connection, **options)
            payload["rows"] = [
                [_json_value(value) for value in row] for row in payload["rows"]
            ]
            payload["params"] = [_json_value(value) for value in payload["params"]]
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(payload)

    @app.post("/filter.csv")
    def row_filter_csv() -> Response:
        connection: sqlite3.Connection | None = None
        try:
            options = _filter_options(request.get_json(silent=True))
            connection = _connect(database)
            sql, params = _build_table_query(
                connection,
                options["table"],
                options["filters"],
                options["columns"],
                options["sort_by"],
                options["descending"],
                search=options["search"],
            )
            return _stream_filter_csv(connection, sql, params)
        except (TypeError, ValueError, sqlite3.Error) as exc:
            if connection is not None:
                connection.close()
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/related/config")
    def save_related_config_api() -> Response:
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify({"error": "关联配置格式无效。"}), 400
        try:
            table = str(body.get("table", ""))
            related_table = str(body.get("related_table", ""))
            columns = body.get("columns", [])
            if not isinstance(columns, list):
                raise ValueError("请至少选择一组字段对应关系。")
            relation = _save_manual_relation(database, table, related_table, columns)
        except (KeyError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"relation": relation})

    @app.post("/api/query")
    def query_api() -> Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("sql", ""), str):
            return jsonify({"error": "查询请求格式无效。"}), 400
        sql = body.get("sql", "")
        page = body.get("page", 1)
        page_size = body.get("page_size", 50)
        parameters = body.get("parameters", {})
        if not isinstance(parameters, dict) or any(
            isinstance(value, (dict, list)) for value in parameters.values()
        ):
            return jsonify({"error": "查询参数格式无效。"}), 400
        if (
            not isinstance(page, int) or isinstance(page, bool)
            or not isinstance(page_size, int) or isinstance(page_size, bool)
        ):
            return jsonify({"error": "页码或每页数量格式无效。"}), 400
        try:
            payload = _query_payload(
                database, sql, page=page, page_size=page_size, parameters=parameters
            )
            query_history.record(payload["sql"], database, parameters)
            return jsonify(payload)
        except QueryError as exc:
            payload = {"error": str(exc)}
            if exc.location:
                payload["location"] = exc.location
                payload.update(exc.location)
            return jsonify(payload), 400
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/query/export-preview")
    def query_export_preview_api() -> Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("sql", ""), str):
            return jsonify({"error": "查询请求格式无效。"}), 400
        sql = body.get("sql", "")
        parameters = body.get("parameters", {})
        output_format = body.get("format", "csv")
        if not isinstance(parameters, dict) or any(
            isinstance(value, (dict, list)) for value in parameters.values()
        ):
            return jsonify({"error": "查询参数格式无效。"}), 400
        if not isinstance(output_format, str):
            return jsonify({"error": "导出格式无效。"}), 400
        output_format = output_format.casefold()
        try:
            filename = _export_filename(body.get("filename"), output_format)
            statement = _validate_read_only(sql)
            with SQLiteReader(database) as reader:
                reader.connection.set_authorizer(_read_only_authorizer)
                preview = QueryRunner(reader).export_preview(statement, parameters=parameters)
            download_url = {
                "csv": "/query.csv",
                "json": "/query.json",
                "markdown": "/query.md",
                "html": "/query.html",
            }[output_format]
            return jsonify({
                "sql": statement,
                "columns": preview["columns"],
                "row_count": preview["row_count"],
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "format": output_format,
                "filename": filename,
                "download_url": download_url,
                "location": f"浏览器下载目录/{filename}",
            })
        except QueryError as exc:
            payload = {"error": str(exc)}
            if exc.location:
                payload["location"] = exc.location
                payload.update(exc.location)
            return jsonify(payload), 400
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/query-plan")
    def query_plan_api() -> Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("sql", ""), str):
            return jsonify({"error": "查询计划请求格式无效。"}), 400
        sql = body.get("sql", "")
        parameters = body.get("parameters", {})
        if not isinstance(parameters, dict) or any(
            isinstance(value, (dict, list)) for value in parameters.values()
        ):
            return jsonify({"error": "查询参数格式无效。"}), 400
        try:
            statement = _validate_read_only(sql)
            plan_statement, had_explain = normalize_query_plan_sql(statement)
            if had_explain:
                raise ValueError("请输入待分析的 SELECT、WITH 或 VALUES 查询。")
            with _connect(database) as connection:
                connection.set_authorizer(_read_only_authorizer)
                steps = explain_query_plan(connection, plan_statement, parameters)
            return jsonify({
                "sql": statement,
                "steps": steps,
                "summary": summarize_query_plan(steps),
            })
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/query/history")
    def query_history_api() -> Response:
        queries = query_history.list(database)
        return jsonify({"queries": queries})

    @app.get("/api/query-bookmarks")
    def query_bookmarks_api() -> Response:
        return jsonify({"queries": query_bookmarks.list()})

    @app.post("/api/query-bookmarks")
    def create_query_bookmark_api() -> tuple[Response, int] | Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "收藏查询格式无效。"}), 400
        try:
            query = query_bookmarks.create(body.get("name"), body.get("sql"), body.get("note", ""))
            return jsonify({"query": query}), 201
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/query-bookmarks/<query_id>")
    def get_query_bookmark_api(query_id: str) -> tuple[Response, int] | Response:
        query = query_bookmarks.get(query_id)
        if query is None:
            return jsonify({"error": "找不到这条收藏查询。"}), 404
        return jsonify({"query": query})

    @app.put("/api/query-bookmarks/<query_id>")
    def update_query_bookmark_api(query_id: str) -> tuple[Response, int] | Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"error": "收藏查询格式无效。"}), 400
        try:
            query = query_bookmarks.update(
                query_id, body.get("name"), body.get("sql"), body.get("note", "")
            )
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        if query is None:
            return jsonify({"error": "找不到这条收藏查询。"}), 404
        return jsonify({"query": query})

    @app.delete("/api/query-bookmarks/<query_id>")
    def delete_query_bookmark_api(query_id: str) -> tuple[Response, int] | Response:
        if not query_bookmarks.delete(query_id):
            return jsonify({"error": "找不到这条收藏查询。"}), 404
        return jsonify({"deleted": True})

    @app.post("/api/query-from-table")
    def query_from_table_api() -> Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("table"), str):
            return jsonify({"error": "请选择要查询的数据表。"}), 400
        table = body["table"]
        columns = body.get("columns")
        if columns is not None and (
            not isinstance(columns, list) or any(not isinstance(column, str) for column in columns)
        ):
            return jsonify({"error": "查询字段格式无效。"}), 400
        try:
            with _connect(database) as connection:
                _ensure_table(connection, table)
                fields = [
                    str(row[1])
                    for row in connection.execute(f"PRAGMA table_info({_identifier(table)})")
                ]
            if columns:
                unknown = [column for column in columns if column not in fields]
                if unknown:
                    raise ValueError(f"找不到字段：{unknown[0]}")
            return jsonify({"sql": build_select(table, columns)})
        except (KeyError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/query.<output_extension>", methods=["GET", "POST"])
    def query_export(output_extension: str) -> Response:
        output_format = {"csv": "csv", "json": "json", "md": "markdown", "html": "html"}.get(
            output_extension.casefold()
        )
        if output_format is None:
            return jsonify({"error": "导出格式必须是 CSV、JSON、Markdown 或 HTML。"}), 404
        body = request.get_json(silent=True) if request.is_json else (
            request.args if request.method == "GET" else request.form
        )
        download_token = body.get("download_token") if isinstance(body, Mapping) else None
        valid_download_token = (
            download_token
            if isinstance(download_token, str) and re.fullmatch(r"[0-9a-f]{32}", download_token)
            else None
        )

        def receipt(response: Response, value: str) -> Response:
            if valid_download_token:
                response.set_cookie(
                    f"sqlite_scout_query_export_{valid_download_token}",
                    value,
                    max_age=600, secure=request.is_secure, samesite="Strict",
                )
            return response

        try:
            sql, parameters = _query_export_request(body)
            if not sql:
                raise ValueError("请输入 SQL 查询。")
            filename = _export_filename(body.get("filename"), output_format)
            if download_token is not None and valid_download_token is None:
                raise ValueError("下载标识格式无效。")
            selected_columns = None
            if "selected_columns" in body:
                if output_format != "html":
                    raise ValueError("仅离线 HTML 数据页支持选择导出列。")
                selected_columns = body["selected_columns"]
                if not request.is_json:
                    try:
                        selected_columns = json.loads(selected_columns)
                    except json.JSONDecodeError as exc:
                        raise ValueError("导出列格式无效。") from exc
                if not isinstance(selected_columns, list):
                    raise ValueError("导出列必须是列序号列表。")
            response = _query_export_response(
                database, sql, parameters, output_format, filename,
                title=body.get("title", "查询结果"), selected_columns=selected_columns,
            )
            receipt(response, response.headers["X-SQLite-Scout-Row-Count"])
            query_history.record(sql, database, parameters)
            return response
        except QueryError as exc:
            payload = {"error": str(exc)}
            if exc.location:
                payload["location"] = exc.location
                payload.update(exc.location)
            return receipt(jsonify(payload), "error"), 400
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return receipt(jsonify({"error": str(exc)}), "error"), 400
        except Exception:
            app.logger.exception("查询导出失败")
            return receipt(jsonify({"error": "导出失败，请重试。"}), "error"), 500

    @app.errorhandler(404)
    def not_found(_error: Any) -> tuple[Response, int]:
        return jsonify({"error": "请求的页面不存在。"}), 404

    return app


def run_server(db_path: str | Path, host: str = "127.0.0.1", port: int = 8765) -> None:
    """在本机启动网页服务，按 Ctrl+C 退出。"""

    app = create_app(db_path)
    app.run(host=host, port=port, debug=False, threaded=True)
