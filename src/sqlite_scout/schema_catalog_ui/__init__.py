"""SQLite 数据库结构说明书网页入口。"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from flask import Blueprint, Response, render_template, request

from ..data_dictionary import (
    DataDictionaryError,
    describe_database,
    render_markdown,
    render_mermaid,
    search_catalog,
)


def create_blueprint(database: str | Path) -> Blueprint:
    """创建绑定到现有只读数据库路径的结构说明页面。"""

    blueprint = Blueprint(
        "schema_catalog",
        __name__,
        template_folder="templates",
    )

    @blueprint.get("/")
    def index() -> str:
        query = request.args.get("q", "").strip()
        markdown_source = ""
        mermaid_source = ""
        report_table_count = 0
        report_has_relationships = False
        try:
            catalog = describe_database(database)
            markdown_source = render_markdown(catalog, include_mermaid=True)
            mermaid_source = render_mermaid(catalog)
            report_table_count = len(catalog["tables"])
            report_has_relationships = bool(catalog["relationships"])
            if query:
                catalog = search_catalog(catalog, query)
            error = ""
        except DataDictionaryError as exc:
            catalog = {"tables": [], "relationships": []}
            error = str(exc)
        return render_template(
            "schema_catalog.html",
            catalog=catalog,
            db_path=str(database),
            query=query,
            error=error,
            markdown_source=markdown_source,
            mermaid_source=mermaid_source,
            report_table_count=report_table_count,
            report_has_relationships=report_has_relationships,
        )

    @blueprint.get("/markdown")
    def markdown() -> Response:
        try:
            content = render_markdown(describe_database(database), include_mermaid=True)
        except DataDictionaryError as exc:
            return Response(str(exc), status=400, content_type="text/plain; charset=utf-8")
        return Response(
            content,
            content_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": (
                    'attachment; filename="sqlite-scout-schema.md"; '
                    "filename*=UTF-8''" + quote("SQLite-Scout-数据库结构说明.md", safe="")
                )
            },
        )

    @blueprint.get("/mermaid")
    def mermaid() -> Response:
        try:
            content = render_mermaid(describe_database(database))
        except DataDictionaryError as exc:
            return Response(str(exc), status=400, content_type="text/plain; charset=utf-8")
        return Response(
            content,
            content_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": (
                    'attachment; filename="sqlite-scout-schema.mmd"; '
                    "filename*=UTF-8''" + quote("SQLite-Scout-数据库结构报告.mmd", safe="")
                )
            },
        )

    return blueprint


__all__ = ["create_blueprint"]
