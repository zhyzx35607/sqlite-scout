#!/usr/bin/env python3
"""通过真实主编辑器验证参数查询保存、历史重放及 CSV 导出。"""

from __future__ import annotations

import csv
import argparse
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
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
QUERY_NAME = "指定客户日期范围订单"
CUSTOMER_KEYWORD = "周宁' OR 1=1 --"
SQL = (
    "SELECT orders.order_id, customers.customer_name, orders.order_date, orders.total_amount "
    "FROM orders JOIN customers USING (customer_id) "
    "WHERE customers.customer_name LIKE '%' || :customer_keyword || '%' "
    "AND orders.order_date >= :start_date AND orders.order_date <= :end_date "
    "ORDER BY orders.order_date, orders.order_id"
)
PARAMETER_DESCRIPTIONS = {
    "customer_keyword": "客户名称关键词",
    "start_date": "起始日期",
    "end_date": "截止日期",
}
EXPECTED_PARAMETERS = {
    "customer_keyword": CUSTOMER_KEYWORD,
    "start_date": "2025-03-01",
    "end_date": "2025-03-31",
}
DISTRACTOR_PARAMETERS = {
    "customer_keyword": "林晓",
    "start_date": "2025-04-01",
    "end_date": "2025-04-30",
}
EXPECTED_RESULT_ROWS = [
    ["5004", CUSTOMER_KEYWORD, "2025-03-12", "349"],
    ["5005", CUSTOMER_KEYWORD, "2025-03-26", "89"],
]
EXPECTED_CSV = [
    ["order_id", "customer_name", "order_date", "total_amount"],
    ["5004", CUSTOMER_KEYWORD, "2025-03-12", "349.0"],
    ["5005", CUSTOMER_KEYWORD, "2025-03-26", "89.0"],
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
            [(101, "林晓"), (102, CUSTOMER_KEYWORD), (103, "周宁")],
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
                (5007, 103, "2025-03-22", 129.0),
            ],
        )


def start_server(database: Path, port: int, data_dir: Path, log_path: Path) -> subprocess.Popen:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    if environment.get("PYTHONPATH"):
        source_path = os.pathsep.join((source_path, environment["PYTHONPATH"]))
    environment["PYTHONPATH"] = source_path
    environment["SQLITE_SCOUT_DATA_DIR"] = str(data_dir)
    with log_path.open("a", encoding="utf-8") as log_file:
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
    request_payload = save_response.value.request.post_data_json
    assert request_payload == {
        "name": QUERY_NAME,
        "sql": SQL,
        "parameter_descriptions": PARAMETER_DESCRIPTIONS,
    }, f"保存请求中的查询定义不正确：{request_payload}"
    query = save_response.value.json().get("query", {})
    assert query.get("name") == QUERY_NAME, f"保存响应中的查询名称不正确：{query}"
    assert query.get("sql") == SQL, f"保存响应中的 SQL 不正确：{query}"
    assert query.get("parameter_names") == list(PARAMETER_DESCRIPTIONS), (
        f"保存响应中的参数列表不正确：{query}"
    )
    assert query.get("parameter_descriptions") == PARAMETER_DESCRIPTIONS, (
        f"保存响应中的参数说明不正确：{query}"
    )
    return str(query["id"])


def reopen_query(page, bookmark_id: str) -> dict[str, object]:
    page.locator("#sql-editor").fill("SELECT 1")
    page.locator("#query-bookmark-select").select_option(value=bookmark_id)
    with page.expect_response(
        lambda response: response.url.endswith(f"{BOOKMARK_API_ROOT}/{bookmark_id}")
        and response.request.method == "GET"
    ) as open_response:
        page.locator("#run-query-bookmark").click()
    assert open_response.value.status == 200, "重启后无法读取已保存查询"
    query = open_response.value.json().get("query", {})
    assert query.get("name") == QUERY_NAME, f"重启后 GET 返回的查询名称不正确：{query}"
    assert query.get("sql") == SQL, f"重启后 GET 返回的 SQL 不正确：{query}"
    assert query.get("parameter_names") == list(PARAMETER_DESCRIPTIONS), (
        f"重启后 GET 返回的参数列表不正确：{query}"
    )
    assert query.get("parameter_descriptions") == PARAMETER_DESCRIPTIONS, (
        f"重启后 GET 返回的参数说明不正确：{query}"
    )
    page.wait_for_function("sql => document.querySelector('#sql-editor').value === sql", arg=SQL)
    page.wait_for_function(
        "() => document.querySelectorAll('#query-parameter-fields [data-query-parameter]').length === 3"
    )
    assert page.locator("#query-bookmark-name").input_value() == QUERY_NAME
    for parameter, description in PARAMETER_DESCRIPTIONS.items():
        actual = page.locator(f'[data-parameter-description="{parameter}"]').input_value()
        assert actual == description, f"重开后参数 {parameter} 的说明未恢复"
    return query


