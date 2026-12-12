#!/usr/bin/env python3
"""用真实 CLI 和 Chromium 验证常用表格视图的跨重启恢复。"""

from __future__ import annotations

import argparse
import hashlib
import json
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
TEMP_ROOT = ROOT / ".tmp" / "saved-table-views-browser"
DATABASE = ROOT / "examples" / "related_rows" / "shop.db"


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def wait_for_server(process: subprocess.Popen, url: str, log: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页服务提前退出：{log.read_text(encoding='utf-8', errors='replace')}")
        try:
            with urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.2)
    raise RuntimeError(f"等待网页服务超时：{log.read_text(encoding='utf-8', errors='replace')}")


def start_server(base_url: str, log: Path, data_dir: Path) -> subprocess.Popen:
    port = int(base_url.rsplit(":", 1)[1].rstrip("/"))
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "SQLITE_SCOUT_DATA_DIR": str(data_dir),
    }
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "sqlite_scout",
                "open",
                str(DATABASE),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--no-browser",
            ],
            cwd=ROOT,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    wait_for_server(process, base_url, log)
    return process


def stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def prompt_with(page, value: str, button) -> None:
    page.once("dialog", lambda dialog: dialog.accept(value))
    button.click()


def configure_visible_columns(page, selected: list[str], ordered_prefix: list[str]) -> None:
    columns = page.locator("#filter-columns input[type=checkbox]")
    for index in range(columns.count()):
        checkbox = columns.nth(index)
        if checkbox.input_value() in selected:
            checkbox.check()
        else:
            checkbox.uncheck()

    for target_index, column in enumerate(ordered_prefix):
        while True:
            current = page.locator("#filter-columns input[type=checkbox]").evaluate_all(
                "inputs => inputs.map(input => input.value)"
            )
            index = current.index(column)
            if index <= target_index:
                break
            page.get_by_role("button", name=f'将字段“{column}”上移').click()


def add_equal_filter(page, field: str, value: str) -> None:
    page.locator("#add-filter-condition").click()
    condition = page.locator(".filter-condition").last
    condition.locator(".filter-field").select_option(field)
    condition.locator(".filter-operation").select_option("eq")
    condition.locator(".condition-value").fill(value)


def apply_filter(page, total: int) -> None:
    page.locator("#apply-row-filter").click()
    page.locator("#table-meta").get_by_text(f"符合条件 {total} 行").wait_for()


def wait_for_table(page, table: str, field: str) -> None:
    page.locator(f'.table-item.active[data-table="{table}"]').wait_for()
    page.locator(f'#filter-columns input[value="{field}"]').wait_for()


def header_columns(page) -> list[str]:
    return page.locator("#data-table thead th").evaluate_all(
        """headers => headers.slice(0, -1).map(header => {
            const sortButton = header.querySelector('[data-sort-field]');
            return sortButton ? sortButton.dataset.sortField : header.textContent.trim();
        })"""
    )


def verify_orders_view(page, name: str, operations: list[dict]) -> None:
    view = page.locator(".saved-view-item").filter(has_text=name)
    view.locator(".saved-view-open").click()
    page.locator("#active-view-label").get_by_text(f"正在使用常用视图：{name}").wait_for()
    page.locator("#table-title").get_by_text("orders").wait_for()
    wait_for_table(page, "orders", "status")
    page.locator("#table-meta").get_by_text("符合条件 1 行").wait_for()
    assert page.locator(".filter-condition .filter-field").input_value() == "status"
    assert page.locator(".filter-condition .filter-operation").input_value() == "eq"
    assert page.locator(".condition-value").input_value() == "待付款"
    assert page.locator("#filter-sort-column").input_value() == "order_id"
    assert page.locator("#filter-sort-direction").input_value() == "desc"
    assert header_columns(page) == ["status", "order_id"]
    row = page.locator("#data-table tbody tr").first
    assert row.locator("td").nth(0).inner_text().strip() == "待付款"
    assert row.locator("td").nth(1).inner_text().strip() == "5003"
    assert [
        item.input_value()
        for item in page.locator("#filter-columns input[type=checkbox]:checked").all()
    ] == ["status", "order_id"]
    operations.append({"操作": f"打开视图“{name}”", "结果": "orders 筛选、降序、可见列和列顺序均恢复"})


def verify_customers_view(page, name: str, operations: list[dict]) -> None:
    view = page.locator(".saved-view-item").filter(has_text=name)
    view.locator(".saved-view-open").click()
    page.locator("#active-view-label").get_by_text(f"正在使用常用视图：{name}").wait_for()
    page.locator("#table-title").get_by_text("customers").wait_for()
    wait_for_table(page, "customers", "customer_id")
    page.locator("#table-meta").get_by_text("符合条件 3 行").wait_for()
    condition = page.locator(".filter-condition")
    assert condition.locator(".filter-field").input_value() == "customer_id"
    assert condition.locator(".filter-operation").input_value() == "range"
    assert condition.locator(".condition-min").input_value() == "101"
    assert condition.locator(".condition-max").input_value() == "103"
    assert page.locator("#filter-sort-column").input_value() == "customer_id"
    assert page.locator("#filter-sort-direction").input_value() == "desc"
    assert header_columns(page) == ["name", "customer_id"]
    rows = page.locator("#data-table tbody tr")
    assert [rows.nth(index).locator("td").nth(1).inner_text().strip() for index in range(rows.count())] == [
        "103",
        "102",
        "101",
    ]
    assert [
        item.input_value()
        for item in page.locator("#filter-columns input[type=checkbox]:checked").all()
    ] == ["name", "customer_id"]
    operations.append({"操作": f"打开视图“{name}”", "结果": "customers 范围筛选、降序、可见列和列顺序均恢复"})


