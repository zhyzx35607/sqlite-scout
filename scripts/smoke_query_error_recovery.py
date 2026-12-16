#!/usr/bin/env python3
"""用真实 Chromium 验证主编辑器的查询错误保留与恢复流程。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
SQL = (
    'SELECT "学号", "姓名", "年龄"\n'
    'FROM "学生"\n'
    'WHERE "年龄" >= :minimum_age\n'
    'ORDER BY "学号"'
)
INVALID_SQL = (
    'SELECT\n'
    '    "学号",\n'
    '    FROM "学生"\n'
    'WHERE "年龄" >= :minimum_age\n'
    'ORDER BY "学号"'
)
PARAMETERS = {"minimum_age": "20"}
EXPECTED_TABLE = (
    ["学号", "姓名", "年龄"],
    [["101", "李明", "20"], ["103", "陈宇", "22"]],
)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            'CREATE TABLE "学生" ('
            '"学号" INTEGER PRIMARY KEY, "姓名" TEXT NOT NULL, "年龄" INTEGER NOT NULL'
            ");"
        )
        connection.executemany(
            'INSERT INTO "学生" ("学号", "姓名", "年龄") VALUES (?, ?, ?)',
            [(101, "李明", 20), (102, "王芳", 18), (103, "陈宇", 22)],
        )


def database_snapshot(path: Path) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
    with sqlite3.connect(path) as connection:
        schema = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
        students = connection.execute(
            'SELECT "学号", "姓名", "年龄" FROM "学生" ORDER BY "学号"'
        ).fetchall()
    return schema, students


def wait_for_server(process: subprocess.Popen[bytes], url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页服务提前退出：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            with urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.2)
    raise RuntimeError(f"等待网页服务超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def stop_server(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def result_table(page) -> tuple[list[str], list[list[str]]]:
    return tuple(
        page.locator("#query-result-table").evaluate(
            "table => ["
            "Array.from(table.querySelectorAll('thead th'), cell => cell.textContent.trim()),"
            "Array.from(table.querySelectorAll('tbody tr'), row => "
            "Array.from(row.cells, cell => cell.textContent.trim()))"
            "]"
        )
    )


def chromium_executable(playwright) -> Path | None:
    expected = Path(playwright.chromium.executable_path)
    if expected.is_file():
        return None

    browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    browser_root = Path(browsers_path) if browsers_path else Path.home() / ".cache" / "ms-playwright"
    candidates = [
        candidate
        for directory in browser_root.glob("chromium-*")
        for candidate in (
            directory / "chrome-linux64" / "chrome",
            directory / "chrome-linux" / "chrome",
        )
        if candidate.is_file()
    ]
    return max(candidates, key=lambda candidate: candidate.parent.parent.name) if candidates else None


def submit_query(page, expected_sql: str, expected_status: int):
    with page.expect_response(
        lambda response: response.url.endswith("/api/query")
        and response.request.method == "POST"
    ) as response_info:
        page.locator("#run-query").click()
    response = response_info.value
    assert response.status == expected_status, (
        f"查询 HTTP 状态应为 {expected_status}，实际为 {response.status}: {response.text()}"
    )
    request_body = response.request.post_data_json
    assert request_body.get("sql") == expected_sql, f"提交的 SQL 不正确：{request_body}"
    assert request_body.get("parameters") == PARAMETERS, f"提交的参数未保留：{request_body}"
    return response


def verify_browser_flow(page, screenshot_path: Path) -> None:
    page.locator("#sql-editor").fill(SQL)
    page.wait_for_function(
        "() => document.querySelectorAll('#query-parameter-fields [data-query-parameter]').length === 1"
    )
    page.locator('[data-query-parameter="minimum_age"]').fill(PARAMETERS["minimum_age"])

    first_response = submit_query(page, SQL, 200)
    assert first_response.json().get("rows") == [[101, "李明", 20], [103, "陈宇", 22]], (
        f"初次查询结果不正确：{first_response.json()}"
    )
    page.wait_for_function("document.querySelector('#query-result-table') !== null")
    successful_table = result_table(page)
    assert successful_table == EXPECTED_TABLE, f"初次查询结果表不正确：{successful_table}"
    assert page.locator("#query-result-status").is_hidden(), "成功查询不应显示失败状态"

    page.locator("#sql-editor").fill(INVALID_SQL)
    page.wait_for_function(
        "() => document.querySelectorAll('#query-parameter-fields [data-query-parameter]').length === 1"
    )
    assert page.locator('[data-query-parameter="minimum_age"]').input_value() == PARAMETERS["minimum_age"], (
        "编辑 SQL 后参数值没有保留"
    )
    failure_response = submit_query(page, INVALID_SQL, 400)
    failure_payload = failure_response.json()
    assert "syntax" in str(failure_payload.get("error", "")).casefold(), (
        f"API 未报告 SQL 语法错误：{failure_payload}"
    )

    error = page.locator("#query-error")
    error.wait_for(state="visible")
    error_text = error.inner_text()
    assert "最近一次查询执行失败" in error_text and "syntax" in error_text.casefold(), error_text
    assert page.locator("#sql-editor").input_value() == INVALID_SQL, "失败后编辑器 SQL 被覆盖"
    assert page.locator('[data-query-parameter="minimum_age"]').input_value() == PARAMETERS["minimum_age"], (
        "失败后查询参数被覆盖"
    )

    failed_attempt = error.locator("details")
    assert failed_attempt.count() == 1, "错误提示没有显示失败查询详情"
    failed_values = failed_attempt.locator("pre").all_text_contents()
    assert failed_values[0] == INVALID_SQL, f"失败 SQL 详情不正确：{failed_values}"
    assert json.loads(failed_values[1]) == PARAMETERS, f"失败参数详情不正确：{failed_values}"

    location = failure_payload.get("location")
    if isinstance(location, dict):
        line, column = location.get("line"), location.get("column")
        if isinstance(line, int) and isinstance(column, int) and line > 0 and column > 0:
            assert f"后端报告第 {line} 行，第 {column} 列" in error_text, error_text
            location_button = error.locator("button")
            assert location_button.count() == 1 and location_button.is_enabled(), (
                "后端报告的位置无法定位到失败 SQL"
            )

    status = page.locator("#query-result-status")
    status.wait_for(state="visible")
    status_text = status.inner_text()
    assert "最近一次查询执行失败；下方保留的是上一次成功结果，并非本次结果。" in status_text, status_text
    previous_success = status.locator("details")
    assert previous_success.count() == 1, "失败状态没有指出上一次成功查询"
    previous_values = previous_success.locator("pre").all_text_contents()
    assert previous_values[0] == SQL, f"上次成功 SQL 未保留：{previous_values}"
    assert json.loads(previous_values[1]) == PARAMETERS, f"上次成功参数未保留：{previous_values}"
    assert result_table(page) == successful_table, "查询失败覆盖或清除了上一次成功结果"
    page.screenshot(path=str(screenshot_path), full_page=True)

    page.locator("#sql-editor").fill(SQL)
    page.wait_for_function(
        "() => document.querySelectorAll('#query-parameter-fields [data-query-parameter]').length === 1"
    )
    assert page.locator('[data-query-parameter="minimum_age"]').input_value() == PARAMETERS["minimum_age"], (
        "修正 SQL 后参数值没有保留"
    )
    recovered = submit_query(page, SQL, 200)
    assert recovered.json().get("rows") == [[101, "李明", 20], [103, "陈宇", 22]], (
        f"修正后查询结果不正确：{recovered.json()}"
    )
    page.wait_for_function(
        "() => document.querySelector('#query-error').classList.contains('hidden')"
    )
    page.wait_for_function("() => document.querySelector('#query-result-status').classList.contains('hidden')")
    assert page.locator("#query-error").is_hidden(), "查询恢复成功后仍显示错误"
    assert result_table(page) == EXPECTED_TABLE, "修正后查询没有显示预期结果"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-browser", action="store_true", help="Playwright 或 Chromium 不可用时返回失败")
    parser.add_argument("--screenshot", type=Path, help="错误恢复状态截图路径")
    args = parser.parse_args()

    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        if args.require_browser:
            raise RuntimeError("缺少 Playwright，请先运行 `python -m pip install playwright`") from error
        print("跳过：缺少 Playwright，请使用 --require-browser 将依赖缺失视为失败。")
        return 0

    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    temp_root.mkdir(parents=True, exist_ok=True)
    screenshot_path = args.screenshot or temp_root / "sqlite-scout-query-error-recovery.png"
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)

    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    environment["TMPDIR"] = str(temp_root)

    with tempfile.TemporaryDirectory(prefix="sqlite-scout-query-error-recovery-", dir=temp_root) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "students.sqlite3"
        create_database(database)
        original_database_snapshot = database_snapshot(database)
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        log_path = scratch / "server.log"
        with log_path.open("w", encoding="utf-8") as log_file:
            server = subprocess.Popen(
                [
                    sys.executable, "-m", "sqlite_scout", "open", str(database),
                    "--host", "127.0.0.1", "--port", str(port), "--no-browser",
                ],
                cwd=ROOT,
                env=environment,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
        try:
            wait_for_server(server, base_url, log_path)
            with sync_playwright() as playwright:
                try:
                    executable = chromium_executable(playwright)
                    launch_options = {"headless": True}
                    if executable is not None:
                        launch_options["executable_path"] = str(executable)
                    browser = playwright.chromium.launch(**launch_options)
                except PlaywrightError as error:
                    if args.require_browser:
                        raise RuntimeError(f"无法启动 Chromium：{error}") from error
                    print(f"跳过：Chromium 不可用（{error}）。使用 --require-browser 可将缺失环境视为失败。")
                    return 0
                try:
                    page = browser.new_page()
                    browser_errors: list[str] = []
                    server_errors: list[tuple[int, str]] = []
                    query_response_statuses: list[int] = []

                    def record_response(response) -> None:
                        if response.url.endswith("/api/query") and response.request.method == "POST":
                            query_response_statuses.append(response.status)
                        if response.status >= 500:
                            server_errors.append((response.status, response.url))

                    page.on(
                        "console",
                        lambda message: browser_errors.append(message.text)
                        if message.type == "error" else None,
                    )
                    page.on("pageerror", lambda error: browser_errors.append(str(error)))
                    page.on("response", record_response)
                    page.goto(base_url, wait_until="networkidle")
                    verify_browser_flow(page, screenshot_path)
                    assert query_response_statuses == [200, 400, 200], (
                        f"查询请求状态不符合成功、失败、修正后成功的流程：{query_response_statuses}"
                    )
                    expected_http_error_diagnostics = [
                        error for error in browser_errors
                        if error.startswith("Failed to load resource:") and "400" in error
                    ]
                    unexpected_browser_errors = [
                        error for error in browser_errors
                        if error not in expected_http_error_diagnostics
                    ]
                    assert len(expected_http_error_diagnostics) <= query_response_statuses.count(400), (
                        f"浏览器报告了超出预期失败查询数量的 HTTP 400：{expected_http_error_diagnostics}"
                    )
                    assert not unexpected_browser_errors, f"浏览器产生错误：{unexpected_browser_errors}"
                    assert not server_errors, f"网页服务返回 5xx：{server_errors}"
                    browser_version = browser.version
                finally:
                    browser.close()
        finally:
            stop_server(server)

        assert database_snapshot(database) == original_database_snapshot, (
            "查询错误恢复流程修改了 SQLite 结构或业务数据"
        )

    print(f"通过：Chromium {browser_version} 验证 SQL 语法错误保留参数与旧结果，并可修正后成功重跑。")
    print("通过：验收前后 SQLite 结构与学生业务数据完全一致。")
    print(f"错误状态截图：{screenshot_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
