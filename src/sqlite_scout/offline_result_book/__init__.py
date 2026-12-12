"""按列位置将查询结果逐行写入独立的离线 HTML 数据页。"""
from __future__ import annotations

import base64
import html
import json
import math
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO


def _cell(value: Any) -> Any:
    if isinstance(value, bytes):
        return "base64:" + base64.b64encode(value).decode("ascii")
    if isinstance(value, int) and abs(value) > 2**53 - 1:
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _script_json(values: list[Any]) -> str:
    text = json.dumps(values, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def write_result_book(
    handle: TextIO,
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    selected_columns: Sequence[int] | None = None,
    title: str = "查询结果",
) -> int:
    """按指定的零基列序号和顺序写出结果，返回写入的数据行数。"""
    if not isinstance(title, str):
        raise ValueError("数据页标题必须是字符串。")
    if selected_columns is None:
        selected_columns = range(len(columns))
    if not isinstance(selected_columns, Sequence) or isinstance(
        selected_columns, (str, bytes, bytearray)
    ):
        raise ValueError("请选择要导出的列。")
    indexes = tuple(selected_columns)
    if not indexes:
        raise ValueError("请至少选择一列。")
    if any(type(index) is not int or not 0 <= index < len(columns) for index in indexes):
        raise ValueError("所选列序号无效。")
    if len(set(indexes)) != len(indexes):
        raise ValueError("不能重复选择同一列。")

    template = Path(__file__).with_name("page.html").read_text(encoding="utf-8")
    before, after = template.split("<!--RESULT_DATA-->")
    query_time = datetime.now().astimezone().isoformat(sep=" ", timespec="seconds")
    before = before.replace("{{QUERY_TIME}}", query_time)
    handle.write(before.replace("{{TITLE}}", html.escape(title.strip() or "查询结果")))
    handle.write('{"columns":')
    handle.write(_script_json([columns[index] for index in indexes]))
    handle.write(',"rows":[')
    row_count = 0
    for row in rows:
        if row_count:
            handle.write(",")
        handle.write(_script_json([_cell(row[index]) for index in indexes]))
        row_count += 1
    handle.write("]}")
    handle.write(after)
    return row_count