def monitor_browser(page, browser_errors: list[str]) -> None:
    page.on(
        "console",
        lambda message: browser_errors.append("console.error") if message.type == "error" else None,
    )
    page.on("pageerror", lambda _error: browser_errors.append("pageerror"))
    page.on(
        "response",
        lambda response: browser_errors.append("HTTP 5xx") if response.status >= 500 else None,
    )


def verify_missing_parameter(page, base_url: str, screenshot_path: Path) -> dict[str, object]:
    page.locator('[data-query-parameter="customer_keyword"]').fill("")
    page.locator('[data-query-parameter="start_date"]').fill(EXPECTED_PARAMETERS["start_date"])
    page.locator('[data-query-parameter="end_date"]').fill(EXPECTED_PARAMETERS["end_date"])
    expected_message = "请填写查询参数：customer_keyword"
    query_requests: list[str] = []
    page.on(
        "request",
        lambda request: query_requests.append(request.url)
        if request.url.endswith("/api/query")
        else None,
    )
    page.locator("#run-query").click()
    error = page.locator("#query-error")
    error.wait_for(state="visible")
    assert error.inner_text() == expected_message, f"主编辑器缺参提示不正确：{error.inner_text()}"
    assert not query_requests, "主编辑器在缺参时仍发送了查询请求"
    page.screenshot(path=str(screenshot_path), full_page=True, mask=[page.locator(".db-note code")])

    response = page.request.post(
        base_url + "/api/query",
        data={
            "sql": SQL,
            "parameters": {
                "start_date": EXPECTED_PARAMETERS["start_date"],
                "end_date": EXPECTED_PARAMETERS["end_date"],
            },
        },
    )
    assert response.status == 400, f"缺参查询应返回 400，实际为 {response.status}"
    payload = response.json()
    assert payload.get("error") == expected_message, f"缺参 API 提示不正确：{payload}"
    return {
        "ui_blocks_execution": True,
        "api_http_status_when_parameter_is_omitted": response.status,
        "message": expected_message,
    }


def run_and_export(page, csv_path: Path, screenshot_path: Path) -> dict[str, object]:
    for parameter, value in EXPECTED_PARAMETERS.items():
        page.locator(f'[data-query-parameter="{parameter}"]').fill(value)
    with page.expect_response(
        lambda response: response.url.endswith("/api/query")
        and response.request.method == "POST"
    ) as query_response:
        page.locator("#run-query").click()
    assert query_response.value.status == 200, "主编辑器参数查询执行失败"
    request_payload = query_response.value.request.post_data_json
    assert request_payload["sql"] == SQL, f"执行请求中的 SQL 不正确：{request_payload}"
    assert request_payload["parameters"] == EXPECTED_PARAMETERS, (
        f"执行请求中的绑定参数不正确：{request_payload}"
    )
    page.wait_for_function(
        "() => document.querySelectorAll('#query-result-table tbody tr').length === 2"
    )
    rows = page.locator("#query-result-table tbody tr").evaluate_all(
        "rows => rows.map(row => Array.from(row.cells, cell => cell.textContent))"
    )
    assert rows == EXPECTED_RESULT_ROWS, f"参数查询结果不正确：{rows}"
    page.screenshot(path=str(screenshot_path), full_page=True, mask=[page.locator(".db-note code")])

    page.wait_for_function(
        "() => document.querySelectorAll('#query-history-select option').length > 1"
    )
    history_id = page.locator("#query-history-select option").nth(1).get_attribute("value")
    assert history_id, "参数查询未保存到历史"
    page.locator("#sql-editor").fill(SQL + " LIMIT 1")
    for parameter, value in DISTRACTOR_PARAMETERS.items():
        page.locator(f'[data-query-parameter="{parameter}"]').fill(value)
    with page.expect_response(
        lambda response: response.url.endswith("/api/query")
        and response.request.method == "POST"
    ) as distractor_response:
        page.locator("#run-query").click()
    assert distractor_response.value.status == 200, "历史重放前的不同参数查询执行失败"
    page.wait_for_function(
        "() => document.querySelectorAll('#query-result-table tbody tr').length === 1"
    )
    distractor_rows = page.locator("#query-result-table tbody tr").evaluate_all(
        "rows => rows.map(row => Array.from(row.cells, cell => cell.textContent))"
    )
    assert distractor_rows == [["5003", "林晓", "2025-04-02", "219"]], (
        f"历史重放前未切换到不同查询结果：{distractor_rows}"
    )
    page.wait_for_function(
        "() => document.querySelectorAll('#query-history-select option').length > 2"
    )
    page.locator("#query-history-select").select_option(value=history_id)
    with page.expect_response(
        lambda response: response.url.endswith("/api/query")
        and response.request.method == "POST"
    ) as replay_response:
        page.locator("#reopen-query").click()
    assert replay_response.value.status == 200, "历史查询无法恢复并执行"
    replay_request = replay_response.value.request.post_data_json
    assert replay_request["sql"] == SQL, f"历史重放请求未恢复原 SQL：{replay_request}"
    assert replay_request["parameters"] == EXPECTED_PARAMETERS, (
        f"历史重放请求未恢复原参数：{replay_request}"
    )
    page.wait_for_function("sql => document.querySelector('#sql-editor').value === sql", arg=SQL)
    for parameter, value in EXPECTED_PARAMETERS.items():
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
    return {
        "http_status": query_response.value.status,
        "sql": request_payload["sql"],
        "bound_parameters": request_payload["parameters"],
        "rows": rows,
        "csv_matches_expected": actual_csv == EXPECTED_CSV,
    }


