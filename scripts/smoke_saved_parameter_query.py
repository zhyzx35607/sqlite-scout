#!/usr/bin/env python3
"""通过真实主编辑器验证参数查询保存、历史重放及 CSV 导出。"""

from __future__ import annotations

import csv
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
QUERY_NAME = "指定客户日期范围订单"
SQL = (
    "SELECT orders.order_id, customers.customer_name, orders.order_date, orders.total_amount "
    "FROM orders JOIN customers USING (customer_id) "
    "WHERE orders.customer_id = :customer_id "
    "AND orders.order_date >= :start_date AND orders.order_date <= :end_date "
    "ORDER BY orders.order_date, orders.order_id"
)
PARAMETER_DESCRIPTIONS = {
    "customer_id": "客户编号",
    "start_date": "起始日期",
    "end_date": "截止日期",
}
EXPECTED_RESULT_ROWS = [
    ["5004", "周宁", "2025-03-12", "349"],
    ["5005", "周宁", "2025-03-26", "89"],
]
EXPECTED_CSV = [
    ["order_id", "customer_name", "order_date", "total_amount"],
    ["5004", "周宁", "2025-03-12", "349.0"],
    ["5005", "周宁", "2025-03-26", "89.0"],
]
BOOKMARK_API_ROOT = "/query-notebook/api/query-notebook"


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, customer_name TEXT NOT NULL);"
            "CREATE TABLE orders ("
            "order_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL, "
            "order_date TEXT NOT NULL, total_amount REAL NOT NULL"
            ");"
        )
        connection.executemany(
            "INSERT INTO customers(customer_id, customer_name) VALUES (?, ?)",
            [(101, "林晓"), (102, "周宁")],
        )
        connection.executemany(
            "INSERT INTO orders(order_id, customer_id, order_date, total_amount) VALUES (?, ?, ?, ?)",
            [
                (5001, 101, "2025-03-10", 178.0),
                (5002, 101, "2025-03-18", 528.0),
                (5003, 101, "2025-04-02", 219.0),
                (5004, 102, "2025-03-12", 349.0),
                (5005, 102, "2025-03-26", 89.0),
                (5006, 102, "2025-04-02", 599.0),
            ],
        )


def start_server(database: Path, port: int, data_dir: Path, log_path: Path) -> subprocess.Popen:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    if environment.get("PYTHONPATH"):
        source_path = os.pathsep.join((source_path, environment["PYTHONPATH"]))
    environment["PYTHONPATH"] = source_path
    environment["SQLITE_SCOUT_DATA_DIR"] = str(data_dir)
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
    return process


def wait_for_server(process: subprocess.Popen, url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            details = log_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"网页服务提前退出：\n{details}")
        try:
            with urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.2)
    details = log_path.read_text(encoding="utf-8", errors="replace")
    raise RuntimeError(f"等待网页服务超时：\n{details}")


