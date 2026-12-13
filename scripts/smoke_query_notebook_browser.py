#!/usr/bin/env python3
"""用 Chromium 检查主 SQL 编辑器中的参数查询保存、执行与 CSV 导出。"""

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
from urllib.parse import urlsplit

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
BOOKMARK_API_ROOT = "/query-notebook/api/query-notebook"
LEGACY_SMOKE = ROOT / "scripts/smoke_query_notebook.py"
CUSTOMER_LIST_NAME = "客户名单"
CUSTOMER_LIST_SQL = "SELECT customer_id, customer_name FROM customers ORDER BY customer_id"


def visible_rows(page) -> list[list[str]]:
    return page.locator("#query-result-table tbody tr").evaluate_all(
        "rows => rows.map(row => Array.from(row.cells, cell => cell.textContent))"
    )


def visible_notebook_rows(page) -> list[list[str]]:
    return page.locator("#query-result tbody tr").evaluate_all(
        "rows => rows.map(row => Array.from(row.cells, cell => cell.textContent))"
    )


def run_notebook_for_customer(page, customer_id: str, expected_order_ids: list[str]) -> None:
    page.locator("#parameter-customer_id").fill(customer_id)
    page.locator("#parameter-start_date").fill(DATE_RANGE[0])
    page.locator("#parameter-end_date").fill(DATE_RANGE[1])
    page.locator("#run-query").click()
    page.wait_for_function(
        "document.querySelector('#notice')?.textContent.startsWith('查询完成')"
    )
    rows = visible_notebook_rows(page)
    assert [row[0] for row in rows] == expected_order_ids, (
        f"查询笔记中客户 {customer_id} 的参数结果不正确：{rows}"
    )


def exercise_query_notebook_page(page, base_url: str, csv_path: Path) -> None:
    """保留独立查询笔记页面原有的浏览器交互覆盖。"""
    sql = QUERY_FILE.read_text(encoding="utf-8").strip()
    page.goto(base_url + "/query-notebook/", wait_until="domcontentloaded")
    assert page.locator("h1").inner_text() == "查询笔记", "查询笔记页面未打开"

    page.locator("#query-name").fill(QUERY_NAME)
    page.locator("#query-sql").fill(sql)
    page.locator("#parameter-descriptions").fill(
        json.dumps(PARAMETER_DESCRIPTIONS, ensure_ascii=False)
    )
    page.locator("#save-query").click()
    page.locator("#notice").filter(has_text="查询笔记已保存。").wait_for()
    assert page.locator("#parameter-fields label").count() == 3, "查询笔记参数输入项不完整"

    page.locator("#query-name").fill("等待重新打开")
    page.locator("#query-list .query-item").filter(has_text=QUERY_NAME).click()
    page.wait_for_function(
        "name => document.querySelector('#query-name').value === name",
        arg=QUERY_NAME,
    )
    page.locator("#parameter-customer_id").wait_for()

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
    assert page.locator("#query-name").input_value() == EDITED_QUERY_NAME, (
        "查询笔记重命名前的名称输入不正确"
    )
    with page.expect_response(
        lambda response: urlsplit(response.url).path.startswith(BOOKMARK_API_ROOT + "/")
        and response.request.method == "PUT"
    ) as edit_response:
        page.locator("#save-query").click()
    assert edit_response.value.status == 200, "查询笔记重命名请求失败"
    page.locator("#notice").filter(has_text="查询笔记已保存。").wait_for()
    assert page.locator("#query-list .query-item").count() == 1, "编辑查询意外增加了记录"
    assert page.locator("#query-list .query-item").inner_text().startswith(EDITED_QUERY_NAME), (
        "查询笔记编辑后列表名称未更新"
    )
    assert "客户编号（网页已编辑）（customer_id）" in page.locator(
        "#parameter-fields label"
    ).all_inner_texts()[0], "查询笔记编辑后参数中文说明未更新"

    page.locator("#copy-sql").click()
    page.locator("#notice").filter(has_text="SQL 已复制。").wait_for()
    assert page.evaluate("navigator.clipboard.readText()") == edited_sql, "复制 SQL 内容不正确"

    page.locator("#copy-query").click()
    page.locator("#notice").filter(has_text="已复制查询笔记。").wait_for()
    assert page.locator("#query-list .query-item").count() == 2, "复制查询没有增加记录"
    assert page.locator("#query-name").input_value() == EDITED_QUERY_NAME + " 副本", (
        "复制查询后没有打开新副本"
    )
    assert page.locator("#query-sql").input_value() == edited_sql, "复制查询没有保留 SQL"
    assert json.loads(page.locator("#parameter-descriptions").input_value()) == edited_descriptions, (
        "复制查询没有保留参数说明"
    )
    page.locator("#delete-query").click()
    page.locator("#notice").filter(has_text="查询笔记已删除。").wait_for()
    assert page.locator("#query-list .query-item").count() == 1, "删除没有移除查询副本"
    assert page.locator("#query-name").input_value() == "", "删除后编辑器没有清空"
    page.locator("#query-list .query-item").filter(has_text=EDITED_QUERY_NAME).click()
    page.locator("#parameter-customer_id").wait_for()

    run_notebook_for_customer(page, "101", ["5001", "5002", "5003"])
    assert visible_notebook_rows(page)[0][2] == "林晓", "查询笔记中客户 101 的名称不正确"
    run_notebook_for_customer(page, "102", ["5004", "5005"])
    assert visible_notebook_rows(page)[0][2] == "周宁", "查询笔记中客户 102 的名称不正确"

    with page.expect_download(timeout=10000) as download_info:
        page.locator("#download-csv").click()
    download = download_info.value
    assert download.suggested_filename == "sqlite-scout-query-notebook.csv", "查询笔记 CSV 文件名不正确"
    download.save_as(csv_path)
    with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
        csv_rows = list(csv.reader(csv_file))
    assert csv_rows == [
        ["order_id", "customer_id", "customer_name", "order_date", "status", "total_amount"],
        ["5004", "102", "周宁", "2025-03-12", "待付款", "349.0"],
        ["5005", "102", "周宁", "2025-03-26", "已完成", "89.0"],
    ], "查询笔记 CSV 内容不正确"


