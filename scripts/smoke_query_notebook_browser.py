#!/usr/bin/env python3
"""用真实 Chromium 操作查询笔记页面，核对 CRUD、参数、分页、剪贴板和下载。"""

from __future__ import annotations

import csv
import hashlib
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
    ROOT,
    free_port,
    start_server,
    stop_server,
    wait_for_server,
)

QUERY_NAME = "网页分页验收"
UPDATED_NAME = "网页分页验收（已编辑）"
QUERY_SQL = (
    "WITH RECURSIVE numbers(value) AS (SELECT 1 UNION ALL "
    "SELECT value + 1 FROM numbers WHERE value < CAST(:last_number AS INTEGER)) "
    "SELECT value FROM numbers ORDER BY value"
)
UPDATED_SQL = QUERY_SQL.removesuffix("ORDER BY value") + "ORDER BY value DESC"


def visible_values(page) -> list[str]:
    return page.locator("#query-result tbody tr td").all_text_contents()


def main() -> int:
    scout = shutil.which("sqlite-scout")
    if scout is None:
        raise RuntimeError("请先安装项目，再运行查询笔记浏览器验收。")

    scratch = Path(tempfile.mkdtemp(prefix=".query-notebook-browser-", dir=ROOT))
    environment = os.environ.copy()
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "query-notebook-data")
    environment["TMPDIR"] = str(scratch)
    database = scratch / "orders.sqlite"
    log_path = scratch / "server.log"
    csv_path = scratch / "query-notebook.csv"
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
        original_hash = hashlib.sha256(database.read_bytes()).digest()
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        process, log_file = start_server(scout, database, port, environment, log_path)
        wait_for_server(process, base_url + "/query-notebook/", log_path)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            browser_version = browser.version
            context = browser.new_context(
                accept_downloads=True,
                permissions=["clipboard-read", "clipboard-write"],
            )
            page = context.new_page()
            page_errors: list[str] = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.goto(base_url + "/query-notebook/", wait_until="domcontentloaded")
            assert page.locator("h1").inner_text() == "查询笔记", "查询笔记页面未打开"

            page.locator("#query-name").fill(QUERY_NAME)
            page.locator("#query-sql").fill(QUERY_SQL)
            page.locator("#parameter-descriptions").fill("{")
            page.locator("#save-query").click()
            page.locator("#notice").filter(has_text="参数说明 JSON 格式无效。").wait_for()
            assert page.locator("#query-list .query-item").count() == 0, "无效 JSON 不应保存查询"

            page.locator("#parameter-descriptions").fill('{"last_number": "生成数量"}')
            page.locator("#save-query").click()
            page.locator("#notice").filter(has_text="查询笔记已保存。").wait_for()
            assert page.locator("#parameter-fields label").inner_text() == "生成数量（last_number）"

            page.locator("#query-name").fill(UPDATED_NAME)
            page.locator("#query-sql").fill(UPDATED_SQL)
            page.locator("#parameter-descriptions").fill('{"last_number": "生成数量（已更新）"}')
            page.locator("#save-query").click()
            page.wait_for_function(
                "document.querySelector('#parameter-fields label')?.textContent === "
                "'生成数量（已更新）（last_number）'"
            )
            assert page.locator("#parameter-fields label").inner_text() == "生成数量（已更新）（last_number）"
            page.locator(".sql-details summary").click()
            assert page.locator("#saved-sql").inner_text() == UPDATED_SQL, "展开后没有显示编辑后的 SQL"

            page.locator("#copy-query").click()
            page.locator("#notice").filter(has_text="已复制查询笔记。").wait_for()
            copy_name = UPDATED_NAME + " 副本"
            assert page.locator("#query-name").input_value() == copy_name, "复制查询没有打开副本"
            assert page.locator("#parameter-fields label").inner_text() == "生成数量（已更新）（last_number）"
            page.locator("#delete-query").click()
            page.locator("#notice").filter(has_text="查询笔记已删除。").wait_for()
            assert page.locator("#query-list .query-item").count() == 1, "删除副本后列表不正确"

            page.locator("#query-list .query-item").click()
            page.locator("#copy-sql").click()
            page.locator("#notice").filter(has_text="SQL 已复制。").wait_for()
            copied_sql = page.evaluate("navigator.clipboard.readText()")
            assert copied_sql == UPDATED_SQL, "复制 SQL 按钮写入剪贴板的内容不正确"

            page.locator("#parameter-last_number").fill("205")
            page.locator("#run-query").click()
            page.locator("#page-label").filter(has_text="第 1 / 3 页").wait_for()
            assert visible_values(page) == [str(number) for number in range(205, 105, -1)], "第一页结果不正确"
            page.locator("#next-page").click()
            page.locator("#page-label").filter(has_text="第 2 / 3 页").wait_for()
            assert visible_values(page) == [str(number) for number in range(105, 5, -1)], "第二页结果不正确"
            page.locator("#next-page").click()
            page.locator("#page-label").filter(has_text="第 3 / 3 页").wait_for()
            assert visible_values(page) == ["5", "4", "3", "2", "1"], "末页结果不正确"

            with page.expect_download(timeout=10000) as download_info:
                page.locator("#download-csv").click()
            download = download_info.value
            assert download.suggested_filename == "sqlite-scout-query-notebook.csv", "CSV 文件名不正确"
            download.save_as(csv_path)
            with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
                csv_rows = list(csv.reader(csv_file))
            assert csv_rows == [["value"], *[[str(number)] for number in range(205, 0, -1)]], "下载 CSV 内容不正确"

            stop_server(process, log_file)
            process, log_file = start_server(scout, database, port, environment, log_path)
            wait_for_server(process, base_url + "/query-notebook/", log_path)
            page.goto(base_url + "/query-notebook/", wait_until="domcontentloaded")
            saved_item = page.locator("#query-list .query-item")
            saved_item.wait_for()
            assert saved_item.inner_text().startswith(UPDATED_NAME), "重启后编辑的查询没有保留"
            assert saved_item.count() == 1, "重启后已删除的副本仍然存在"
            saved_item.click()
            assert page.locator("#parameter-fields label").inner_text() == "生成数量（已更新）（last_number）"
            page.locator("#parameter-last_number").fill("3")
            page.locator("#run-query").click()
            page.wait_for_function(
                "document.querySelector('#page-label')?.textContent === '第 1 / 1 页'"
            )
            assert visible_values(page) == ["3", "2", "1"], "重启后保留的查询无法运行"
            page.locator("#delete-query").click()
            page.locator("#notice").filter(has_text="查询笔记已删除。").wait_for()
            assert page.locator("#query-list .query-item").count() == 0, "页面删除没有清空查询列表"
            assert not page_errors, f"浏览器页面发生脚本错误：{page_errors}"
            context.close()
            browser.close()

        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "查询笔记操作修改了源数据库"
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 6
        print(
            f"通过：Chromium {browser_version} 实际操作查询创建、编辑、复制、删除和重启保留；"
            "核对中文参数标签、SQL 剪贴板、三页结果及完整 CSV；源数据库未改变。"
        )
        return 0
    finally:
        if process is not None and log_file is not None:
            stop_server(process, log_file)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
