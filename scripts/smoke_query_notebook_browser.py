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

    page.locator("#query-list .query-item").filter(has_text=QUERY_NAME).click()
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
    page.locator("#save-query").click()
    page.wait_for_function(
        "name => document.querySelector('#query-name').value === name",
        arg=EDITED_QUERY_NAME,
    )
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
    assert response_info.value.status == 200, "主编辑器的参数查询请求失败"
    wait_for_rows(page, expected_order_ids)
    return visible_rows(page)


def open_saved_query(page, bookmark_id: str, name: str = QUERY_NAME) -> None:
    page.locator("#query-bookmark-select").select_option(value=bookmark_id)
    with page.expect_response(
        lambda response: response.url.endswith(f"{BOOKMARK_API_ROOT}/{bookmark_id}")
        and response.request.method == "GET"
    ) as response_info:
        page.locator("#run-query-bookmark").click()
    assert response_info.value.status == 200, "主编辑器无法读取已保存查询"
    page.wait_for_function(
        "sql => document.querySelector('#sql-editor').value === sql",
        arg=QUERY_FILE.read_text(encoding="utf-8").strip(),
    )
    page.wait_for_function(
        "() => document.querySelectorAll('#query-parameter-fields [data-query-parameter]').length === 3"
    )
    assert_saved_query_opened(page, QUERY_FILE.read_text(encoding="utf-8").strip(), name)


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
    log_path = scratch / "server.log"
    csv_path = scratch / "customer-orders.csv"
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
        sql = QUERY_FILE.read_text(encoding="utf-8").strip()
        original_hash = hashlib.sha256(database.read_bytes()).digest()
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
            page.on("pageerror", lambda error: page_errors.append(str(error)))

            exercise_query_notebook_page(page, base_url, scratch / "notebook-customer-orders.csv")

            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.locator("#sql-editor").wait_for()
            assert page.locator("#query-bookmark-select").count() == 1, "主编辑器没有已保存查询入口"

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

            updated_name = QUERY_NAME + "（重命名验证）"
            page.locator("#query-bookmark-name").fill(updated_name)
            with page.expect_response(
                lambda response: response.url.endswith(f"{BOOKMARK_API_ROOT}/{bookmark_id}")
                and response.request.method == "PUT"
            ) as rename_response:
                page.locator("#save-query-bookmark").click()
            assert rename_response.value.status == 200, "主编辑器重命名查询失败"
            assert rename_response.value.json()["query"]["name"] == updated_name, "已保存的查询名称未更新"
            assert_saved_query_opened(page, sql, updated_name)

            # 确认收藏文件独立持久化，重启服务后仍能从主编辑器重新打开。
            stop_server(process, log_file)
            process, log_file = start_server(scout, database, port, environment, log_path)
            wait_for_server(process, base_url + "/", log_path)
            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.wait_for_function(
                "id => Array.from(document.querySelectorAll('#query-bookmark-select option'))"
                ".some(option => option.value === id)",
                arg=bookmark_id,
            )
            open_saved_query(page, bookmark_id, updated_name)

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
            with page.expect_download(timeout=10000) as download_info:
                page.locator("#download-csv").click()
            download = download_info.value
            assert download.suggested_filename == "sqlite-scout-query.csv", "CSV 文件名不正确"
            download.save_as(csv_path)
            with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
                csv_rows = list(csv.reader(csv_file))
            assert csv_rows == [
                ["order_id", "customer_id", "customer_name", "order_date", "status", "total_amount"],
                ["5005", "102", "周宁", "2025-03-26", "已完成", "89.0"],
            ], "第二组参数的网页 CSV 内容不正确"

            # 新建一次性副本后删除，验证删除入口不会影响用于执行的原查询。
            page.locator("#new-query-bookmark").click()
            temporary_name = "临时查询删除验证"
            page.locator("#query-bookmark-name").fill(temporary_name)
            with page.expect_response(
                lambda response: response.url.endswith(BOOKMARK_API_ROOT)
                and response.request.method == "POST"
            ) as temporary_save_response:
                page.locator("#save-query-bookmark").click()
            assert temporary_save_response.value.status == 201, "主编辑器无法创建待删除查询"
            temporary_id = temporary_save_response.value.json()["query"]["id"]
            with page.expect_response(
                lambda response: response.url.endswith(f"{BOOKMARK_API_ROOT}/{temporary_id}")
                and response.request.method == "DELETE"
            ) as delete_response:
                page.locator("#delete-query-bookmark").click()
            assert delete_response.value.status == 200, "主编辑器删除查询失败"
            assert page.locator(f'#query-bookmark-select option[value="{temporary_id}"]').count() == 0, (
                "删除后查询仍显示在主编辑器列表中"
            )
            assert not page_errors, f"浏览器页面发生脚本错误：{page_errors}"
            context.close()
            browser.close()

        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "查询操作修改了源数据库"
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 6
        print(
            f"通过：Chromium {browser_version} 覆盖查询笔记和主 SQL 编辑器保存、编辑、复制、删除、"
            "重开及重启恢复，使用两组客户和日期参数取得不同结果并核对 CSV；源数据库未改变。"
        )
        return 0
    finally:
        if process is not None and log_file is not None:
            stop_server(process, log_file)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
