#!/usr/bin/env python3
"""通过已安装的 CLI 和真实网页检查查询笔记持久化、参数绑定与 CSV。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
DEMO_SCRIPT = ROOT / "examples/query_notebook/create_demo.py"
QUERY_FILE = ROOT / "examples/query_notebook/customer_orders.sql"
QUERY_NAME = "客户日期范围内的订单"
API_ROOT = "/query-notebook/api/query-notebook"


def request(url: str, *, method: str = "GET", payload: dict[str, Any] | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    with urlopen(Request(url, data=data, headers=headers, method=method), timeout=5) as response:
        return response.status, response.headers, response.read()


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def wait_for_server(process: subprocess.Popen[bytes], url: str, log_path: Path) -> None:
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


def start_server(scout: str, database: Path, port: int, environment: dict[str, str], log_path: Path):
    log_file = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [scout, "open", str(database), "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
        cwd=ROOT,
        env=environment,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    return process, log_file


def stop_server(process: subprocess.Popen[bytes], log_file) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log_file.close()


def run_web_query(base_url: str, query_id: str, customer_id: int) -> dict[str, Any]:
    status, _, response = request(
        f"{base_url}{API_ROOT}/{query_id}/run",
        method="POST",
        payload={
            "parameters": {
                "customer_id": customer_id,
                "start_date": "2025-03-01",
                "end_date": "2025-03-31",
            },
            "page": 1,
            "page_size": 100,
        },
    )
    assert status == 200, "网页运行查询失败"
    return json.loads(response.decode("utf-8"))


def main() -> int:
    scout = shutil.which("sqlite-scout")
    if scout is None:
        raise RuntimeError("请先安装项目，再运行查询笔记冒烟检查。")

    scratch = Path(tempfile.mkdtemp(prefix=".query-notebook-smoke-", dir=ROOT))
    environment = os.environ.copy()
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "query-notebook-data")
    environment["TMPDIR"] = str(scratch)
    database = scratch / "orders.sqlite"
    log_path = scratch / "server.log"
    csv_path = scratch / "cli-orders.csv"
    process = None
    log_file = None

    try:
        subprocess.run(
            [os.environ.get("PYTHON", "python3"), str(DEMO_SCRIPT), "--output", str(database)],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        original_hash = hashlib.sha256(database.read_bytes()).digest()
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        process, log_file = start_server(scout, database, port, environment, log_path)
        wait_for_server(process, base_url + "/query-notebook/", log_path)

        status, _, page = request(base_url + "/query-notebook/")
        assert status == 200 and "查询笔记" in page.decode("utf-8"), "查询笔记页面未打开"
        sql = QUERY_FILE.read_text(encoding="utf-8")
        status, _, created_bytes = request(
            base_url + API_ROOT,
            method="POST",
            payload={
                "name": QUERY_NAME,
                "sql": sql,
                "parameter_descriptions": {
                    "customer_id": "客户编号",
                    "start_date": "起始日期",
                    "end_date": "截止日期",
                },
            },
        )
        created = json.loads(created_bytes.decode("utf-8"))
        query_id = created["query"]["id"]
        assert status == 201 and created["query"]["parameter_names"] == [
            "customer_id", "start_date", "end_date"
        ], "查询笔记未保存参数及说明"

        first_result = run_web_query(base_url, query_id, 101)
        assert [row[0] for row in first_result["rows"]] == [5001, 5002], "客户 101 的网页结果不正确"

        stop_server(process, log_file)
        process, log_file = start_server(scout, database, port, environment, log_path)
        wait_for_server(process, base_url + "/query-notebook/", log_path)
        status, _, listed_bytes = request(base_url + API_ROOT)
        listed = json.loads(listed_bytes.decode("utf-8"))["queries"]
        assert status == 200 and any(item["id"] == query_id for item in listed), "重启后查询笔记没有保留"

        second_result = run_web_query(base_url, query_id, 102)
        assert first_result["rows"] != second_result["rows"], "网页参数变化没有改变查询结果"

        parameters = [
            "--param", "customer_id=102",
            "--param", "start_date=2025-03-01",
            "--param", "end_date=2025-03-31",
        ]
        listing = subprocess.run(
            [scout, "query-notebook", "list"],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        assert QUERY_NAME in listing.stdout, "CLI 查询列表没有显示网页保存的查询"
        subprocess.run(
            [
                scout,
                "query-notebook",
                "run",
                str(database),
                query_id,
                *parameters,
                "--max-rows",
                "1",
                "--csv",
                str(csv_path),
            ],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )

        status, headers, web_csv = request(
            f"{base_url}{API_ROOT}/{query_id}/csv",
            method="POST",
            payload={
                "parameters": {
                    "customer_id": 102,
                    "start_date": "2025-03-01",
                    "end_date": "2025-03-31",
                }
            },
        )
        assert status == 200 and "text/csv" in headers.get("Content-Type", ""), "网页 CSV 下载失败"
        web_rows = list(csv.reader(io.StringIO(web_csv.decode("utf-8-sig"))))
        with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
            cli_rows = list(csv.reader(csv_file))
        assert cli_rows == web_rows, "CLI CSV 与网页 CSV 结果不一致"
        assert [int(row[0]) for row in web_rows[1:]] == [5004, 5005], "网页 CSV 参数结果不正确"
        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "查询笔记操作修改了源数据库"
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 6

        print("通过：安装后的 CLI 与网页均可重开、绑定参数并导出一致 CSV，源数据库保持只读。")
        return 0
    finally:
        if process is not None and log_file is not None:
            stop_server(process, log_file)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
