"""Render and write Markdown reports for schema comparisons."""
from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from . import _column_text, _index_text, _report_path


def render_markdown(result: dict[str, Any]) -> str:
    """Generate a Markdown report containing all schema differences."""
    tables = result["tables"]
    added = sum(table["status"] == "新增表" for table in tables)
    deleted = sum(table["status"] == "删除表" for table in tables)
    changed = sum(table["status"] not in {"新增表", "删除表", "无结构变化"} for table in tables)
    unchanged = sum(table["status"] == "无结构变化" for table in tables)
    lines = [
        "# SQLite 表结构对比报告",
        "",
        f"- 对比前：{_inline_code(result['before'])}",
        f"- 对比后：{_inline_code(result['after'])}",
        f"- 表：新增 {added}，删除 {deleted}，结构变化 {changed}，无变化 {unchanged}",
    ]

    changed_tables = [table for table in tables if table["status"] != "无结构变化"]
    if not changed_tables:
        lines.extend(["", "两个数据库的表结构一致。"])
        return "\n".join(lines) + "\n"

    for table in changed_tables:
        lines.extend(
            [
                "",
                f"## {_cell(table['status'])}：{_cell(table['name'])}",
                "",
                "| 对象 | 变化 | 名称 | 对比前 | 对比后 |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        rows = []
        for change in table["column_changes"]:
            rows.append(
                (
                    "字段",
                    change["status"],
                    change["name"],
                    _column_text(change["before"]) if change["before"] else "—",
                    _column_text(change["after"]) if change["after"] else "—",
                )
            )
        order_change = table["column_order_change"]
        if order_change:
            rows.append(
                (
                    "字段",
                    "字段顺序变化",
                    "字段顺序",
                    ", ".join(order_change["before"]),
                    ", ".join(order_change["after"]),
                )
            )
        for change in table["index_changes"]:
            rows.append(
                (
                    "索引",
                    change["status"],
                    change["name"],
                    _index_text(change["before"]) if change["before"] else "—",
                    _index_text(change["after"]) if change["after"] else "—",
                )
            )
        if not rows:
            rows.append(
                (
                    "表",
                    table["status"],
                    table["name"],
                    "存在" if table["before_exists"] else "不存在",
                    "存在" if table["after_exists"] else "不存在",
                )
            )
        lines.extend("| " + " | ".join(_cell(value) for value in row) + " |" for row in rows)

    return "\n".join(lines) + "\n"


def write_markdown(result: dict[str, Any], destination: str | Path) -> Path:
    """Write a UTF-8 Markdown report to the requested path."""
    path = _report_path(result, destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_markdown(result), encoding="utf-8")
    return path


def _cell(value: Any) -> str:
    text = html.escape(str(value), quote=False)
    for character in "\\`*_[]~|#":
        text = text.replace(character, f"\\{character}")
    return text.replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")


def _inline_code(value: Any) -> str:
    text = str(value).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    delimiter = "`"
    while delimiter in text:
        delimiter += "`"
    padding = " " if text.strip(" ") and (text.startswith(("`", " ")) or text.endswith(("`", " "))) else ""
    return f"{delimiter}{padding}{text}{padding}{delimiter}"


__all__ = ["render_markdown", "write_markdown"]
