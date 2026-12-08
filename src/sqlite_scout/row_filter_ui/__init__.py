"""筛选结果的网页 CSV 输出。"""

from __future__ import annotations

import csv
import io
import sqlite3

from flask import Response


def stream_csv(connection: sqlite3.Connection, sql: str, params: list[object]) -> Response:
    """分批读取完整查询结果并流式返回 CSV。"""

    try:
        cursor = connection.execute(sql, params)
        columns = [description[0] for description in (cursor.description or [])]
        if not columns:
            raise ValueError("该筛选没有可导出的查询结果。")
    except Exception:
        connection.close()
        raise

    def chunks():
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        try:
            writer.writerow(columns)
            yield "\ufeff" + output.getvalue()
            while rows := cursor.fetchmany(500):
                output.seek(0)
                output.truncate(0)
                writer.writerows(
                    [[value.hex() if isinstance(value, bytes) else value for value in row]
                     for row in rows]
                )
                yield output.getvalue()
        finally:
            connection.close()

    response = Response(chunks(), mimetype="text/csv; charset=utf-8")
    response.headers["Content-Disposition"] = "attachment; filename=sqlite-scout-filter.csv"
    return response
