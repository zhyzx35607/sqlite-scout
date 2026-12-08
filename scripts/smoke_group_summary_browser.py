#!/usr/bin/env python3
"""用真实 Chromium 浏览器验收分组汇总、排序、SQL 与 CSV 下载。"""

from __future__ import annotations

import csv
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_HEADERS = ["region", "product", "记录数", "非空计数（amount）", "合计（amount）", "平均值（amount）"]
EXPECTED_ROWS = [
    ["NULL", "NULL", "1", "1", "100", "100"],
    ["NULL", "笔记本", "2", "1", "1000", "1000"],
    ["华东", "咖啡机", "2", "1", "300", "300"],
    ["华东", "笔记本", "2", "2", "2000", "1000"],
    ["华北", "NULL", "1", "1", "50", "50"],
    ["华北", "键盘", "1", "1", "200", "200"],
    ["华南", "咖啡机", "2", "2", "1000", "500"],
    ["华南", "笔记本", "1", "1", "1500", "1500"],
]
EXPECTED_CSV_ROWS = [
    ["", "", "1", "1", "100", "100.0"],
    ["", "笔记本", "2", "1", "1000", "1000.0"],
    ["华东", "咖啡机", "2", "1", "300", "300.0"],
    ["华东", "笔记本", "2", "2", "2000", "1000.0"],
    ["华北", "", "1", "1", "50", "50.0"],
    ["华北", "键盘", "1", "1", "200", "200.0"],
    ["华南", "咖啡机", "2", "2", "1000", "500.0"],
    ["华南", "笔记本", "1", "1", "1500", "1500.0"],
]
EXPECTED_SQL = (
    'SELECT "region", "product", COUNT(*) AS "记录数", COUNT("amount") AS "非空计数（amount）", '
    'SUM("amount") AS "合计（amount）", AVG("amount") AS "平均值（amount）" '
    'FROM "orders" GROUP BY "region", "product" ORDER BY 1, 2'
)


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
            with urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待网页启动超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def visible_rows(page) -> list[list[str]]:
    return page.locator(".summary-table tbody tr").evaluate_all(
        "rows => rows.map(row => [...row.cells].map(cell => cell.innerText.trim()))"
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-browser-") as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "orders.db"
        csv_path = scratch / "summary.csv"
        log_path = scratch / "server.log"
        subprocess.run(
            [sys.executable, str(ROOT / "examples/group_summary/create_demo.py"), "--output", str(database)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        original_hash = hashlib.sha256(database.read_bytes()).digest()
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        environment = os.environ.copy()
        environment["PYTHONPATH"] = os.pathsep.join(
            item for item in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if item
        )
        with log_path.open("w", encoding="utf-8") as log_file:
            server = subprocess.Popen(
                [sys.executable, "-m", "sqlite_scout", "open", str(database),
                 "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
                cwd=ROOT,
                env=environment,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            try:
                wait_for_server(server, base_url, log_path)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(headless=True)
                    browser_version = browser.version
                    page = browser.new_page(accept_downloads=True)
                    page_errors: list[str] = []
                    page.on("pageerror", lambda error: page_errors.append(str(error)))
                    try:
                        page.goto(base_url, wait_until="domcontentloaded")
                        page.locator('.table-item[data-table="orders"]').click()
                        page.wait_for_function("document.querySelector('#table-title').textContent === 'orders'")
                        assert page.locator("#table-title").inner_text() == "orders", "没有打开订单表详情"
                        page.locator("#open-group-summary").click()
                        page.locator("#group-summary-panel").wait_for(state="visible")
                        page.locator("#summary-group-1").select_option("region")
                        page.locator("#summary-group-2").select_option("product")

                        measures = page.locator("#summary-measures .summary-measure-row")
                        measures.nth(0).locator(".summary-operation").select_option("count")
                        for index, operation in enumerate(("count_non_null", "sum", "avg"), start=1):
                            page.locator("#add-summary-measure").click()
                            row = page.locator("#summary-measures .summary-measure-row").nth(index)
                            row.locator(".summary-operation").select_option(operation)
                            row.locator(".summary-field").select_option("amount")

                        page.locator("#run-group-summary").click()
                        page.locator(".summary-table tbody tr").nth(7).wait_for()
                        headers = page.locator(".summary-table thead button").all_text_contents()
                        headers = [header.removesuffix(" ↑").removesuffix(" ↓") for header in headers]
                        rows = visible_rows(page)
                        assert headers == EXPECTED_HEADERS, f"汇总列不正确：{headers}"
                        assert rows == EXPECTED_ROWS, f"汇总结果不正确：{rows}"
                        sql = page.locator("#group-summary-sql")
                        assert sql.is_visible(), "生成汇总后没有显示 SQL"
                        assert sql.input_value() == EXPECTED_SQL, "页面 SQL 与预期不一致"

                        sort_button = page.locator('.summary-table [data-summary-sort="4"]')
                        sort_button.click()
                        ascending = visible_rows(page)
                        assert [int(row[4]) for row in ascending] == [50, 100, 200, 300, 1000, 1000, 1500, 2000], "升序排序不正确"
                        sort_button.click()
                        descending = visible_rows(page)
                        assert [int(row[4]) for row in descending] == [2000, 1500, 1000, 1000, 300, 200, 100, 50], "降序排序不正确"

                        with page.expect_download(timeout=10000) as download_info:
                            page.locator("#download-group-summary").click()
                        download = download_info.value
                        assert download.suggested_filename == "sqlite-scout-group-summary.csv", "下载文件名不正确"
                        download.save_as(csv_path)
                        with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
                            csv_rows = list(csv.reader(csv_file))
                        assert csv_rows == [EXPECTED_HEADERS] + EXPECTED_CSV_ROWS, f"下载 CSV 与汇总数据不一致：{csv_rows}"
                        assert not page_errors, f"浏览器页面发生脚本错误：{page_errors}"
                    finally:
                        browser.close()
                assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "汇总修改了源数据库"
                print(f"通过：Chromium {browser_version} 实际打开订单表，生成并核对 8 组汇总与 SQL，"
                      "验证升降序排序及完整 CSV 下载；源数据库未改变。")
                return 0
            finally:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