def wait_for_rows(page, expected_order_ids: list[str]) -> None:
    page.wait_for_function(
        "expected => {"
        "const rows = document.querySelectorAll('#query-result-table tbody tr');"
        "return Array.from(rows, row => row.cells[0]?.textContent)"
        ".join(',') === expected.join(',');"
        "}",
        arg=expected_order_ids,
    )
    rows = visible_rows(page)
    assert [row[0] for row in rows] == expected_order_ids, f"参数查询结果不正确：{rows}"


def fill_parameter_descriptions(page) -> None:
    for name, description in PARAMETER_DESCRIPTIONS.items():
        page.locator(f'[data-parameter-description="{name}"]').fill(description)


def watch_browser_errors(
    page,
    page_errors: list[str],
    console_errors: list[str],
    http_errors: list[str],
) -> None:
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.on(
        "console",
        lambda message: console_errors.append(message.text) if message.type == "error" else None,
    )
    page.on(
        "response",
        lambda response: http_errors.append(f"HTTP {response.status}: {response.url}")
        if response.status >= 500
        else None,
    )


def assert_saved_query_opened(page, sql: str, name: str = QUERY_NAME) -> None:
    assert page.locator("#query-bookmark-name").input_value() == name, "重新打开后查询名称不正确"
    assert page.locator("#sql-editor").input_value() == sql, "重新打开后 SQL 没有保留"
    for name, description in PARAMETER_DESCRIPTIONS.items():
        value = page.locator(f'[data-parameter-description="{name}"]').input_value()
        assert value == description, f"重新打开后参数 {name} 的说明没有保留"


