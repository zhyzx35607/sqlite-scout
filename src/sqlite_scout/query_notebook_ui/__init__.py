"""查询笔记的网页界面与 API。"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Any

from flask import Blueprint, Response, jsonify, render_template, request


def create_blueprint(
    store: Any,
    query_runner: Callable[[dict[str, Any], dict[str, Any], int, int], dict[str, Any]],
    csv_runner: Callable[[dict[str, Any], dict[str, Any]], Response],
    database_source: str | None = None,
) -> Blueprint:
    """创建查询笔记页面及 API。执行器由主应用提供，以复用其只读连接。"""

    blueprint = Blueprint(
        "query_notebook",
        __name__,
        template_folder="templates",
        static_folder="static",
        static_url_path="/static",
    )

    @blueprint.get("/")
    def index() -> str:
        return render_template("query_notebook.html")

    @blueprint.get("/api/query-notebook")
    def list_queries() -> Response:
        return jsonify({"queries": store.list()})

    @blueprint.post("/api/query-notebook")
    def create_query() -> tuple[Response, int] | Response:
        try:
            name, sql, descriptions = _query_fields(request.get_json(silent=True))
            return jsonify(
                {"query": store.create(name, sql, descriptions, database_source=database_source)}
            ), 201
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @blueprint.get("/api/query-notebook/<query_id>")
    def get_query(query_id: str) -> tuple[Response, int] | Response:
        query = store.get(query_id)
        if query is None:
            return jsonify({"error": "找不到这条查询笔记。"}), 404
        return jsonify({"query": query})

    @blueprint.put("/api/query-notebook/<query_id>")
    def update_query(query_id: str) -> tuple[Response, int] | Response:
        try:
            name, sql, descriptions = _query_fields(request.get_json(silent=True))
            query = store.update(query_id, name, sql, descriptions)
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        if query is None:
            return jsonify({"error": "找不到这条查询笔记。"}), 404
        return jsonify({"query": query})

    @blueprint.post("/api/query-notebook/<query_id>/copy")
    def copy_query(query_id: str) -> tuple[Response, int] | Response:
        try:
            query = store.copy(query_id)
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400
        if query is None:
            return jsonify({"error": "找不到这条查询笔记。"}), 404
        return jsonify({"query": query}), 201

    @blueprint.delete("/api/query-notebook/<query_id>")
    def delete_query(query_id: str) -> tuple[Response, int] | Response:
        if not store.delete(query_id):
            return jsonify({"error": "找不到这条查询笔记。"}), 404
        return jsonify({"deleted": True})

    @blueprint.post("/api/query-notebook/<query_id>/run")
    def run_query(query_id: str) -> tuple[Response, int] | Response:
        query = store.get(query_id)
        if query is None:
            return jsonify({"error": "找不到这条查询笔记。"}), 404
        try:
            body = request.get_json(silent=True) or {}
            if not isinstance(body, dict):
                raise TypeError("查询参数格式无效。")
            parameters = _query_parameters(body.get("parameters", {}))
            page = _positive_integer(body.get("page", 1), "页码")
            page_size = _positive_integer(body.get("page_size", 100), "每页数量")
            if page_size > 500:
                raise ValueError("每页数量不能超过 500。")
            return jsonify(query_runner(query, parameters, page, page_size))
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    @blueprint.post("/api/query-notebook/<query_id>/csv")
    def export_query(query_id: str) -> tuple[Response, int] | Response:
        query = store.get(query_id)
        if query is None:
            return jsonify({"error": "找不到这条查询笔记。"}), 404
        try:
            body = request.get_json(silent=True) or {}
            if not isinstance(body, dict):
                raise TypeError("查询参数格式无效。")
            return csv_runner(query, _query_parameters(body.get("parameters", {})))
        except (TypeError, ValueError, sqlite3.Error) as exc:
            return jsonify({"error": str(exc)}), 400

    return blueprint


def _query_fields(body: Any) -> tuple[str, str, dict[str, str]]:
    if not isinstance(body, dict):
        raise TypeError("查询笔记格式无效。")
    name = body.get("name")
    sql = body.get("sql")
    descriptions = body.get("parameter_descriptions", {})
    if not isinstance(name, str) or not name.strip():
        raise ValueError("请填写查询名称。")
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("请填写只读 SQL。")
    if not isinstance(descriptions, dict) or any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in descriptions.items()
    ):
        raise ValueError("参数说明必须是名称到说明文字的对应关系。")
    return name.strip(), sql.strip(), descriptions


def _query_parameters(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or any(not isinstance(name, str) for name in value):
        raise ValueError("查询参数格式无效。")
    if any(isinstance(item, (dict, list)) for item in value.values()):
        raise ValueError("参数值必须是文本、数字或空值。")
    return value


def _positive_integer(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{label}必须是大于零的整数。")
    return value


__all__ = ["create_blueprint"]
