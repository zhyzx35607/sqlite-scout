#!/usr/bin/env python3
"""用真实 SQLite 文件运行结构比较 CLI 与本地网页 HTTP 冒烟。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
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


def create_databases(directory: Path) -> tuple[Path, Path]:
    before = directory / "before.sqlite"
    after = directory / "after.sqlite"
    with sqlite3.connect(before) as connection:
        connection.executescript(
            """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, active INTEGER, legacy_code CHAR(8));
            CREATE INDEX idx_customers_name ON customers(name);
            CREATE TABLE retired_orders (id INTEGER PRIMARY KEY);
            CREATE TABLE stable_records (id INTEGER PRIMARY KEY, label TEXT NOT NULL, created_at TEXT);
            CREATE UNIQUE INDEX idx_stable_records_label ON stable_records(label);
            """
        )
    with sqlite3.connect(after) as connection:
        connection.executescript(
            """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, active INTEGER, name VARCHAR(80), email TEXT);
            CREATE UNIQUE INDEX idx_customers_email ON customers(email);
            CREATE TABLE new_orders (id INTEGER PRIMARY KEY, total DECIMAL(10, 2));
            CREATE TABLE stable_records (id INTEGER PRIMARY KEY, label TEXT NOT NULL, created_at TEXT);
            CREATE UNIQUE INDEX idx_stable_records_label ON stable_records(label);
            """
        )
    return before, after


def digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(url: str, *, method: str = "GET", body: bytes | None = None, content_type: str | None = None):
    headers = {"Content-Type": content_type} if content_type else {}
    try:
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=10) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


def multipart_upload(before: Path, after: Path, endpoint: str, base_url: str):
    boundary = "sqlite-scout-schema-compare-smoke"
    chunks = []
    for name, path in (("before", before), ("after", after)):
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"; filename="{path.name}"\r\n'.encode(),
                b"Content-Type: application/vnd.sqlite3\r\n\r\n",
                path.read_bytes(),
                b"\r\n",
            ]
        )
    chunks.append(f"--{boundary}--\r\n".encode())
    return request(
        base_url + endpoint,
        method="POST",
        body=b"".join(chunks),
        content_type=f"multipart/form-data; boundary={boundary}",
    )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    scratch = Path(tempfile.mkdtemp(prefix="sqlite-scout-schema-compare-smoke-"))
    environment = os.environ.copy()
    environment["TMPDIR"] = str(scratch)
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = source_path + os.pathsep + environment.get("PYTHONPATH", "")
    before, after = create_databases(scratch)
    before_hash, after_hash = digest(before), digest(after)
    process = None
    log_file = None
    try:
        csv_path, html_path = scratch / "cli-schema.csv", scratch / "cli-schema.html"
        cli = subprocess.run(
            [sys.executable, "-m", "sqlite_scout", "schema-compare", str(before), str(after),
             "--csv", str(csv_path), "--html", str(html_path)],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )
        require("new_orders" in cli.stdout and "retired_orders" in cli.stdout, "CLI 未列出新增和删除表")
        require("表：新增 1，删除 1，结构变化 1，无变化 1" in cli.stdout,
                "CLI 未准确统计新增、删除、变化和一致表")
        require("stable_records" not in cli.stdout, "CLI 错误报告了一致表的结构变化")
        cli_csv = csv_path.read_text(encoding="utf-8-sig")
        for item in (
            "legacy_code", "email", "TEXT", "VARCHAR(80)",
            "idx_customers_name", "idx_customers_email",
        ):
            require(item in cli_csv, f"CLI CSV 缺少结构差异：{item}")
        require("stable_records" not in cli_csv and "idx_stable_records_label" not in cli_csv,
                "CLI CSV 错误导出了一致表或一致索引")
        html_text = html_path.read_text(encoding="utf-8")
        require("VARCHAR(80)" in html_text, "CLI HTML 未体现字段类型变化")
        require("字段顺序变化" in cli.stdout and "字段顺序变化" in html_text, "CLI/HTML 未体现字段顺序变化")
        require("stable_records" not in html_text, "CLI HTML 错误报告了一致表的结构变化")

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        log_file = (scratch / "web.log").open("w", encoding="utf-8")
        process = subprocess.Popen(
            [sys.executable, "-m", "sqlite_scout", "open", str(before), "--host", "127.0.0.1",
             "--port", str(port), "--no-browser"],
            cwd=ROOT,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("网页服务提前退出：\n" + (scratch / "web.log").read_text(encoding="utf-8"))
            try:
                status, _, page = request(base_url + "/schema-compare/")
                if status == 200:
                    break
            except (URLError, TimeoutError, OSError):
                time.sleep(0.15)
        else:
            raise RuntimeError("等待结构比较网页超时：\n" + (scratch / "web.log").read_text(encoding="utf-8"))
        page_text = page.decode("utf-8")
        require("schema-compare" in page_text and "before" in page_text and "after" in page_text,
                "结构比较网页未显示两份数据库文件选择项")

        status, _, response = multipart_upload(before, after, "/schema-compare/api/compare", base_url)
        require(status == 200, f"网页结构比较失败：{response.decode('utf-8', errors='replace')}")
        result = json.loads(response.decode("utf-8"))
        tables = {table["name"]: table for table in result["tables"]}
        require("new_orders" in tables and "retired_orders" in tables, "网页结果未显示新增、删除的表")
        stable_changes = tables.get("stable_records")
        require(stable_changes is not None, "网页结果未返回两侧共有的一致表")
        require(stable_changes["status"] == "无结构变化", "网页错误报告了一致表的结构变化")
        require(not stable_changes["column_changes"] and not stable_changes["index_changes"]
                and stable_changes["column_order_change"] is None,
                "网页未确认一致表的字段和索引均一致")
        customer_changes = tables["customers"]
        require(any(item["name"] == "legacy_code" for item in customer_changes["column_changes"]),
                "网页结果未显示删除字段")
        require(any(item["name"] == "email" for item in customer_changes["column_changes"]),
                "网页结果未显示新增字段")
        require(
            {item["name"] for item in customer_changes["column_changes"]}
            == {"legacy_code", "email", "name"},
            "网页错误报告了共同字段的结构变化",
        )
        name_change = next(item for item in customer_changes["column_changes"] if item["name"] == "name")
        require(name_change["before"]["type"] == "TEXT" and name_change["after"]["type"] == "VARCHAR(80)",
                "网页结果未显示字段类型变化")
        require(customer_changes["column_order_change"] == {
            "before": ["id", "name", "active"], "after": ["id", "active", "name"]
        }, "网页结果未显示字段顺序变化")
        index_changes = [item["name"] for item in customer_changes["index_changes"]]
        require("idx_customers_email" in index_changes and "idx_customers_name" in index_changes,
                "网页结果未显示索引新增和删除")
        for side, expected, absent in (
            ("before", "idx_customers_name", "idx_customers_email"),
            ("after", "idx_customers_email", "idx_customers_name"),
        ):
            status, _, catalog = request(
                f"{base_url}/schema-compare/catalog/{result['comparison_id']}/{side}?table=customers"
            )
            contents = catalog.decode("utf-8")
            require(status == 200 and expected in contents and absent not in contents,
                    f"{side} 结构目录没有使用相应上传文件")
            status, _, stable_catalog = request(
                f"{base_url}/schema-compare/catalog/{result['comparison_id']}/{side}?table=stable_records"
            )
            stable_contents = stable_catalog.decode("utf-8")
            require(status == 200 and "stable_records" in stable_contents
                    and "idx_stable_records_label" in stable_contents,
                    f"{side} 结构目录没有保留一致表及其一致索引")

        status, report_headers, report = multipart_upload(before, after, "/schema-compare/api/report", base_url)
        require(status == 200 and b"new_orders" in report and b"VARCHAR(80)" in report,
                "网页报告下载未包含结构差异")
        report_disposition = report_headers.get("Content-Disposition", "")
        require('filename="sqlite-scout-schema-report.html"' in report_disposition
                and "filename*=UTF-8''sqlite-scout-" in report_disposition,
                "网页 HTML 下载文件名未提供兼容的中文名称")
        report_path = scratch / "web-schema.html"
        report_path.write_bytes(report)
        require(report_path.read_bytes() == report and "text/html" in report_headers.get("Content-Type", ""),
                "网页 HTML 报告未能保存为文件")
        status, csv_headers, csv_bytes = multipart_upload(before, after, "/schema-compare/api/csv", base_url)
        require(status == 200, "网页 CSV 下载失败")
        csv_disposition = csv_headers.get("Content-Disposition", "")
        require('filename="sqlite-scout-schema-diff.csv"' in csv_disposition
                and "filename*=UTF-8''sqlite-scout-" in csv_disposition,
                "网页 CSV 下载文件名未提供兼容的中文名称")
        csv_path = scratch / "web-schema.csv"
        csv_path.write_bytes(csv_bytes)
        require(csv_path.read_bytes() == csv_bytes and "text/csv" in csv_headers.get("Content-Type", ""),
                "网页 CSV 未能保存为文件")
        web_csv = csv_path.read_text(encoding="utf-8-sig")
        for item in ("retired_orders", "legacy_code", "email", "idx_customers_name", "idx_customers_email", "VARCHAR(80)"):
            require(item in web_csv, f"网页 CSV 缺少结构差异：{item}")

        require(digest(before) == before_hash and digest(after) == after_hash, "结构比较修改了源数据库")
        print("通过：真实 SQLite 文件的 CLI 与网页结构比较均显示表、字段、类型和索引差异，报告及 CSV 可下载，源文件未改变。")
        return 0
    finally:
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            if log_file is not None:
                log_file.close()
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