def run_for_customer(
    page,
    customer_id: str,
    start_date: str,
    end_date: str,
    expected_order_ids: list[str],
) -> list[list[str]]:
    values = {
        "customer_id": customer_id,
        "start_date": start_date,
        "end_date": end_date,
    }
    for name, value in values.items():
        page.locator(f'[data-query-parameter="{name}"]').fill(value)
    with page.expect_response(
        lambda response: response.url.endswith("/api/query")
        and response.request.method == "POST"
    ) as response_info:
        page.locator("#run-query").click()
    assert response_info.value.status == 200, (
        f"主编辑器的参数查询请求失败：HTTP {response_info.value.status}，"
        f"{response_info.value.text()}"
    )
    wait_for_rows(page, expected_order_ids)
    return visible_rows(page)


def open_saved_query(
    page,
    bookmark_id: str,
    name: str = QUERY_NAME,
    sql: str | None = None,
) -> None:
    expected_sql = sql or QUERY_FILE.read_text(encoding="utf-8").strip()
    page.locator("#sql-editor").fill("SELECT 1;")
    page.locator("#query-bookmark-select").select_option(value=bookmark_id)
    with page.expect_response(
        lambda response: response.url.endswith(f"{BOOKMARK_API_ROOT}/{bookmark_id}")
        and response.request.method == "GET"
    ) as response_info:
        page.locator("#run-query-bookmark").click()
    assert response_info.value.status == 200, "主编辑器无法读取已保存查询"
    page.wait_for_function(
        "sql => document.querySelector('#sql-editor').value === sql",
        arg=expected_sql,
    )
    page.wait_for_function(
        "() => document.querySelectorAll('#query-parameter-fields [data-query-parameter]').length === 3"
    )
    assert_saved_query_opened(page, expected_sql, name)


