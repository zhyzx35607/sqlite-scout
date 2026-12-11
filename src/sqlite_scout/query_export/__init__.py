"""按列顺序分批读取查询结果，导出供分享的 CSV、JSON 或 Markdown。"""
from __future__ import annotations

import base64
import csv
import html
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..db import SQLiteReader, execute_read_only_query


def preview_query(
    reader: SQLiteReader,
    sql: str,
    *,
    parameters: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """读取完整结果的列名与行数，不把结果集加载到内存。"""
    cursor = execute_read_only_query(reader.connection, sql, parameters)
    try:
        columns = [str(column[0]) for column in (cursor.description or [])]
        if not columns:
            raise ValueError("该语句没有可导出的查询结果")
        row_count = 0
        while rows := cursor.fetchmany(500):
            row_count += len(rows)
        return {"columns": columns, "row_count": row_count}
    finally:
        cursor.close()


def export_query(
    reader: SQLiteReader,
    sql: str,
    destination: str | Path,
    *,
    format: str,
    parameters: Mapping[str, Any] | None = None,
) -> int:
    """将完整查询结果流式写入文件，成功后替换目标并返回行数。"""
    output_format = format.casefold()
    if output_format not in {"csv", "json", "markdown"}:
        raise ValueError("导出格式必须是 csv、json 或 markdown")
    path = Path(destination).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    cursor = execute_read_only_query(reader.connection, sql, parameters)
    temporary_path: Path | None = None
    try:
        columns = [str(column[0]) for column in (cursor.description or [])]
        if not columns:
            raise ValueError("该语句没有可导出的查询结果")
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8-sig" if output_format == "csv" else "utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            if output_format == "csv":
                writer = csv.writer(handle)
                writer.writerow(columns)
            elif output_format == "json":
                handle.write('{"columns":')
                json.dump(columns, handle, ensure_ascii=False)
                handle.write(',"rows":[')
            else:
                handle.write(_markdown_row(columns))
                handle.write("| " + " | ".join("---" for _ in columns) + " |\n")

            row_count = 0
            while rows := cursor.fetchmany(500):
                for row in rows:
                    if output_format == "csv":
                        writer.writerow([value.hex() if isinstance(value, bytes) else value for value in row])
                    elif output_format == "json":
                        if row_count:
                            handle.write(",")
                        json.dump([_json_value(value) for value in row], handle, ensure_ascii=False)
                    else:
                        handle.write(_markdown_row(row))
                    row_count += 1
            if output_format == "json":
                handle.write("]}\n")

        os.replace(temporary_path, path)
        temporary_path = None
        return row_count
    finally:
        cursor.close()
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"$type": "blob", "base64": base64.b64encode(value).decode("ascii")}
    return value


def _markdown_row(values: Sequence[Any]) -> str:
    return "| " + " | ".join(_markdown_cell(value) for value in values) + " |\n"


def _markdown_cell(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        value = "base64:" + base64.b64encode(value).decode("ascii")
    text = html.escape(str(value), quote=False).replace("\\", "\\\\")
    for character in "|*_`[]":
        text = text.replace(character, "\\" + character)
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


__all__ = ["export_query", "preview_query"]