def database_integrity(path: Path) -> str:
    uri = f"file:{path.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        return str(connection.execute("PRAGMA integrity_check").fetchone()[0])


def database_snapshot(path: Path) -> dict[str, object]:
    uri = f"file:{path.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        schema = [
            list(row)
            for row in connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
            )
        ]
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        business_data: dict[str, object] = {}
        for table_name in table_names:
            quoted_table = '"' + table_name.replace('"', '""') + '"'
            columns = connection.execute(f"PRAGMA table_info({quoted_table})").fetchall()
            column_names = [column[1] for column in columns]
            primary_key = [column[1] for column in sorted(columns, key=lambda row: row[5]) if column[5]]
            ordering = primary_key or ["rowid"]
            order_clause = ", ".join('"' + name.replace('"', '""') + '"' for name in ordering)
            rows = connection.execute(
                f"SELECT * FROM {quoted_table} ORDER BY {order_clause}"
            ).fetchall()
            business_data[table_name] = {
                "columns": column_names,
                "rows": [list(row) for row in rows],
            }
    return {"schema": schema, "business_data": business_data}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="真实浏览器验收保存参数查询、绑定与只读性。")
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="保留浏览器截图、CSV 和源库哈希/完整性证据 JSON；默认保留在系统 TMPDIR 的独立目录，临时源库仍会清理。",
    )
    return parser.parse_args()