def stop_server(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def save_query(page) -> str:
    page.locator("#sql-editor").fill(SQL)
    page.wait_for_function(
        "() => document.querySelectorAll("
        "'#query-parameter-descriptions [data-parameter-description]'"
        ").length === 3"
    )
    page.locator("#query-bookmark-name").fill(QUERY_NAME)
    for parameter, description in PARAMETER_DESCRIPTIONS.items():
        page.locator(f'[data-parameter-description="{parameter}"]').fill(description)
    with page.expect_response(
        lambda response: response.url.endswith(BOOKMARK_API_ROOT)
        and response.request.method == "POST"
    ) as save_response:
        page.locator("#save-query-bookmark").click()
    assert save_response.value.status == 201, "主编辑器未能保存参数查询"
    return str(save_response.value.json()["query"]["id"])


def reopen_query(page, bookmark_id: str) -> None:
    page.locator("#sql-editor").fill("SELECT 1")
    page.locator("#query-bookmark-select").select_option(value=bookmark_id)
    with page.expect_response(
        lambda response: response.url.endswith(f"{BOOKMARK_API_ROOT}/{bookmark_id}")
        and response.request.method == "GET"
    ) as open_response:
        page.locator("#run-query-bookmark").click()
    assert open_response.value.status == 200, "重启后无法读取已保存查询"
    page.wait_for_function("sql => document.querySelector('#sql-editor').value === sql", arg=SQL)
    page.wait_for_function(
        "() => document.querySelectorAll('#query-parameter-fields [data-query-parameter]').length === 3"
    )
    assert page.locator("#query-bookmark-name").input_value() == QUERY_NAME
    for parameter, description in PARAMETER_DESCRIPTIONS.items():
        actual = page.locator(f'[data-parameter-description="{parameter}"]').input_value()
        assert actual == description, f"重开后参数 {parameter} 的说明未恢复"


def run_and_export(page, csv_path: Path) -> None:
    expected_parameters = {
        "customer_id": "102",
        "start_date": "2025-03-01",
        "end_date": "2025-03-31",
    }
    for parameter, value in expected_parameters.items():
        page.locator(f'[data-query-parameter="{parameter}"]').fill(value)
    with page.expect_response(
        lambda response: response.url.endswith("/api/query")
        and response.request.method == "POST"
    ) as query_response:
        page.locator("#run-query").click()
    assert query_response.value.status == 200, "主编辑器参数查询执行失败"
    page.wait_for_function(
        "() => document.querySelectorAll('#query-result-table tbody tr').length === 2"
    )
    rows = page.locator("#query-result-table tbody tr").evaluate_all(
        "rows => rows.map(row => Array.from(row.cells, cell => cell.textContent))"
    )
    assert rows == EXPECTED_RESULT_ROWS, f"参数查询结果不正确：{rows}"

    page.wait_for_function(
        "() => document.querySelectorAll('#query-history-select option').length > 1"
    )
    page.locator("#query-history-select").select_option(index=1)
    with page.expect_response(
        lambda response: response.url.endswith("/api/query")
        and response.request.method == "POST"
    ) as replay_response:
        page.locator("#reopen-query").click()
    assert replay_response.value.status == 200, "历史查询无法恢复并执行"
    page.wait_for_function("sql => document.querySelector('#sql-editor').value === sql", arg=SQL)
    for parameter, value in expected_parameters.items():
        actual = page.locator(f'[data-query-parameter="{parameter}"]').input_value()
        assert actual == value, f"历史查询重开后参数 {parameter} 未恢复：{actual}"
    page.wait_for_function(
        "() => document.querySelectorAll('#query-result-table tbody tr').length === 2"
    )
    replayed_rows = page.locator("#query-result-table tbody tr").evaluate_all(
        "rows => rows.map(row => Array.from(row.cells, cell => cell.textContent))"
    )
    assert replayed_rows == EXPECTED_RESULT_ROWS, f"历史查询重放结果不正确：{replayed_rows}"

    page.locator("#download-csv").click()
    page.locator("#query-export-confirm").wait_for(state="visible")
    with page.expect_download(timeout=10000) as download_info:
        page.locator("#query-export-confirm").click()
    download_info.value.save_as(csv_path)
    with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
        actual_csv = list(csv.reader(csv_file))
    assert actual_csv == EXPECTED_CSV, f"参数查询 CSV 内容不正确：{actual_csv}"


def main() -> int:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "缺少 Playwright；请运行 `python3 -m pip install playwright`，"
            "再运行 `python3 -m playwright install chromium`。"
        ) from error

    scratch = Path(tempfile.mkdtemp(prefix="saved-parameter-query-smoke-"))
    database = scratch / "orders.sqlite"
    data_dir = scratch / "app-data"
    log_path = scratch / "server.log"
    csv_path = scratch / "orders.csv"
    process = None
    browser = None
    try:
        create_database(database)
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        process = start_server(database, port, data_dir, log_path)
        wait_for_server(process, base_url + "/", log_path)

        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(headless=True)
            except PlaywrightError as error:
                raise RuntimeError(
                    "无法启动 Chromium；请运行 `python3 -m playwright install chromium`。"
                ) from error
            page = browser.new_page(accept_downloads=True)
            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.locator("#query-bookmark-select").wait_for()
            bookmark_id = save_query(page)
            browser.close()
            browser = None

            stop_server(process)
            process = start_server(database, port, data_dir, log_path)
            wait_for_server(process, base_url + "/", log_path)

            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(accept_downloads=True)
            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.locator("#query-bookmark-select").wait_for()
            page.wait_for_function(
                "id => Array.from(document.querySelectorAll('#query-bookmark-select option'))"
                ".some(option => option.value === id)",
                arg=bookmark_id,
            )
            reopen_query(page, bookmark_id)
            run_and_export(page, csv_path)
            browser.close()
            browser = None

        print("通过：参数查询经服务重启后可恢复；历史参数可重放并正确导出 CSV。")
        return 0
    finally:
        if browser is not None:
            try:
                browser.close()
            except PlaywrightError:
                pass
        stop_server(process)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