def run_existing_query_notebook_smoke() -> None:
    result = subprocess.run(
        [sys.executable, str(LEGACY_SMOKE)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise AssertionError(
            "现有查询笔记页面和 CLI 冒烟失败：\n"
            + result.stdout
            + result.stderr
        )
    print(result.stdout.strip())


def main() -> int:
    scout = shutil.which("sqlite-scout")
    if scout is None:
        raise RuntimeError("请先安装项目，再运行主编辑器参数查询浏览器烟测。")

    scratch = Path(tempfile.mkdtemp(prefix="saved-parameter-query-browser-"))
    environment = os.environ.copy()
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "query-data")
    environment["TMPDIR"] = str(scratch)
    database = scratch / "orders.sqlite"
    alternate_database = scratch / "alternate-customers.sqlite"
    log_path = scratch / "server.log"
    csv_path = scratch / "customer-orders.csv"
    paged_csv_path = scratch / "paged-customer-orders.csv"
    process = None
    log_file = None
    try:
        run_existing_query_notebook_smoke()
        subprocess.run(
            [sys.executable, str(DEMO_SCRIPT), "--output", str(database)],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        # Seed one customer with enough matching rows to exercise the main editor's 50-row pager.
        with sqlite3.connect(database) as connection:
            connection.executemany(
                "INSERT INTO orders(order_id, customer_id, order_date, status, total_amount) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (6001 + index, 103, "2025-03-15", "已完成", float(index + 1))
                    for index in range(55)
                ],
            )
        with sqlite3.connect(alternate_database) as connection:
            connection.execute(
                "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, customer_name TEXT NOT NULL)"
            )
            connection.executemany(
                "INSERT INTO customers(customer_id, customer_name) VALUES (?, ?)",
                [(901, "测试数据库甲"), (902, "测试数据库乙")],
            )
        sql = QUERY_FILE.read_text(encoding="utf-8").strip()
        original_hash = hashlib.sha256(database.read_bytes()).digest()
        alternate_hash = hashlib.sha256(alternate_database.read_bytes()).digest()
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        process, log_file = start_server(scout, database, port, environment, log_path)
        wait_for_server(process, base_url + "/", log_path)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            browser_version = browser.version
            context = browser.new_context(accept_downloads=True)
            context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base_url)
            page = context.new_page()
            page_errors: list[str] = []
            console_errors: list[str] = []
            http_errors: list[str] = []
            watch_browser_errors(page, page_errors, console_errors, http_errors)

            exercise_query_notebook_page(page, base_url, scratch / "notebook-customer-orders.csv")

            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.locator("#sql-editor").wait_for()
            assert page.locator("#query-bookmark-select").count() == 1, "主编辑器没有已保存查询入口"

            empty_query_requests: list[str] = []
            page.on(
                "request",
                lambda request: empty_query_requests.append(request.url)
                if urlsplit(request.url).path == "/api/query"
                else None,
            )
            page.locator("#sql-editor").fill("")
            page.locator("#run-query").click()
            page.wait_for_function(
                "document.querySelector('#notice')?.textContent === '请输入 SQL 查询。'"
            )
            assert not empty_query_requests, "空查询不应发送到 SQLite 查询接口"

            page.locator("#sql-editor").fill(sql)
            page.wait_for_function(
                "() => document.querySelectorAll('#query-parameter-descriptions [data-parameter-description]').length === 3"
            )
            page.locator("#query-bookmark-name").fill(QUERY_NAME)
            fill_parameter_descriptions(page)
            with page.expect_response(
                lambda response: response.url.endswith(BOOKMARK_API_ROOT)
                and response.request.method == "POST"
            ) as save_response:
                page.locator("#save-query-bookmark").click()
            assert save_response.value.status == 201, "主编辑器没有保存查询"
            bookmark_id = save_response.value.json()["query"]["id"]

            # 新建动作清除当前选择，再从保存列表走真实的重新打开入口。
            page.locator("#new-query-bookmark").click()
            open_saved_query(page, bookmark_id)

            modified_sql = sql + "\n-- 修改后保存验证"
            page.locator("#sql-editor").fill(modified_sql)
            assert page.locator("#save-query-bookmark").inner_text() == "保存更改", (
                "打开已保存查询后没有显示更新操作"
            )
            with page.expect_response(
                lambda response: response.url.endswith(f"{BOOKMARK_API_ROOT}/{bookmark_id}")
                and response.request.method == "PUT"
            ) as update_response:
                page.locator("#save-query-bookmark").click()
            assert update_response.value.status == 200, "主编辑器保存修改后的 SQL 失败"
            assert update_response.value.json()["query"]["sql"] == modified_sql, (
                "修改后的 SQL 没有持久化"
            )
            assert_saved_query_opened(page, modified_sql)

            updated_name = QUERY_NAME + "（重命名验证）"
            page.locator("#query-bookmark-name").fill(updated_name)
            with page.expect_response(
                lambda response: response.url.endswith(f"{BOOKMARK_API_ROOT}/{bookmark_id}")
                and response.request.method == "PUT"
            ) as rename_response:
                page.locator("#save-query-bookmark").click()
            assert rename_response.value.status == 200, "主编辑器重命名查询失败"
            assert rename_response.value.json()["query"]["name"] == updated_name, "已保存的查询名称未更新"
            assert_saved_query_opened(page, modified_sql, updated_name)

            page.locator("#new-query-bookmark").click()
            page.locator("#query-bookmark-name").fill(CUSTOMER_LIST_NAME + "草稿")
            page.locator("#sql-editor").fill(CUSTOMER_LIST_SQL)
            with page.expect_response(
                lambda response: response.url.endswith(BOOKMARK_API_ROOT)
                and response.request.method == "POST"
            ) as customer_save_response:
                page.locator("#save-query-bookmark").click()
            assert customer_save_response.value.status == 201, "主编辑器没有保存客户名单查询"
            customer_bookmark_id = customer_save_response.value.json()["query"]["id"]
            edited_customer_sql = (
                "SELECT customer_id, customer_name FROM customers "
                "WHERE customer_id > 0 ORDER BY customer_id"
            )
            page.locator("#sql-editor").fill(edited_customer_sql)
            with page.expect_response(
                lambda response: response.url.endswith(
                    f"{BOOKMARK_API_ROOT}/{customer_bookmark_id}"
                )
                and response.request.method == "PUT"
            ) as customer_update_response:
                page.locator("#save-query-bookmark").click()
            assert customer_update_response.value.status == 200, "修改后的客户名单查询保存失败"
            assert customer_update_response.value.json()["query"]["sql"] == edited_customer_sql, (
                "修改后的客户名单 SQL 没有持久化"
            )
            page.locator("#query-bookmark-name").fill(CUSTOMER_LIST_NAME)
            with page.expect_response(
                lambda response: response.url.endswith(
                    f"{BOOKMARK_API_ROOT}/{customer_bookmark_id}"
                )
                and response.request.method == "PUT"
            ) as customer_rename_response:
                page.locator("#save-query-bookmark").click()
            assert customer_rename_response.value.status == 200, "客户名单查询重命名失败"
            assert customer_rename_response.value.json()["query"]["name"] == CUSTOMER_LIST_NAME, (
                "客户名单查询的重命名没有持久化"
            )

            # 确认收藏文件独立持久化，重启服务后仍能从主编辑器重新打开。
            context.close()
            browser.close()
            stop_server(process, log_file)
            process, log_file = start_server(scout, database, port, environment, log_path)
            wait_for_server(process, base_url + "/", log_path)
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(accept_downloads=True)
            context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base_url)
            page = context.new_page()
            watch_browser_errors(page, page_errors, console_errors, http_errors)
            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.wait_for_function(
                "id => Array.from(document.querySelectorAll('#query-bookmark-select option'))"
                ".some(option => option.value === id)",
                arg=bookmark_id,
            )
            page.locator("#query-bookmark-select").select_option(value=customer_bookmark_id)
            with page.expect_response(
                lambda response: response.url.endswith("/api/query")
                and response.request.method == "POST"
            ) as restored_run_response:
                page.locator("#run-query-bookmark-current").click()
            assert restored_run_response.value.status == 200, "重启后无法一键运行已保存客户名单"
            wait_for_rows(page, ["101", "102", "103"])
            assert visible_rows(page) == [["101", "林晓"], ["102", "周宁"], ["103", "陈默"]], (
                "重启后已保存查询的真实 SQLite 结果不正确"
            )
            open_saved_query(page, bookmark_id, updated_name, modified_sql)

            # The original query notebook page still reads the same saved data after restart.
            page.goto(base_url + "/query-notebook/", wait_until="domcontentloaded")
            saved_items = page.locator("#query-list .query-item")
            saved_items.first.wait_for()
            assert saved_items.count() == 2, "重启后查询笔记页面的两条保存记录没有保留"
            legacy_item = saved_items.filter(has_text=EDITED_QUERY_NAME)
            assert legacy_item.count() == 1, "重启后查询笔记页面没有保留编辑后的旧入口查询"
            legacy_item.click()
            page.locator("#parameter-customer_id").wait_for()
            run_notebook_for_customer(page, "101", ["5001", "5002", "5003"])
            assert visible_notebook_rows(page)[0][2] == "林晓", "重启后查询笔记无法运行保存的查询"

            # Return to the main editor and exercise the saved parameter query after restart.
            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.locator("#query-bookmark-select").wait_for()
            open_saved_query(page, bookmark_id, updated_name)

            first_rows = run_for_customer(
                page, "101", "2025-03-01", "2025-03-31", ["5001", "5002"]
            )
            assert first_rows[0][2] == "林晓", "客户 101 的名称不正确"

            second_rows = run_for_customer(
                page, "102", "2025-03-20", "2025-04-30", ["5005"]
            )
            assert second_rows[0][2] == "周宁", "客户 102 的名称不正确"
            page.locator("#download-csv").click()
            page.locator("#query-export-confirm").wait_for(state="visible")
            with page.expect_download(timeout=10000) as download_info:
                page.locator("#query-export-confirm").click()
            download = download_info.value
            assert download.suggested_filename == "query.csv", "CSV 文件名不正确"
            download.save_as(csv_path)
            with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
                csv_rows = list(csv.reader(csv_file))
            assert csv_rows == [
                ["order_id", "customer_id", "customer_name", "order_date", "status", "total_amount"],
                ["5005", "102", "周宁", "2025-03-26", "已完成", "89.0"],
            ], "第二组参数的网页 CSV 内容不正确"

            first_page_ids = [str(order_id) for order_id in range(6001, 6051)]
            page_one_rows = run_for_customer(
                page, "103", "2025-03-01", "2025-04-30", first_page_ids
            )
            assert len(page_one_rows) == 50 and page_one_rows[0][2] == "陈默", (
                "主编辑器第一页没有显示 50 条客户 103 订单"
            )
            assert page.locator("#query-page-label").inner_text() == "第 1 页，还有更多结果", (
                "主编辑器没有显示下一页状态"
            )
            assert page.locator("#query-prev-page").is_disabled(), "第一页的上一页按钮应禁用"
            assert page.locator("#query-next-page").is_enabled(), "第一页的下一页按钮应可用"
            with page.expect_response(
                lambda response: response.url.endswith("/api/query")
                and response.request.method == "POST"
            ) as next_page_response:
                page.locator("#query-next-page").click()
            assert next_page_response.value.status == 200, "主编辑器翻到第二页失败"
            assert next_page_response.value.json()["page"] == 2, "翻页请求没有执行第二页"
            last_page_ids = [str(order_id) for order_id in range(6051, 6056)] + ["5006"]
            wait_for_rows(page, last_page_ids)
            assert page.locator("#query-page-label").inner_text() == "第 2 页，已到末页", (
                "主编辑器第二页状态不正确"
            )
            assert page.locator("#query-prev-page").is_enabled(), "第二页的上一页按钮应可用"
            assert page.locator("#query-next-page").is_disabled(), "末页的下一页按钮应禁用"
            page.locator("#download-csv").click()
            page.locator("#query-export-confirm").wait_for(state="visible")
            with page.expect_download(timeout=10000) as paged_download_info:
                page.locator("#query-export-confirm").click()
            paged_download = paged_download_info.value
            assert paged_download.suggested_filename == "query.csv", (
                "分页查询 CSV 文件名不正确"
            )
            paged_download.save_as(paged_csv_path)
            with paged_csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
                paged_csv_rows = list(csv.reader(csv_file))
            assert paged_csv_rows[0] == [
                "order_id", "customer_id", "customer_name", "order_date", "status", "total_amount"
            ], "分页查询 CSV 表头不正确"
            assert [row[0] for row in paged_csv_rows[1:]] == [
                str(order_id) for order_id in range(6001, 6056)
            ] + ["5006"], "分页查询导出的 CSV 没有包含完整的 56 条结果"
            assert all(row[1] == "103" and row[2] == "陈默" for row in paged_csv_rows[1:]), (
                "分页查询 CSV 参数结果不正确"
            )

            context.close()
            browser.close()
            stop_server(process, log_file)
            process, log_file = start_server(scout, alternate_database, port, environment, log_path)
            wait_for_server(process, base_url + "/", log_path)
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            watch_browser_errors(page, page_errors, console_errors, http_errors)
            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.locator("#query-bookmark-select").wait_for()
            page.locator("#query-bookmark-select").select_option(value=customer_bookmark_id)
            source_message = page.locator("#query-bookmark-source-message").inner_text()
            assert str(database) in source_message and str(alternate_database) in source_message, (
                "切换数据库后没有提示已保存来源和当前数据库"
            )
            assert "不会切换数据库" in source_message, "跨库提示没有说明数据库不会自动切换"
            with page.expect_response(
                lambda response: response.url.endswith("/api/query")
                and response.request.method == "POST"
            ) as alternate_run_response:
                page.locator("#run-query-bookmark-current").click()
            assert alternate_run_response.value.status == 200, "跨库提示后未能在当前数据库运行查询"
            wait_for_rows(page, ["901", "902"])
            assert visible_rows(page) == [
                ["901", "测试数据库甲"],
                ["902", "测试数据库乙"],
            ], "跨库运行没有返回当前 SQLite 数据库的真实结果"

            # Delete both queries, checking the intermediate and final empty-list states.
            with page.expect_response(
                lambda response: response.url.endswith(
                    f"{BOOKMARK_API_ROOT}/{customer_bookmark_id}"
                )
                and response.request.method == "DELETE"
            ) as delete_response:
                page.locator("#delete-query-bookmark").click()
            assert delete_response.value.status == 200, "主编辑器删除客户名单查询失败"
            page.wait_for_function(
                "id => !Array.from(document.querySelectorAll('#query-bookmark-select option'))"
                ".some(option => option.value === id)",
                arg=customer_bookmark_id,
            )
            assert page.locator("#query-bookmark-select").input_value() == "", (
                "删除后查询列表没有清空选择"
            )
            assert page.locator("#query-bookmark-select option").count() == 2, (
                "删除后查询列表没有仅保留剩余查询和占位项"
            )
            assert page.locator("#run-query-bookmark").is_disabled(), "删除后打开查询按钮应禁用"
            assert page.locator("#delete-query-bookmark").is_disabled(), "删除后删除按钮应禁用"
            assert page.locator("#query-bookmark-source-warning").is_hidden(), (
                "删除后仍显示已删除查询的数据库来源提示"
            )
            page.locator("#query-bookmark-select").select_option(value=bookmark_id)
            with page.expect_response(
                lambda response: response.url.endswith(f"{BOOKMARK_API_ROOT}/{bookmark_id}")
                and response.request.method == "DELETE"
            ) as final_delete_response:
                page.locator("#delete-query-bookmark").click()
            assert final_delete_response.value.status == 200, "主编辑器删除最后一条查询失败"
            page.wait_for_function(
                "() => document.querySelector('#query-bookmark-select')?.options.length === 1"
            )
            assert page.locator("#query-bookmark-select option").inner_text() == "暂无已保存的查询", (
                "删除最后一条查询后列表占位状态不正确"
            )
            assert page.locator("#query-bookmark-select").input_value() == "", (
                "删除最后一条查询后列表仍有选中项"
            )
            assert page.locator("#run-query-bookmark").is_disabled(), "空列表时打开查询按钮应禁用"
            assert page.locator("#delete-query-bookmark").is_disabled(), "空列表时删除按钮应禁用"
            assert page.locator("#save-query-bookmark").inner_text() == "保存查询", (
                "清空选择后保存按钮没有恢复新建状态"
            )
            context.close()
            browser.close()
            stop_server(process, log_file)
            process, log_file = start_server(scout, database, port, environment, log_path)
            wait_for_server(process, base_url + "/", log_path)
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            watch_browser_errors(page, page_errors, console_errors, http_errors)
            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => document.querySelector('#query-bookmark-select')?.options.length === 1"
            )
            assert page.locator("#query-bookmark-select option").inner_text() == "暂无已保存的查询", (
                "重启后空查询列表占位状态不正确"
            )
            for deleted_id in (bookmark_id, customer_bookmark_id):
                assert page.locator(f'#query-bookmark-select option[value="{deleted_id}"]').count() == 0, (
                    "重启后已删除的查询仍显示在主编辑器列表中"
                )
                assert page.request.get(
                    f"{base_url}{BOOKMARK_API_ROOT}/{deleted_id}"
                ).status == 404, "重启后已删除的查询仍可重新打开"
            assert not page_errors, f"浏览器页面发生脚本错误：{page_errors}"
            assert not console_errors, f"浏览器控制台发生错误：{console_errors}"
            assert not http_errors, f"浏览器请求返回 HTTP 5xx：{http_errors}"
            context.close()
            browser.close()

        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "查询操作修改了源数据库"
        assert hashlib.sha256(alternate_database.read_bytes()).digest() == alternate_hash, (
            "跨库查询操作修改了当前数据库"
        )
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 61
        with sqlite3.connect(f"file:{alternate_database}?mode=ro", uri=True) as connection:
            assert connection.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 2
        print(
            f"通过：Chromium {browser_version} 覆盖空查询、修改保存、重命名、重启后一键运行、"
            "跨库提示与当前库结果、删除后空列表，以及参数查询分页和 CSV；两份 SQLite 文件均未改变。"
        )
        return 0
    finally:
        if process is not None and log_file is not None:
            stop_server(process, log_file)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
