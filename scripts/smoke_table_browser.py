#!/usr/bin/env python3
"""通过真实 SQLite 文件和 CLI 网页进程检查表格浏览功能。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
ROW_COUNT = 420


def note_for(row_id: int) -> str | None:
    if row_id == 1:
        return " =1+1"
    if row_id == 2:
        return ""
    if row_id % 23 == 0:
        return None
    if row_id % 19 == 0:
        return "包含关键词"
    return f"备注{row_id}"


def make_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE records (id INTEGER PRIMARY KEY, label TEXT NOT NULL, status TEXT, note TEXT)"
        )
        connection.executemany(
            "INSERT INTO records VALUES (?, ?, ?, ?)",
            [
                (
                    row_id,
                    f"记录{row_id:03d}",
                    None if row_id % 11 == 0 else "已完成" if row_id % 3 == 0 else "处理中",
                    note_for(row_id),
                )
                for row_id in range(1, ROW_COUNT + 1)
            ],
        )


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(url: str, *, payload: dict | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    http_request = Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        response = urlopen(http_request, timeout=5)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.headers, response.read()


def wait_for_server(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页进程提前退出：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            status, _, _ = request(base_url + "/")
            if status == 200:
                return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待网页启动超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def verify_browser(base_url: str, database: Path) -> None:
    status, _, page = request(base_url + "/")
    html = page.decode("utf-8")
    assert status == 200 and 'lang="zh-CN"' in html, "网页入口或简体中文页面没有正常加载"
    assert "records" in html and "选择左侧的表" in html, "首页没有显示可浏览的数据库表"
    for control in (
        'data-table="records"',
        'id="data-table"',
        'id="table-search-keyword"',
        'id="filter-conditions"',
        'id="filter-sort-column"',
        'id="filter-sort-direction"',
        'id="apply-row-filter"',
        'id="download-filter-csv"',
        'id="pager"',
    ):
        assert control in html, f"首页缺少表格浏览控件：{control}"

    status, _, client_bytes = request(base_url + "/static/app.js")
    client = client_bytes.decode("utf-8")
    assert status == 200 and 'fetch("/api/table-browser"' in client, "网页没有连接表格浏览接口"
    assert 'fetch("/api/table-browser.csv"' in client, "网页没有连接当前结果 CSV 导出接口"
    assert "data-sort-field" in client, "表格字段表头没有排序交互"

    status, _, table_list = request(base_url + "/api/tables")
    tables = json.loads(table_list)["tables"]
    assert status == 200 and any(table["name"] == "records" for table in tables), "表列表没有返回真实表"

    first_query = {"table": "records", "page": 1, "page_size": 40, "search": "", "filters": []}
    first_status, _, first_bytes = request(base_url + "/api/table-browser", payload=first_query)
    second_query = {**first_query, "page": 2}
    second_status, _, second_bytes = request(base_url + "/api/table-browser", payload=second_query)
    first_page, second_page = json.loads(first_bytes), json.loads(second_bytes)
    assert first_status == second_status == 200, "表格分页请求失败"
    assert first_page["total"] == ROW_COUNT and first_page["pages"] == 11, "总行数或分页数量不正确"
    assert len(first_page["rows"]) == len(second_page["rows"]) == 40, "分页没有返回实际行数据"
    assert first_page["rows"][0][0] == 1 and second_page["rows"][0][0] == 41, "翻页数据顺序不正确"

    matching_ids = [row_id for row_id in range(1, ROW_COUNT + 1) if row_id % 19 == 0]
    keyword_filter = {
        "search": "关键词",
        "filters": [],
        "table": "records",
        "sort_by": "id",
        "descending": True,
        "page": 1,
        "page_size": 7,
    }
    status, _, filtered_bytes = request(base_url + "/api/table-browser", payload=keyword_filter)
    filtered = json.loads(filtered_bytes)
    expected_descending = list(reversed(matching_ids))
    assert status == 200 and filtered["total"] == len(matching_ids), "关键词筛选结果数量不正确"
    assert [row[0] for row in filtered["rows"]] == expected_descending[:7], "筛选排序或第一页数据不正确"
    keyword_filter["page"] = 2
    _, _, next_page_bytes = request(base_url + "/api/table-browser", payload=keyword_filter)
    next_page = json.loads(next_page_bytes)
    assert [row[0] for row in next_page["rows"]] == expected_descending[7:14], "筛选结果翻页不正确"

    exact_filter = {
        "table": "records",
        "filters": [{"field": "status", "op": "eq", "value": "已完成"}],
        "search": "",
        "page": 1,
        "page_size": 100,
    }
    status, _, exact_bytes = request(base_url + "/api/table-browser", payload=exact_filter)
    exact = json.loads(exact_bytes)
    expected_exact = [row_id for row_id in range(1, ROW_COUNT + 1) if row_id % 3 == 0 and row_id % 11 != 0]
    assert status == 200 and exact["total"] == len(expected_exact), "指定值筛选行数不正确"
    exact_filter["page"] = 2
    _, _, exact_second_bytes = request(base_url + "/api/table-browser", payload=exact_filter)
    exact_second = json.loads(exact_second_bytes)
    assert {row[0] for row in exact["rows"] + exact_second["rows"]} == set(expected_exact), "指定值筛选结果不正确"

    empty_string_filter = {
        "table": "records",
        "filters": [{"field": "note", "op": "eq", "value": ""}],
        "search": "",
        "page": 1,
        "page_size": 100,
    }
    status, _, empty_string_bytes = request(
        base_url + "/api/table-browser", payload=empty_string_filter
    )
    empty_string_rows = json.loads(empty_string_bytes)
    assert status == 200 and empty_string_rows["total"] == 1, "空字符串指定值筛选行数不正确"
    assert empty_string_rows["rows"][0][0] == 2, "空字符串指定值筛选结果不正确"

    null_filter = {
        "table": "records",
        "filters": [{"field": "status", "op": "is_null"}],
        "search": "",
        "page": 1,
        "page_size": 100,
    }
    status, _, null_bytes = request(base_url + "/api/table-browser", payload=null_filter)
    nulls = json.loads(null_bytes)
    expected_nulls = [row_id for row_id in range(1, ROW_COUNT + 1) if row_id % 11 == 0]
    assert status == 200 and nulls["total"] == len(expected_nulls), "空值筛选行数不正确"
    assert {row[0] for row in nulls["rows"]} == set(expected_nulls), "空值筛选结果不正确"

    keyword_filter["page"] = 1
    status, headers, csv_bytes = request(base_url + "/api/table-browser.csv", payload=keyword_filter)
    exported = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    assert status == 200 and "text/csv" in headers.get("Content-Type", ""), "没有下载当前筛选 CSV"
    assert exported[0] == ["id", "label", "status", "note"], "CSV 字段名不正确"
    assert [int(row[0]) for row in exported[1:]] == expected_descending, "CSV 没有导出完整的已排序筛选结果"

    formula_filter = {"table": "records", "filters": [{"field": "id", "op": "eq", "value": 1}]}
    status, _, formula_csv_bytes = request(base_url + "/api/table-browser.csv", payload=formula_filter)
    formula_rows = list(csv.reader(io.StringIO(formula_csv_bytes.decode("utf-8-sig"))))
    assert status == 200 and formula_rows[1][3] == "' =1+1", "CSV 没有将公式样式文本转义为普通文本"

def main() -> int:
    with tempfile.TemporaryDirectory(prefix="table-browser-smoke-", dir=ROOT) as name:
        scratch = Path(name)
        database = scratch / "browser.sqlite"
        log_path = scratch / "web.log"
        make_database(database)
        original_hash = hashlib.sha256(database.read_bytes()).digest()
        environment = os.environ.copy()
        environment.update(
            {
                "TMPDIR": str(scratch),
                "XDG_CONFIG_HOME": str(scratch / "config"),
                "XDG_DATA_HOME": str(scratch / "data"),
                "PYTHONPATH": str(ROOT / "src") + os.pathsep + environment.get("PYTHONPATH", ""),
            }
        )
        port = free_port()
        with log_path.open("w", encoding="utf-8") as log_file:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "sqlite_scout",
                    "open",
                    str(database),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--no-browser",
                ],
                cwd=ROOT,
                env=environment,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            try:
                base_url = f"http://127.0.0.1:{port}"
                wait_for_server(process, base_url, log_path)
                verify_browser(base_url, database)
                assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "浏览操作修改了源数据库"
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
        print("通过：真实 SQLite 表格分页、关键词与值/空值筛选、排序和 CSV 导出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
