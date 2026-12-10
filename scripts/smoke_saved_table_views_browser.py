#!/usr/bin/env python3
"""用真实 SQLite 示例库和 Chromium 验证常用表格视图的恢复流程。"""

from __future__ import annotations

import argparse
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


ROOT = Path(__file__).resolve().parents[1]
TEMP_ROOT = ROOT / ".tmp"
VIEW_NAME = "已完成订单视图"


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def start_server(database: Path, environment: dict[str, str], log_path: Path):
    port = free_port()
    base_url = f"http://127.0.0.1:{port}/"
    log_file = log_path.open("w", encoding="utf-8")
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
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log_file.flush()
            raise RuntimeError(f"网页服务提前退出：{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            with urlopen(base_url, timeout=2) as response:
                if response.status == 200:
                    return process, log_file, base_url
        except (URLError, TimeoutError, OSError):
            time.sleep(0.2)
    stop_server(process, log_file)
    raise RuntimeError(f"等待网页服务超时：{log_path.read_text(encoding='utf-8', errors='replace')}")


def stop_server(process: subprocess.Popen, log_file) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log_file.close()


def create_view_and_switch_table(page) -> None:
    page.locator('.table-item[data-table="orders"]').click()
    page.locator("#table-title").get_by_text("orders").wait_for()
    page.locator("#add-filter-condition").click()
    condition = page.locator(".filter-condition").last
    condition.locator(".filter-field").select_option(label="status")
    condition.locator(".filter-operation").select_option("eq")
    condition.locator(".condition-value").fill("已完成")

    selected_columns = {"status", "order_id", "total_amount"}
    for checkbox in page.locator('#filter-columns input[type="checkbox"]').all():
        if checkbox.get_attribute("value") not in selected_columns:
            checkbox.set_checked(False)
    status_column = page.locator("#filter-columns .filter-column").filter(
        has=page.locator('input[value="status"]')
    )
    for _ in range(4):
        status_column.locator('[data-column-move="up"]').click()

    page.locator("#apply-row-filter").click()
    page.locator("#table-meta").get_by_text("符合条件 1 行").wait_for()
    assert visible_columns(page) == ["status", "order_id", "total_amount"], "创建视图前的列布局不正确"
    result_row = page.locator("#data-table tbody tr")
    assert result_row.count() == 1, "订单状态筛选没有返回预期的一行"
    actual_cells = first_cells(result_row)
    assert actual_cells == ["已完成", "5001", "178"], f"筛选结果行或列顺序不正确：{actual_cells!r}"

    page.once("dialog", lambda dialog: dialog.accept(VIEW_NAME))
    page.locator("#save-current-view").click()
    page.locator(".saved-view-open").filter(has_text=VIEW_NAME).wait_for()
    page.locator("#active-view-label").get_by_text(f"正在使用常用视图：{VIEW_NAME}").wait_for()

    page.locator('.table-item[data-table="customers"]').click()
    page.locator("#table-title").get_by_text("customers").wait_for()
    assert page.locator("#active-view-label").is_hidden(), "切换数据表后仍显示已激活的订单视图"


def visible_columns(page) -> list[str]:
    return [header.strip() for header in page.locator("#data-table thead th").all_text_contents()[:3]]


def first_cells(row) -> list[str]:
    return [cell.strip() for cell in row.locator("td").all_text_contents()[:3]]


def verify_restored_view(page) -> None:
    saved_view = page.locator(".saved-view-open").filter(has_text=VIEW_NAME)
    saved_view.wait_for()
    saved_view.click()
    page.locator("#active-view-label").get_by_text(f"正在使用常用视图：{VIEW_NAME}").wait_for()
    page.locator("#table-title").get_by_text("orders").wait_for()
    page.locator("#table-meta").get_by_text("符合条件 1 行").wait_for()

    condition = page.locator(".filter-condition").last
    assert condition.locator(".filter-field").input_value() == "status"
    assert condition.locator(".filter-operation").input_value() == "eq"
    assert condition.locator(".condition-value").input_value() == "已完成"
    assert visible_columns(page) == ["status", "order_id", "total_amount"], "重启后列布局未恢复"
    assert page.locator('#filter-columns input[value="status"]').is_checked()
    assert not page.locator('#filter-columns input[value="customer_id"]').is_checked()
    result_row = page.locator("#data-table tbody tr")
    assert result_row.count() == 1, "重启后筛选结果行数不正确"
    assert first_cells(result_row) == ["已完成", "5001", "178"], "重启后筛选结果或列布局没有恢复"


def main() -> int:
    parser = argparse.ArgumentParser(description="用真实 SQLite 示例库检查保存视图重启恢复")
    parser.add_argument("--require-browser", action="store_true", help="Playwright 或 Chromium 不可用时返回失败")
    args = parser.parse_args()
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)

    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError:
        if args.require_browser:
            raise RuntimeError("缺少 Playwright，请安装 playwright 并安装 Chromium")
        print("跳过：未安装 Playwright；使用 --require-browser 可将缺失环境视为失败。")
        return 0

    with tempfile.TemporaryDirectory(prefix="saved-table-views-browser-", dir=TEMP_ROOT) as name:
        scratch = Path(name)
        database = scratch / "shop.sqlite"
        generator = ROOT / "examples/related_rows/create_demo.py"
        subprocess.run(
            [sys.executable, str(generator), "--output", str(database)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        original_digest = hashlib.sha256(database.read_bytes()).digest()
        environment = os.environ.copy()
        environment.update(
            {
                "TMPDIR": str(scratch),
                "SQLITE_SCOUT_DATA_DIR": str(scratch / "app-data"),
                "PYTHONPATH": str(ROOT / "src") + os.pathsep + environment.get("PYTHONPATH", ""),
            }
        )
        environment.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(TEMP_ROOT / "ms-playwright"))

        process, log_file, base_url = start_server(database, environment, scratch / "server.log")
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                page.goto(base_url, wait_until="networkidle")
                create_view_and_switch_table(page)
                browser.close()
            stop_server(process, log_file)

            restarted_process, restarted_log, restarted_url = start_server(
                database, environment, scratch / "server-restarted.log"
            )
            try:
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(headless=True)
                    page = browser.new_page()
                    page.goto(restarted_url, wait_until="networkidle")
                    verify_restored_view(page)
                    browser.close()
            finally:
                stop_server(restarted_process, restarted_log)

        finally:
            if process.poll() is None:
                stop_server(process, log_file)

        assert hashlib.sha256(database.read_bytes()).digest() == original_digest, "浏览器操作修改了 SQLite 示例库"

    print("通过：真实 Chromium 创建视图、切换表、重启服务并恢复筛选结果和列布局；示例库保持只读。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"浏览器冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1)
