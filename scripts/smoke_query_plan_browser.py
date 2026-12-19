#!/usr/bin/env python3
"""用真实 Chromium 操作网页，核对带参数查询的计划步骤。"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

from smoke_query_plan import (
    CREATE_INDEX,
    DEMO,
    INVALID_SQL,
    JOIN_PARAMETERS,
    JOIN_SQL,
    PARAMETERS,
    ROOT,
    SQL,
    assert_database_unchanged,
    database_snapshot,
    direct_plan,
)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def wait_for_server(process: subprocess.Popen[bytes], url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页进程提前退出：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            with urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待网页启动超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def stop_server(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def database_file_hash(database: Path) -> str:
    digest = hashlib.sha256()
    with database.open("rb") as database_file:
        for chunk in iter(lambda: database_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def assert_database_file_unchanged(database: Path, label: str, action):
    before = database_file_hash(database)
    result = action()
    after = database_file_hash(database)
    assert after == before, f"{label}前后数据库文件 SHA-256 不一致：{before} != {after}"
    print(f"{label}：{database.name}，SHA-256 前={before}，后={after}")
    return result


def verify_copy_matches_plan(page, sql: str) -> None:
    page.locator("#query-plan-view .query-plan-copy").click()
    copied = page.evaluate("navigator.clipboard.readText()")
    expected_copy = page.evaluate(
        """(sql) => {
          const plan = document.querySelector("#query-plan-view .query-plan");
          const lines = [
            "SQLite 查询计划说明",
            `SQL：${sql}`,
            `总体：${plan.querySelector(".query-plan-heading span").textContent.trim()}`,
          ];
          const scan = plan.querySelector(".plan-scan span");
          const index = plan.querySelector(".plan-index span");
          if (scan) lines.push(`全表扫描：${scan.textContent.trim()}`);
          if (index) lines.push(`使用索引：${index.textContent.trim()}`);
          lines.push("计划步骤：");
          const appendSteps = (list, depth = 0) => {
            for (const step of list?.children || []) {
              if (!step.matches("li.plan-step")) continue;
              const summary = step.querySelector(":scope > div").textContent.trim();
              const detail = step.querySelector(":scope > details.plan-raw code").textContent.trim();
              lines.push(`${"  ".repeat(depth)}- ${summary}（${detail}）`);
              appendSteps(step.querySelector(":scope > ol.query-plan-children"), depth + 1);
            }
          };
          appendSteps(plan.querySelector(".query-plan-steps"));
          return lines.join("\\n");
        }""",
        sql,
    )
    assert copied == expected_copy, f"剪贴板内容与页面计划不一致：{copied!r} != {expected_copy!r}"
    page.locator("#notice").filter(has_text="查询计划说明已复制。").wait_for()


def verify_join_plan(
    page,
    expected: list[tuple[int, int, int, str]],
    *,
    query_results: bool,
) -> None:
    page.locator("#sql-editor").fill(JOIN_SQL)
    page.locator('#query-parameter-fields [data-query-parameter="minimum_customer_id"]').fill("37")
    if query_results:
        page.locator("#run-query").click()
        page.locator("#query-result-table").wait_for()
        result = page.locator("#query-result-table").inner_text()
        assert "customer_name" in result.lower() and "客户037" in result, result
    else:
        page.locator("#show-query-plan").click()
    page.locator("#query-plan-view .query-plan").wait_for()
    actual = page.locator("#query-plan-view .plan-raw code").all_text_contents()
    expected_details = [row[3] for row in expected]
    assert actual == expected_details, f"页面步骤与 SQLite 原始计划不一致：{actual!r} != {expected_details!r}"
    rendered = page.locator("#query-plan-view").inner_text()
    assert "全表扫描 orders" in rendered, rendered
    assert "通过索引 INTEGER PRIMARY KEY 检索 customers" in rendered, rendered
    assert "连接步骤 1/2：全表扫描 orders" in rendered, rendered
    assert "连接步骤 2/2（左连接）：通过索引 INTEGER PRIMARY KEY 检索 customers" in rendered, rendered
    verify_copy_matches_plan(page, JOIN_SQL)


def verify_indexed_plan(
    page,
    expected: list[tuple[int, int, int, str]],
    query_requests: list[str],
) -> None:
    page.locator("#sql-editor").fill(SQL)
    page.locator('#query-parameter-fields [data-query-parameter="customer_id"]').fill("37")
    query_request_count = len(query_requests)
    page.locator("#show-query-plan").click()
    page.locator("#query-plan-view .query-plan").wait_for()
    actual = page.locator("#query-plan-view .plan-raw code").all_text_contents()
    expected_details = [row[3] for row in expected]
    assert actual == expected_details, f"页面步骤与 SQLite 原始计划不一致：{actual!r} != {expected_details!r}"
    rendered = page.locator("#query-plan-view").inner_text()
    assert "使用索引" in rendered and "idx_orders_customer_id" in rendered, rendered
    assert "全表扫描 orders" not in rendered, rendered
    assert len(query_requests) == query_request_count, "查看计划时意外执行了原查询"
    verify_copy_matches_plan(page, SQL)


def verify_scan_plan(
    page,
    expected: list[tuple[int, int, int, str]],
    query_requests: list[str],
) -> None:
    page.locator("#sql-editor").fill(SQL)
    page.locator('#query-parameter-fields [data-query-parameter="customer_id"]').fill("37")
    query_request_count = len(query_requests)
    page.locator("#show-query-plan").click()
    page.locator("#query-plan-view .query-plan").wait_for()
    actual = page.locator("#query-plan-view .plan-raw code").all_text_contents()
    expected_details = [row[3] for row in expected]
    assert actual == expected_details, f"页面步骤与 SQLite 原始计划不一致：{actual!r} != {expected_details!r}"
    rendered = page.locator("#query-plan-view").inner_text()
    assert "全表扫描 orders" in rendered, rendered
    assert "使用索引" not in rendered, rendered
    assert len(query_requests) == query_request_count, "查看计划时意外执行了原查询"
    verify_copy_matches_plan(page, SQL)


def verify_syntax_error(page) -> None:
    page.locator("#sql-editor").fill(INVALID_SQL)
    page.locator('#query-parameter-fields [data-query-parameter="customer_id"]').fill("37")
    page.locator("#show-query-plan").click()
    error = page.locator("#query-error")
    error.wait_for(state="visible")
    assert "syntax" in error.inner_text().lower(), error.inner_text()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-browser", action="store_true", help="Playwright 或 Chromium 不可用时返回失败")
    parser.add_argument(
        "--screenshot",
        type=Path,
        help="有索引计划截图路径（默认保存到 TMPDIR/sqlite-scout-query-plan.png）",
    )
    parser.add_argument(
        "--without-index-screenshot",
        type=Path,
        help="无索引计划截图路径（默认保存到 TMPDIR/sqlite-scout-query-plan-without-index.png）",
    )
    args = parser.parse_args()
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        if args.require_browser:
            raise RuntimeError("缺少 Playwright，请先运行 `python -m pip install playwright`") from error
        print("跳过：缺少 Playwright，请用 --require-browser 将浏览器依赖缺失视为失败。")
        return 0

    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    screenshot_path = args.screenshot or Path(
        os.environ.get("TMPDIR") or tempfile.gettempdir()
    ) / "sqlite-scout-query-plan.png"
    without_index_screenshot_path = args.without_index_screenshot or Path(
        os.environ.get("TMPDIR") or tempfile.gettempdir()
    ) / "sqlite-scout-query-plan-without-index.png"
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)
    without_index_screenshot_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="smoke-query-plan-browser-", dir=os.environ.get("TMPDIR") or None
    ) as scratch_name:
        scratch = Path(scratch_name)
        without_index_database = scratch / "orders-without-index.sqlite"
        indexed_database = scratch / "orders-indexed.sqlite"
        database = without_index_database
        subprocess.run(
            [sys.executable, str(DEMO), "--output", str(database)],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        with sqlite3.connect(database) as connection:
            connection.executescript(
                "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, customer_name TEXT NOT NULL);"
                "INSERT INTO customers SELECT DISTINCT customer_id, customer_name FROM orders;"
            )
        shutil.copyfile(database, indexed_database)
        without_index_hash = database_file_hash(without_index_database)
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
                        browser = playwright.chromium.launch(headless=True)
                    except PlaywrightError as error:
                        if args.require_browser:
                            raise RuntimeError(f"无法启动 Chromium：{error}") from error
                        print(f"跳过：Chromium 不可用（{error}）。使用 --require-browser 可将缺失环境视为失败。")
                        return 0
                    browser_version = browser.version
                    try:
                        context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
                        page = context.new_page()
                        console_errors: list[str] = []
                        page_errors: list[str] = []
                        query_requests: list[str] = []
                        client_errors: list[tuple[int, str]] = []
                        server_errors: list[tuple[int, str]] = []

                        def record_console_error(message) -> None:
                            location = message.location
                            browser_http_error = (
                                location.get("lineNumber") == 0
                                and location.get("url", "").endswith("/api/query-plan")
                            )
                            if message.type == "error" and not browser_http_error:
                                console_errors.append(message.text)

                        page.on(
                            "console",
                            record_console_error,
                        )
                        page.on("pageerror", lambda error: page_errors.append(str(error)))
                        page.on(
                            "request",
                            lambda request: query_requests.append(request.url)
                            if request.method == "POST" and request.url == base_url + "/api/query"
                            else None,
                        )
                        page.on(
                            "response",
                            lambda response: (
                                client_errors.append((response.status, response.url))
                                if 400 <= response.status < 500
                                else server_errors.append((response.status, response.url))
                                if response.status >= 500
                                else None
                            ),
                        )
                        page.goto(base_url, wait_until="networkidle")
                        scan_plan = direct_plan(database, SQL, PARAMETERS)
                        assert any(row[3] == "SCAN orders" for row in scan_plan), scan_plan
                        assert not any("USING INDEX" in row[3] for row in scan_plan), scan_plan
                        assert_database_unchanged(
                            database,
                            "网页读取无索引计划",
                            lambda: assert_database_file_unchanged(
                                database,
                                "网页读取无索引计划",
                                lambda: verify_scan_plan(page, scan_plan, query_requests),
                            ),
                        )
                        page.screenshot(path=str(without_index_screenshot_path), full_page=True)
                        print(f"网页无索引计划：{'；'.join(row[3] for row in scan_plan)}")
                        print(f"无索引截图：{without_index_screenshot_path}")

                        join_plan = direct_plan(database, JOIN_SQL, JOIN_PARAMETERS)
                        assert any(row[3] == "SCAN orders" for row in join_plan), join_plan
                        assert any(
                            row[3] == "SEARCH customers USING INTEGER PRIMARY KEY (rowid=?) LEFT-JOIN"
                            for row in join_plan
                        ), join_plan
                        assert_database_unchanged(
                            database,
                            "浏览器运行命名参数查询",
                            lambda: verify_join_plan(page, join_plan, query_results=True),
                        )
                        assert_database_unchanged(
                            database,
                            "浏览器读取无索引计划",
                            lambda: verify_join_plan(page, join_plan, query_results=False),
                        )
                        assert_database_unchanged(
                            database,
                            "浏览器报告语法错误",
                            lambda: verify_syntax_error(page),
                        )

                        stop_server(server)
                        database = indexed_database
                        port = free_port()
                        base_url = f"http://127.0.0.1:{port}"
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
                        wait_for_server(server, base_url, log_path)
                        page.goto(base_url, wait_until="networkidle")
                        assert_database_unchanged(
                            database,
                            "第二数据库建索引前查看计划",
                            lambda: assert_database_file_unchanged(
                                database,
                                "第二数据库建索引前查看计划",
                                lambda: verify_scan_plan(page, scan_plan, query_requests),
                            ),
                        )
                        data_before_index = database_snapshot(database)[1]
                        subprocess.run(
                            [sys.executable, str(CREATE_INDEX), "--database", str(database)],
                            cwd=ROOT,
                            env=environment,
                            check=True,
                            capture_output=True,
                            text=True,
                        )
                        assert database_snapshot(database)[1] == data_before_index, "显式创建索引意外修改了业务数据"
                        indexed_plan = direct_plan(database, SQL, PARAMETERS)
                        assert any("USING INDEX idx_orders_customer_id" in row[3] for row in indexed_plan), indexed_plan
                        assert_database_unchanged(
                            database,
                            "浏览器读取有索引计划",
                            lambda: assert_database_file_unchanged(
                                database,
                                "浏览器读取有索引计划",
                                lambda: verify_indexed_plan(page, indexed_plan, query_requests),
                            ),
                        )
                        page.screenshot(path=str(screenshot_path), full_page=True)
                        print(f"网页有索引计划：{'；'.join(row[3] for row in indexed_plan)}")
                        assert len(query_requests) == 1, f"计划查看意外执行查询：{query_requests}"
                        assert database_file_hash(without_index_database) == without_index_hash, "无索引数据库文件发生变化"
                        assert any(row[3] == "SCAN orders" for row in direct_plan(without_index_database))
                        assert not console_errors, console_errors
                        assert not page_errors, page_errors
                        assert len(client_errors) == 1 and client_errors[0][0] == 400, client_errors
                        assert client_errors[0][1].endswith("/api/query-plan"), client_errors
                        assert not server_errors, server_errors
                        context.close()
                    finally:
                        browser.close()
            finally:
                stop_server(server)

    print(
        f"通过：Chromium {browser_version} 实际操作查询结果页和 SQL 编辑器；"
        "两个独立数据库中同一查询的全表扫描与索引查找、运行中外部建索引、左连接及语法错误均与 SQLite 原始计划一致，"
        "查看计划未执行原查询，数据库文件哈希未变化，复制文本与页面计划逐字一致。"
    )
    print(f"截图：{without_index_screenshot_path}")
    print(f"截图：{screenshot_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