def main() -> int:
    arguments = parse_args()
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright；请运行 `python3 -m pip install playwright`。") from error

    scratch = Path(
        tempfile.mkdtemp(prefix="saved-parameter-query-smoke-", dir=tempfile.gettempdir())
    ).resolve()
    artifacts = (
        arguments.artifacts_dir.resolve()
        if arguments.artifacts_dir
        else Path(tempfile.mkdtemp(prefix="saved-parameter-query-artifacts-", dir=tempfile.gettempdir()))
    )
    artifacts.mkdir(parents=True, exist_ok=True)
    database = scratch / "orders.sqlite"
    data_dir = scratch / "app-data"
    log_path = scratch / "server.log"
    csv_path = artifacts / "orders.csv"
    missing_screenshot = artifacts / "missing-parameter-error.png"
    results_screenshot = artifacts / "saved-query-results.png"
    evidence_path = artifacts / "evidence.json"
    process = None
    browser = None
    browser_errors: list[str] = []
    try:
        create_database(database)
        database_sha256_before = hashlib.sha256(database.read_bytes()).hexdigest()
        integrity_before = database_integrity(database)
        assert integrity_before == "ok", f"输入 SQLite 库初始完整性检查失败：{integrity_before}"
        database_snapshot_before = database_snapshot(database)
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        process = start_server(database, port, data_dir, log_path)
        wait_for_server(process, base_url + "/", log_path)

        with sync_playwright() as playwright:
            executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
            if not executable and not Path(playwright.chromium.executable_path).is_file():
                candidates = sorted((Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux*/chrome"))
                executable = str(candidates[-1]) if candidates else None
            try:
                browser = playwright.chromium.launch(headless=True, executable_path=executable)
            except PlaywrightError as error:
                raise RuntimeError(
                    "无法启动 Chromium；请用 PLAYWRIGHT_CHROMIUM_EXECUTABLE 指向预装浏览器，或检查 PLAYWRIGHT_BROWSERS_PATH。"
                ) from error
            page = browser.new_page(accept_downloads=True)
            monitor_browser(page, browser_errors)
            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.locator("#query-bookmark-select").wait_for()
            bookmark_id = save_query(page)
            browser.close()
            browser = None

            stop_server(process)
            process = start_server(database, port, data_dir, log_path)
            wait_for_server(process, base_url + "/", log_path)

            browser = playwright.chromium.launch(headless=True, executable_path=executable)
            page = browser.new_page(accept_downloads=True)
            monitor_browser(page, browser_errors)
            page.goto(base_url + "/", wait_until="domcontentloaded")
            page.locator("#query-bookmark-select").wait_for()
            page.wait_for_function(
                "id => Array.from(document.querySelectorAll('#query-bookmark-select option'))"
                ".some(option => option.value === id)",
                arg=bookmark_id,
            )
            reloaded_query = reopen_query(page, bookmark_id)
            missing_parameter = verify_missing_parameter(page, base_url, missing_screenshot)
            query_execution = run_and_export(page, csv_path, results_screenshot)
            browser.close()
            browser = None

        stop_server(process)
        process = None
        database_sha256_after = hashlib.sha256(database.read_bytes()).hexdigest()
        integrity_after = database_integrity(database)
        database_snapshot_after = database_snapshot(database)
        assert database_sha256_after == database_sha256_before, "参数查询或导出修改了输入 SQLite 库"
        assert integrity_after == "ok", f"输入 SQLite 库最终完整性检查失败：{integrity_after}"
        assert database_snapshot_after == database_snapshot_before, (
            "参数查询或导出修改了输入 SQLite 库结构或业务数据"
        )
        server_log = log_path.read_text(encoding="utf-8", errors="replace")
        parameter_values = [*EXPECTED_PARAMETERS.values(), *DISTRACTOR_PARAMETERS.values()]
        server_log_contains_parameter_value = any(value in server_log for value in parameter_values)
        assert not server_log_contains_parameter_value, "服务日志记录了查询参数值"
        assert not browser_errors, f"浏览器检测到错误或 HTTP 5xx：{browser_errors}"
        evidence = {
            "schema_version": 1,
            "result": "passed",
            "saved_query_reopened_after_service_restart": True,
            "parameter_binding": {
                "parameter": "customer_keyword",
                "contains_chinese_and_single_quote": True,
                "expected_order_ids": ["5004", "5005"],
                "other_customers_excluded": True,
            },
            "missing_parameter": missing_parameter,
            "saved_query": {
                "http_status": 201,
                "name": QUERY_NAME,
                "sql": SQL,
                "save_request_parameter_descriptions": PARAMETER_DESCRIPTIONS,
                "parameter_names": list(PARAMETER_DESCRIPTIONS),
                "parameter_descriptions": PARAMETER_DESCRIPTIONS,
                "reloaded_after_service_restart": {
                    "http_status": 200,
                    "name": reloaded_query["name"],
                    "sql": reloaded_query["sql"],
                    "parameter_names": reloaded_query["parameter_names"],
                    "parameter_descriptions": reloaded_query["parameter_descriptions"],
                },
            },
            "query_execution": query_execution,
            "browser_errors_or_http_5xx": browser_errors,
            "server_log_contains_parameter_value": server_log_contains_parameter_value,
            "input_database": {
                "filename": database.name,
                "location": "system TMPDIR; removed when the smoke test exits",
                "sha256_before": database_sha256_before,
                "sha256_after": database_sha256_after,
                "unchanged": database_sha256_before == database_sha256_after,
                "integrity_check_before": integrity_before,
                "integrity_check_after": integrity_after,
                "schema_before": database_snapshot_before["schema"],
                "schema_after": database_snapshot_after["schema"],
                "schema_unchanged": database_snapshot_before["schema"] == database_snapshot_after["schema"],
                "business_data_before": database_snapshot_before["business_data"],
                "business_data_after": database_snapshot_after["business_data"],
                "business_data_unchanged": (
                    database_snapshot_before["business_data"]
                    == database_snapshot_after["business_data"]
                ),
            },
            "artifacts": [
                missing_screenshot.name,
                results_screenshot.name,
                csv_path.name,
                evidence_path.name,
            ],
        }
        evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("通过：服务重启后可打开保存查询；中文引号参数安全绑定，缺参提示、历史重放和 CSV 均正确。")
        print(f"证据目录：{artifacts}")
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
