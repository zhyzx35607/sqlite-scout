#!/usr/bin/env python3
"""通过真实 CLI 服务验证 SQLite 表浏览、筛选、排序和 CSV 导出。"""

from __future__ import annotations

import csv
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
ROW_COUNT = 620


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(url: str, *, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    with urlopen(Request(url, data=data, headers=headers, method=method), timeout=5) as response:
        return response.status, response.headers, response.read()


def make_database(path: Path) -> list[tuple[int, str | None, str, int]]:
    rows = []
    regions = ["华东", "华南", "华北", "西南"]
    for row_id in range(1, ROW_COUNT + 1):
        region = None if row_id % 31 == 0 else regions[row_id % len(regions)]
        note = f"临时查询关键词-{row_id}" if row_id % 13 == 0 else f"普通记录-{row_id}"
        rows.append((row_id, region, note, (row_id * 17) % 1009))

    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE records (id INTEGER PRIMARY KEY, region TEXT, note TEXT, amount INTEGER)"
        )
        connection.executemany("INSERT INTO records VALUES (?, ?, ?, ?)", rows)
    return rows


def wait_for_server(process: subprocess.Popen, url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页进程提前退出：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            status, _, _ = request(url)
            if status == 200:
                return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待网页启动超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-table-browser-smoke-") as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "records.sqlite"
        rows = make_database(database)
        environment = os.environ.copy()
        environment["TMPDIR"] = str(scratch)
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        source_path = str(ROOT / "src")
        environment["PYTHONPATH"] = source_path + os.pathsep + environment.get("PYTHONPATH", "")

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        log_path = scratch / "server.log"
        process = None
        with log_path.open("w", encoding="utf-8") as log_file:
            try:
                process = subprocess.Popen(
                    [
                        sys.executable, "-m", "sqlite_scout", "open", str(database),
                        "--host", "127.0.0.1", "--port", str(port), "--no-browser",
                    ],
                    cwd=ROOT,
                    env=environment,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                )
                wait_for_server(process, base_url + "/", log_path)

                _, _, page = request(base_url + "/")
                page_text = page.decode("utf-8")
                assert 'id="filter-conditions"' in page_text and "选择左侧的表" in page_text, (
                    "真实浏览器入口未显示表浏览功能"
                )

                _, _, table_list = request(base_url + "/api/tables")
                assert any(item["name"] == "records" for item in json.loads(table_list)["tables"]), "网页没有列出示例表"

                _, _, first_page_bytes = request(base_url + "/api/table/records?page=1&page_size=40")
                first_page = json.loads(first_page_bytes)
                assert first_page["total"] == ROW_COUNT and first_page["pages"] == 16, "浏览总数或分页信息不正确"
                assert len(first_page["rows"]) == 40 and first_page["rows"][0][0] == 1, "第一页记录不正确"
                _, _, second_page_bytes = request(base_url + "/api/table/records?page=2&page_size=40")
                second_page = json.loads(second_page_bytes)
                assert second_page["page"] == 2 and second_page["rows"][0][0] == 41, "第二页记录不正确"

                selected_regions = [row for row in rows if row[1] == "华东"]
                equal_payload = {
                    "table": "records",
                    "filters": [{"field": "region", "op": "eq", "value": "华东"}],
                    "columns": ["id", "region"],
                    "sort_by": "id",
                    "descending": True,
                    "page": 1,
                    "page_size": 500,
                }
                _, _, equal_bytes = request(base_url + "/api/filter", method="POST", payload=equal_payload)
                equal_result = json.loads(equal_bytes)
                expected_ids = sorted((row[0] for row in selected_regions), reverse=True)
                assert equal_result["total"] == len(expected_ids), "指定值筛选行数不正确"
                assert [row[0] for row in equal_result["rows"]] == expected_ids, "指定值筛选或降序排序不正确"

                null_payload = {
                    "table": "records",
                    "filters": [{"field": "region", "op": "is_null"}],
                    "columns": ["id", "region"],
                    "sort_by": "id",
                    "descending": False,
                    "page": 1,
                    "page_size": 500,
                }
                _, _, null_bytes = request(base_url + "/api/filter", method="POST", payload=null_payload)
                null_result = json.loads(null_bytes)
                expected_null_ids = [row[0] for row in rows if row[1] is None]
                assert [row[0] for row in null_result["rows"]] == expected_null_ids, "空值筛选结果不正确"

                matching_rows = [
                    row for row in rows
                    if row[1] == "华东" and 200 <= row[3] <= 900
                ]
                keyword_payload = {
                    "table": "records",
                    "filters": [{"field": "amount", "op": "range", "min": 200, "max": 900}],
                    "search": "华东",
                    "columns": ["id", "note", "amount"],
                    "sort_by": "amount",
                    "descending": True,
                    "page": 2,
                    "page_size": 10,
                }
                _, _, keyword_bytes = request(base_url + "/api/filter", method="POST", payload=keyword_payload)
                keyword_result = json.loads(keyword_bytes)
                expected_matches = sorted(
                    matching_rows,
                    key=lambda row: row[3],
                    reverse=True,
                )
                expected_page = expected_matches[10:20]
                assert keyword_result["total"] == len(expected_matches), "关键词筛选行数不正确"
                expected_pages = max(1, (len(expected_matches) + 9) // 10)
                assert keyword_result["page"] == 2 and keyword_result["pages"] == expected_pages, "关键词结果分页不正确"
                assert keyword_result["rows"] == [[row[0], row[2], row[3]] for row in expected_page], "关键词筛选分页或排序不正确"

                _, csv_headers, csv_bytes = request(
                    base_url + "/filter.csv", method="POST", payload=keyword_payload
                )
                csv_rows = list(csv.reader(csv_bytes.decode("utf-8-sig").splitlines()))
                assert "text/csv" in csv_headers.get("Content-Type", ""), "筛选导出没有返回 CSV"
                assert csv_rows[0] == ["id", "note", "amount"], "CSV 字段不正确"
                assert csv_rows[1:] == [[str(row[0]), row[2], str(row[3])] for row in expected_matches], (
                    "CSV 未导出完整的当前关键词筛选结果或排序不正确"
                )

                print(
                    f"表浏览冒烟通过：真实 CLI/HTTP 服务浏览 {ROW_COUNT} 行，验证分页、指定值与空值筛选、"
                    f"跨字段关键词与范围筛选、排序及 {len(expected_matches)} 行 CSV 导出。"
                )
                return 0
            finally:
                if process is not None and process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
