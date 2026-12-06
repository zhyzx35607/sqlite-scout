#!/usr/bin/env python3
"""安装并端到端检查 SQLite Scout，无需浏览器或外部服务。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional
from urllib.error import URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
QUERY = "SELECT name FROM customers ORDER BY id"
EXPECTED_NAMES = ["林晓", "周宁", "陈默", "赵晨", "苏晴"]


def request(url: str, *, method: str = "GET", payload: Optional[dict] = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    with urlopen(Request(url, data=data, headers=headers, method=method), timeout=5) as response:
        return response.status, response.headers, response.read()


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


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
    # 临时目录留在仓库工作区内，虚拟环境位于 TMPDIR/venv，并在退出时清理。
    scratch = Path(tempfile.mkdtemp(prefix=".sqlite-scout-smoke-", dir=ROOT))
    environment = os.environ.copy()
    environment["TMPDIR"] = str(scratch)
    venv = scratch / "venv"
    python = venv / "bin" / "python"
    scout = venv / "bin" / "sqlite-scout"
    database = scratch / "shop.sqlite"
    csv_path = scratch / "customers.csv"
    log_path = scratch / "server.log"
    server = None
    log_file = None

    try:
        subprocess.run([sys.executable, "-m", "venv", str(venv)], cwd=ROOT, env=environment, check=True)
        subprocess.run([str(python), "-m", "pip", "install", "."], cwd=ROOT, env=environment, check=True)

        port = free_port()
        log_file = log_path.open("w", encoding="utf-8")
        server = subprocess.Popen(
            [str(scout), "demo", "--database", str(database), "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
            cwd=ROOT,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        base_url = f"http://127.0.0.1:{port}"
        wait_for_server(server, base_url + "/", log_path)
        original_hash = hashlib.sha256(database.read_bytes()).digest()

        status, _, page = request(base_url + "/")
        assert status == 200 and "只读模式" in page.decode("utf-8"), "网页没有显示只读状态"

        status, _, tables_response = request(base_url + "/api/tables")
        tables = json.loads(tables_response.decode("utf-8"))["tables"]
        assert status == 200 and any(table["name"] == "customers" for table in tables), "没有读取到示例表"

        _, _, first_page_response = request(base_url + "/api/table/customers?page=1&page_size=2")
        first_page = json.loads(first_page_response.decode("utf-8"))
        _, _, second_page_response = request(base_url + "/api/table/customers?page=2&page_size=2")
        second_page = json.loads(second_page_response.decode("utf-8"))
        assert first_page["fields"][0]["name"] == "id", "没有读取到表字段"
        assert len(first_page["rows"]) == 2 and len(second_page["rows"]) == 2, "分页预览没有返回预期行数"
        assert first_page["rows"] != second_page["rows"], "翻页没有改变预览数据"

        status, _, query_response = request(base_url + "/api/query", method="POST", payload={"sql": QUERY})
        query = json.loads(query_response.decode("utf-8"))
        assert status == 200 and [row[0] for row in query["rows"]] == EXPECTED_NAMES, "网页只读查询结果不正确"

        status, headers, download = request(base_url + "/query.csv", method="POST", payload={"sql": QUERY})
        downloaded_rows = list(csv.reader(io.StringIO(download.decode("utf-8-sig"))))
        assert status == 200 and "text/csv" in headers.get("Content-Type", ""), "网页没有返回 CSV 下载"
        assert downloaded_rows == [["name"]] + [[name] for name in EXPECTED_NAMES], "网页 CSV 内容不正确"

        subprocess.run([str(scout), "query", str(database), QUERY, "--csv", str(csv_path)], cwd=ROOT, env=environment, check=True)
        with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
            cli_rows = list(csv.reader(csv_file))
        assert cli_rows == downloaded_rows, "CLI CSV 与预期结果不一致"
        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "查询操作修改了源数据库"

        print("通过：干净虚拟环境安装、demo 启动、网页结构与分页、查询、网页/CLI CSV 导出及源库只读检查。")
        return 0
    finally:
        if server is not None and server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
        if log_file is not None:
            log_file.close()
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
