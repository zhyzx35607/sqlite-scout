#!/usr/bin/env python3
"""用真实 CLI 网页和 Chromium 验证外键关联浏览与只读行为。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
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
TEMP_ROOT = ROOT / ".tmp"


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


def make_database(destination: Path) -> None:
    generator = ROOT / "examples/related_rows/create_demo.py"
    subprocess.run(
        [sys.executable, str(generator), "--output", str(destination)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    # 让订单 5001 位于第二页，并使筛选状态也能覆盖第二页。
    with sqlite3.connect(destination) as connection:
        connection.executemany(
            "INSERT INTO orders(order_id, customer_id, customer_region, order_date, status, total_amount) "
            "VALUES (?, NULL, NULL, '2025-03-01', '已完成', 10)",
            [(4000 + index,) for index in range(30)],
        )


def verify_browser(base_url: str, database: Path, operations: list[dict]) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright，请在工作区临时环境安装 playwright") from error

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        assert page.locator('html[lang="zh-CN"]').count() == 1
        page.locator('.table-item[data-table="orders"]').click()
        page.locator("#add-filter-condition").click()
        condition = page.locator(".filter-condition").last
        condition.locator(".filter-field").select_option(label="status")
        condition.locator(".filter-operation").select_option(label="等于")
        condition.locator(".condition-value").fill("已完成")
        page.locator("#apply-row-filter").click()
        page.locator("#table-meta").get_by_text("符合条件 31 行").wait_for()
        page.locator("#next-page").click()

        order = page.locator("#data-table tbody tr").filter(has_text="5001")
        order.locator(".foreign-key-link").first.wait_for()
        assert order.locator(".foreign-key-link").count() == 2, "复合外键应覆盖两个字段单元格"
        operations.append({"操作": "筛选 31 笔已完成订单并进入第 2 页", "结果": "订单 5001 显示复合外键入口"})
        order.locator(".foreign-key-link").first.click()
        page.locator("#record-title").get_by_text("customers · 记录详情").wait_for()
        assert page.locator("#record-fields").inner_text().find("林晓") >= 0
        incoming = page.locator("#record-relations .relationship-link").filter(has_text="orders")
        incoming.get_by_text("2 条记录").wait_for()
        operations.append({"操作": "点击订单 5001 的复合外键", "结果": "打开客户林晓详情，反向订单计数为 2，空外键订单不计入"})

        incoming.click()
        page.locator("#related-title").get_by_text("orders").wait_for()
        assert "2 条记录" in page.locator("#related-count").inner_text()
        related_order = page.locator("#related-table tbody tr").filter(has_text="5001")
        related_order.locator(".record-link").click()
        page.locator("#record-title").get_by_text("orders · 记录详情").wait_for()
        order_relations = page.locator("#record-relations").inner_text()
        assert "customer_id → customer_id" in order_relations
        assert "customer_region → region" in order_relations
        assert "2 条记录" in order_relations, "订单明细反向引用数量应为 2"
        operations.append({"操作": "从反向订单列表打开订单 5001", "结果": "复合映射正确，显示 2 条订单明细"})

        page.locator("#record-back").click()
        page.locator("#related-title").get_by_text("orders").wait_for()
        page.locator("#related-back").click()
        page.locator("#record-title").get_by_text("customers · 记录详情").wait_for()
        page.locator("#record-back").click()
        page.locator("#page-label").get_by_text("第 2 / 2 页").wait_for()
        assert page.locator("#table-search-keyword").input_value() == ""
        assert page.locator(".condition-value").input_value() == "已完成"
        assert page.locator("#data-table tbody tr").filter(has_text="5001").count() == 1
        operations.append({"操作": "依次返回关联列表、客户详情和订单表", "结果": "原筛选条件与第 2 页位置恢复"})

        # 空外键应显示 NULL 文本而不提供导航。悬空外键应打开空关联列表。
        page.locator("#reset-row-filter").click()
        page.locator("#table-search-keyword").fill("未关联客户")
        page.locator("#table-search-keyword").press("Enter")
        null_order = page.locator("#data-table tbody tr").filter(has_text="5998")
        assert null_order.locator(".foreign-key-link").count() == 0
        assert "NULL" in null_order.inner_text()
        operations.append({"操作": "检查订单 5998 的 NULL 外键", "结果": "显示 NULL 且没有外键按钮"})

        page.locator("#reset-row-filter").click()
        page.locator("#table-search-keyword").fill("待核对")
        page.locator("#table-search-keyword").press("Enter")
        dangling = page.locator("#data-table tbody tr").filter(has_text="5999")
        dangling.locator(".foreign-key-link").first.click()
        page.locator("#related-title").get_by_text("customers").wait_for()
        page.locator("#related-count").get_by_text("0 条记录").wait_for()
        page.locator("#related-table").get_by_text("没有匹配的关联记录").wait_for()
        operations.append({"操作": "点击订单 5999 指向不存在客户的外键", "结果": "打开 customers 空关联列表并显示 0 条记录"})

        page.locator('.table-item[data-table="customers"]').click()
        page.locator("#data-table tbody tr").filter(has_text="无订单客户").locator(".record-link").click()
        page.locator("#record-title").get_by_text("customers · 记录详情").wait_for()
        no_orders = page.locator("#record-relations .relationship-link").filter(has_text="orders")
        no_orders.get_by_text("0 条记录").wait_for()
        no_orders.click()
        page.locator("#related-count").get_by_text("0 条记录").wait_for()
        page.locator("#related-table").get_by_text("没有匹配的关联记录").wait_for()
        operations.append({"操作": "从无订单客户查看反向订单", "结果": "显示 0 条关联记录和空结果提示"})
        browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="用真实浏览器检查外键关联浏览")
    parser.add_argument("--require-browser", action="store_true", help="Playwright 或 Chromium 不可用时返回失败")
    parser.add_argument("--output", type=Path, help="浏览器操作记录 JSONL 输出路径")
    args = parser.parse_args()
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(TEMP_ROOT)
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(TEMP_ROOT / "ms-playwright")
    operations: list[dict] = []
    database = TEMP_ROOT / "related-rows-browser.db"
    log = TEMP_ROOT / "related-rows-server.log"
    make_database(database)
    before = file_digest(database)
    port = free_port()
    base_url = f"http://127.0.0.1:{port}/"
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "sqlite_scout", "open", str(database), "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(process, base_url, log)
            operations.append({"操作": "启动真实 CLI 网页入口", "结果": "服务返回简体中文页面"})
            verify_browser(base_url, database, operations)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    after = file_digest(database)
    assert before == after, "浏览器操作期间演示数据库文件发生变化"
    operations.append({"操作": "比较浏览器操作前后的 SQLite 文件 SHA-256", "结果": before, "一致": before == after})
    output_path = args.output or TEMP_ROOT / "related-rows-browser-operations.jsonl"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in operations), encoding="utf-8")
    print(f"浏览器冒烟通过，共记录 {len(operations)} 项操作，摘要 {before}。")
    print(f"操作记录：{output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"浏览器冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1)
