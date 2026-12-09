#!/usr/bin/env python3
"""用 Chromium 验证客户订单查询笔记的保存、重开、参数运行和 CSV 下载。"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright
from smoke_query_notebook import (
    DEMO_SCRIPT,
    QUERY_FILE,
    QUERY_NAME,
    ROOT,
    free_port,
    start_server,
    stop_server,
    wait_for_server,
)

PARAMETER_DESCRIPTIONS = {
    "customer_id": "客户编号",
    "start_date": "起始日期",
    "end_date": "截止日期",
}
DATE_RANGE = ("2025-03-01", "2025-04-30")
EDITED_QUERY_NAME = QUERY_NAME + "（网页已编辑）"


def visible_rows(page) -> list[list[str]]:
    return page.locator("#query-result tbody tr").evaluate_all(
        "rows => rows.map(row => Array.from(row.cells, cell => cell.textContent))"
    )


def run_for_customer(page, customer_id: str, expected_order_ids: list[str]) -> None:
    page.locator("#parameter-customer_id").fill(customer_id)
    page.locator("#parameter-start_date").fill(DATE_RANGE[0])
    page.locator("#parameter-end_date").fill(DATE_RANGE[1])
    page.locator("#run-query").click()
    page.wait_for_function(
        "document.querySelector('#notice')?.textContent.startsWith('查询完成')"
    )
    rows = visible_rows(page)
    assert [row[0] for row in rows] == expected_order_ids, (
        f"客户 {customer_id} 的网页绑定参数结果不正确：{rows}"
    )


def main() -> int:
    scout = shutil.which("sqlite-scout")
    if scout is None:
        raise RuntimeError("请先安装项目，再运行查询笔记浏览器验收。")

    scratch = Path(tempfile.mkdtemp(prefix="query-notebook-browser-"))
    environment = os.environ.copy()
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "query-notebook-data")
    environment["TMPDIR"] = str(scratch)
    database = scratch / "orders.sqlite"
    log_path = scratch / "server.log"
    csv_path = scratch / "customer-orders.csv"
    process = None
    log_file = None
    try:
        subprocess.run(
            [sys.executable, str(DEMO_SCRIPT), "--output", str(database)],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        sql = QUERY_FILE.read_text(encoding="utf-8").strip()
        original_hash = hashlib.sha256(database.read_bytes()).digest()
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        process, log_file = start_server(scout, database, port, environment, log_path)
        wait_for_server(process, base_url + "/query-notebook/", log_path)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            browser_version = browser.version
            context = browser.new_context(accept_downloads=True)
            context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base_url)
            page = context.new_page()
            page_errors: list[str] = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.goto(base_url + "/query-notebook/", wait_until="domcontentloaded")
            assert page.locator("h1").inner_text() == "查询笔记", "查询笔记页面未打开"

            page.locator("#query-name").fill(QUERY_NAME)
            page.locator("#query-sql").fill(sql)
            page.locator("#parameter-descriptions").fill(
                json.dumps(PARAMETER_DESCRIPTIONS, ensure_ascii=False)
            )
            page.locator("#save-query").click()
            page.locator("#notice").filter(has_text="查询笔记已保存。").wait_for()
            assert page.locator("#parameter-fields label").count() == 3, "保存后参数输入项不完整"

            # Reopen from the saved list to exercise the page's normal retrieval path.
            original_item = page.locator("#query-list .query-item").filter(has_text=QUERY_NAME)
            original_item.click()
            page.locator("#parameter-customer_id").wait_for()

            # Edit through the form and confirm the saved query and its Chinese labels update.
            edited_sql = sql + "\n-- 浏览器编辑验证"
            edited_descriptions = {
                **PARAMETER_DESCRIPTIONS,
                "customer_id": "客户编号（网页已编辑）",
            }
            page.locator("#query-name").fill(EDITED_QUERY_NAME)
            page.locator("#query-sql").fill(edited_sql)
            page.locator("#parameter-descriptions").fill(
                json.dumps(edited_descriptions, ensure_ascii=False)
            )
            page.locator("#save-query").click()
            page.wait_for_function(
                "name => document.querySelector('#query-name').value === name",
                arg=EDITED_QUERY_NAME,
            )
            page.locator("#notice").filter(has_text="查询笔记已保存。").wait_for()
            assert page.locator("#query-list .query-item").count() == 1, "网页编辑意外增加了查询"
            assert page.locator("#query-list .query-item").inner_text().startswith(EDITED_QUERY_NAME), (
                "网页编辑后列表名称未更新"
            )
            assert "客户编号（网页已编辑）（customer_id）" in page.locator(
                "#parameter-fields label"
            ).all_inner_texts()[0], "网页编辑后参数中文说明未更新"

            # Exercise the SQL clipboard button against the persisted, edited SQL.
            page.locator("#copy-sql").click()
            page.locator("#notice").filter(has_text="SQL 已复制。").wait_for()
            copied_sql = page.evaluate("navigator.clipboard.readText()")
            assert copied_sql == edited_sql, "网页复制 SQL 没有写入当前已保存的 SQL"

            # Copy and delete through the page controls, leaving the edited original intact.
            page.locator("#copy-query").click()
            page.locator("#notice").filter(has_text="已复制查询笔记。").wait_for()
            assert page.locator("#query-list .query-item").count() == 2, "网页复制没有增加查询"
            assert page.locator("#query-name").input_value() == EDITED_QUERY_NAME + " 副本", (
                "网页复制后没有打开新副本"
            )
            assert page.locator("#query-sql").input_value() == edited_sql, "网页复制没有保留 SQL"
            assert json.loads(page.locator("#parameter-descriptions").input_value()) == edited_descriptions, (
                "网页复制没有保留参数中文说明"
            )
            page.locator("#delete-query").click()
            page.locator("#notice").filter(has_text="查询笔记已删除。").wait_for()
            assert page.locator("#query-list .query-item").count() == 1, "网页删除没有移除查询副本"
            assert page.locator("#query-name").input_value() == "", "网页删除后编辑器没有清空"
            page.locator("#query-list .query-item").filter(has_text=EDITED_QUERY_NAME).click()
            page.locator("#parameter-customer_id").wait_for()

            run_for_customer(page, "101", ["5001", "5002", "5003"])
            first_rows = visible_rows(page)
            assert first_rows[0][2] == "林晓", "客户 101 的名称不正确"

            run_for_customer(page, "102", ["5004", "5005"])
            second_rows = visible_rows(page)
            assert second_rows[0][2] == "周宁", "客户 102 的名称不正确"
            with page.expect_download(timeout=10000) as download_info:
                page.locator("#download-csv").click()
            download = download_info.value
            assert download.suggested_filename == "sqlite-scout-query-notebook.csv", "CSV 文件名不正确"
            download.save_as(csv_path)
            with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
                csv_rows = list(csv.reader(csv_file))
            assert csv_rows == [
                ["order_id", "customer_id", "customer_name", "order_date", "status", "total_amount"],
                ["5004", "102", "周宁", "2025-03-12", "待付款", "349.0"],
                ["5005", "102", "周宁", "2025-03-26", "已完成", "89.0"],
            ], "客户 102 的网页 CSV 内容不正确"

            stop_server(process, log_file)
            process, log_file = start_server(scout, database, port, environment, log_path)
            wait_for_server(process, base_url + "/query-notebook/", log_path)
            page.goto(base_url + "/query-notebook/", wait_until="domcontentloaded")
            saved_item = page.locator("#query-list .query-item")
            saved_item.wait_for()
            assert saved_item.count() == 1 and saved_item.inner_text().startswith(EDITED_QUERY_NAME), (
                "网页服务重启后查询笔记没有保留"
            )
            saved_item.click()
            run_for_customer(page, "101", ["5001", "5002", "5003"])
            assert not page_errors, f"浏览器页面发生脚本错误：{page_errors}"
            context.close()
            browser.close()

        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "查询笔记操作修改了源数据库"
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 6
        print(
            f"通过：Chromium {browser_version} 使用客户订单示例在网页保存、编辑、复制和删除查询，"
            "复制 SQL，绑定客户与日期参数运行并核对 CSV；服务重启后查询仍可运行，源数据库未改变。"
        )
        return 0
    finally:
        if process is not None and log_file is not None:
            stop_server(process, log_file)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
