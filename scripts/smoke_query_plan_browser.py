#!/usr/bin/env python3
"""用真实 Chromium 操作网页，核对带参数查询的计划步骤。"""

from __future__ import annotations

import argparse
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


def verify_indexed_plan(page, expected: list[tuple[int, int, int, str]]) -> None:
    page.locator("#sql-editor").fill(SQL)
    page.locator('#query-parameter-fields [data-query-parameter="customer_id"]').fill("37")
    page.locator("#show-query-plan").click()
    page.locator("#query-plan-view .query-plan").wait_for()
    actual = page.locator("#query-plan-view .plan-raw code").all_text_contents()
    expected_details = [row[3] for row in expected]
    assert actual == expected_details, f"页面步骤与 SQLite 原始计划不一致：{actual!r} != {expected_details!r}"
    rendered = page.locator("#query-plan-view").inner_text()
    assert "使用索引" in rendered and "idx_orders_customer_id" in rendered, rendered
    assert "全表扫描 orders" not in rendered, rendered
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
        help="成功索引计划截图路径（默认保存到 TMPDIR/sqlite-scout-query-plan.png）",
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
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="smoke-query-plan-browser-", dir=os.environ.get("TMPDIR") or None
    ) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "orders.sqlite"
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
                            lambda: verify_indexed_plan(page, indexed_plan),
                        )
                        page.screenshot(path=str(screenshot_path), full_page=True)
                        assert not console_errors, console_errors
                        assert not page_errors, page_errors
                        assert client_errors == [(400, base_url + "/api/query-plan")], client_errors
                        assert not server_errors, server_errors
                        context.close()
                    finally:
                        browser.close()
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait(timeout=5)

    print(
        f"通过：Chromium {browser_version} 实际操作查询结果页和 SQL 编辑器；"
        "表扫描、索引、左连接、语法错误与 SQLite 原始计划一致，复制文本与页面计划逐字一致。"
    )
    print(f"截图：{screenshot_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