def verify_browser(
    base_url: str,
    operations: list[dict],
    log: Path,
    data_dir: Path,
    require_browser: bool = False,
) -> bool:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        if require_browser:
            raise RuntimeError("缺少 Playwright，请安装 playwright 并运行 `python -m playwright install chromium`") from error
        print("跳过浏览器操作：未安装 Playwright。使用 --require-browser 可将缺失环境视为失败。")
        return False

    order_view_name = "待付款订单常用视图"
    customer_view_name = "客户编号区间视图"
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except PlaywrightError as error:
            if require_browser:
                raise RuntimeError(f"无法启动 Chromium：{error}") from error
            print(f"跳过浏览器操作：Chromium 不可用（{error}）。使用 --require-browser 可将缺失环境视为失败。")
            return False
        page = browser.new_page()
        process = start_server(base_url, log, data_dir)
        try:
            page.goto(base_url, wait_until="networkidle")
            assert page.locator('html[lang="zh-CN"]').count() == 1
            page.locator('.table-item[data-table="orders"]').click()
            page.locator("#table-title").get_by_text("orders").wait_for()
            wait_for_table(page, "orders", "status")
            add_equal_filter(page, "status", "待付款")
            page.locator("#filter-sort-column").select_option("order_id")
            page.locator("#filter-sort-direction").select_option("desc")
            configure_visible_columns(page, ["status", "order_id"], ["status", "order_id"])
            prompt_with(page, order_view_name, page.locator("#save-current-view"))
            page.locator(".saved-view-item").filter(has_text=order_view_name).wait_for()
            page.locator("#active-view-label").get_by_text(order_view_name).wait_for()
            page.locator("#table-meta").get_by_text("符合条件 1 行").wait_for()
            assert page.locator("#data-table tbody tr").count() == 1
            operations.append({"操作": "在 orders 保存待付款筛选", "结果": "保存排序和两列的可见性与顺序"})

            order_view = page.locator(".saved-view-item").filter(has_text=order_view_name)
            prompt_with(page, f"{order_view_name}（已重命名）", order_view.locator("[data-saved-view-rename]"))
            order_view_name = f"{order_view_name}（已重命名）"
            page.locator(".saved-view-item").filter(has_text=order_view_name).wait_for()
            operations.append({"操作": "重命名已保存的订单视图", "结果": "快捷入口和当前视图名称更新"})

            page.locator('.table-item[data-table="customers"]').click()
            page.locator("#table-title").get_by_text("customers").wait_for()
            wait_for_table(page, "customers", "customer_id")
            page.locator("#add-filter-condition").click()
            condition = page.locator(".filter-condition").last
            condition.locator(".filter-field").select_option("customer_id")
            condition.locator(".filter-operation").select_option("range")
            condition.locator(".condition-min").fill("101")
            condition.locator(".condition-max").fill("103")
            page.locator("#filter-sort-column").select_option("customer_id")
            page.locator("#filter-sort-direction").select_option("desc")
            configure_visible_columns(page, ["name", "customer_id"], ["name", "customer_id"])
            apply_filter(page, 3)
            prompt_with(page, customer_view_name, page.locator("#save-current-view"))
            page.locator(".saved-view-item").filter(has_text=customer_view_name).wait_for()
            operations.append({"操作": "切换到 customers 并保存编号区间视图", "结果": "保存范围筛选、降序和反转后的列布局"})

            prompt_with(page, "删除验证视图", page.locator("#save-current-view"))
            delete_view = page.locator(".saved-view-item").filter(has_text="删除验证视图")
            delete_view.wait_for()
            page.once("dialog", lambda dialog: dialog.accept())
            delete_view.locator("[data-saved-view-delete]").click()
            delete_view.wait_for(state="detached")
            operations.append({"操作": "删除临时视图", "结果": "常用视图列表中已移除"})

            verify_orders_view(page, order_view_name, operations)
            verify_customers_view(page, customer_view_name, operations)

            stop_server(process)
            process = start_server(base_url, log, data_dir)
            page.goto(base_url, wait_until="networkidle")
            assert page.locator(".saved-view-item").count() == 2, "重启后应保留两个已保存视图"
            operations.append({"操作": "使用真实 CLI 重启网页服务", "结果": "两个常用视图仍保存在独立应用数据目录"})
            verify_orders_view(page, order_view_name, operations)
            verify_customers_view(page, customer_view_name, operations)
        finally:
            stop_server(process)
            browser.close()
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="用真实浏览器验证常用表格视图")
    parser.add_argument("--require-browser", action="store_true", help="Playwright 或 Chromium 不可用时返回失败")
    parser.add_argument("--output", type=Path, help="操作记录 JSONL 输出路径")
    args = parser.parse_args()

    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(TEMP_ROOT)
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".tmp" / "ms-playwright"))
    log = TEMP_ROOT / "server.log"
    port = free_port()
    base_url = f"http://127.0.0.1:{port}/"
    before = file_digest(DATABASE)
    operations: list[dict] = []

    with tempfile.TemporaryDirectory(prefix="run-", dir=TEMP_ROOT) as data_dir:
        browser_verified = verify_browser(base_url, operations, log, Path(data_dir), args.require_browser)
    if not browser_verified:
        return 0
    after = file_digest(DATABASE)
    assert before == after, "浏览器操作期间示例 SQLite 文件发生变化"
    operations.append({"操作": "比较操作前后的示例 SQLite 文件 SHA-256", "结果": before, "一致": before == after})

    output_path = args.output or TEMP_ROOT / "operations.jsonl"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in operations),
        encoding="utf-8",
    )
    print(f"浏览器冒烟通过，共记录 {len(operations)} 项操作，示例库未发生变化。")
    print(f"操作记录：{output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"浏览器冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1)
