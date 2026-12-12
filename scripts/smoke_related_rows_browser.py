#!/usr/bin/env python3
"""用真实 CLI 和 Chromium 验证演示数据库的双向关联浏览与只读行为。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "examples/related_rows/shop.db"
TEMP_ROOT = ROOT / ".tmp"


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_fixture() -> None:
    with sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True) as connection:
        connection.execute("PRAGMA query_only=ON")
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT count(*) FROM orders WHERE order_id=5001").fetchone()[0] == 1
        assert connection.execute(
            "SELECT count(*) FROM orders WHERE order_id=5998 AND customer_id IS NULL"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT count(*) FROM orders WHERE order_id=5999 AND customer_id=999"
        ).fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM order_items WHERE order_id=5001").fetchone()[0] == 2
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        assert len(violations) == 1 and violations[0][1] == 5999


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


def verify_browser(base_url: str, operations: list[dict[str, str]]) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright，请安装浏览器冒烟依赖") from error

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(base_url, wait_until="networkidle")
        assert page.locator('html[lang="zh-CN"]').count() == 1
        page.locator('.table-item[data-table="orders"]').click()

        order = page.locator("#data-table tbody tr").filter(has_text="5001")
        order.locator(".record-link").click()
        page.locator("#record-title").get_by_text("orders · 记录详情").wait_for()
        customer_relation = page.locator("#record-relations .relationship-link").filter(
            has_text="customers"
        )
        assert "customer_id → customer_id" in customer_relation.inner_text()
        assert "customer_region → region" in customer_relation.inner_text()
        customer_relation.click()
        page.locator("#related-title").get_by_text("customers").wait_for()
        customer = page.locator("#related-table tbody tr").filter(has_text="林晓")
        customer.locator(".record-link").click()
        page.locator("#record-title").get_by_text("customers · 记录详情").wait_for()
        assert "林晓" in page.locator("#record-fields").inner_text()
        incoming = page.locator("#record-relations .relationship-link").filter(has_text="orders")
        incoming.get_by_text("2 条记录").wait_for()
        incoming.click()
        page.locator("#related-title").get_by_text("orders").wait_for()
        assert page.locator("#related-count").get_by_text("2 条记录").count() == 1
        assert page.locator("#related-table").get_by_text("5001").count() == 1
        operations.append({"操作": "从订单 5001 打开客户，再查看客户的反向订单", "结果": "打开客户林晓，复合字段正确，反向显示 2 笔订单"})

        related_order = page.locator("#related-table tbody tr").filter(has_text="5001")
        related_order.locator(".record-link").click()
        page.locator("#record-title").get_by_text("orders · 记录详情").wait_for()
        page.locator("#record-back").click()
        page.locator("#related-title").get_by_text("orders").wait_for()
        page.locator("#related-back").click()
        page.locator("#record-title").get_by_text("customers · 记录详情").wait_for()
        page.locator("#record-back").click()
        page.locator("#related-title").get_by_text("customers").wait_for()
        page.locator("#related-back").click()
        page.locator("#record-title").get_by_text("orders · 记录详情").wait_for()
        items = page.locator("#record-relations .relationship-link").filter(has_text="order_items")
        items.get_by_text("2 条记录").wait_for()
        items.click()
        page.locator("#related-title").get_by_text("order_items").wait_for()
        page.locator("#related-count").get_by_text("2 条记录").wait_for()
        assert "轻量帆布包" in page.locator("#related-table").inner_text()
        assert "木纹保温杯" in page.locator("#related-table").inner_text()
        operations.append({"操作": "逐级返回订单 5001 并打开订单明细", "结果": "返回原订单详情，显示 2 条明细及商品名称"})

        page.locator("#related-back").click()
        page.locator("#record-title").get_by_text("orders · 记录详情").wait_for()
        page.locator("#record-back").click()
        page.locator('.table-item[data-table="orders"]').wait_for()
        page.locator("#table-search-keyword").fill("未关联客户")
        page.locator("#table-search-keyword").press("Enter")
        null_order = page.locator("#data-table tbody tr").filter(has_text="5998")
        assert null_order.locator(".foreign-key-link").count() == 0
        assert "NULL" in null_order.inner_text()
        operations.append({"操作": "检查空外键订单 5998", "结果": "显示 NULL，不提供关联入口"})

        page.locator("#table-search-keyword").fill("待核对")
        page.locator("#table-search-keyword").press("Enter")
        dangling = page.locator("#data-table tbody tr").filter(has_text="5999")
        dangling.locator('.foreign-key-link[aria-label^="通过 customer_id 查看 customers 记录"]').click()
        page.locator("#related-title").get_by_text("customers").wait_for()
        page.locator("#related-count").get_by_text("0 条记录").wait_for()
        page.locator("#related-table").get_by_text("没有匹配的关联记录").wait_for()
        operations.append({"操作": "检查悬空外键订单 5999", "结果": "打开 customers 空列表并显示 0 条记录"})
        browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="用真实 CLI 和浏览器验证演示数据库的外键关联浏览")
    parser.add_argument("--require-browser", action="store_true", help="Playwright 或 Chromium 不可用时返回失败")
    parser.add_argument("--output", type=Path, help="浏览器操作记录 JSONL 输出路径")
    args = parser.parse_args()
    if not DATABASE.is_file():
        raise FileNotFoundError(f"演示数据库不存在：{DATABASE}")
    temp_root = Path(os.environ.get("TMPDIR") or TEMP_ROOT)
    temp_root.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(temp_root)
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(temp_root / "ms-playwright"))
    verify_fixture()
    before = digest(DATABASE)
    port = free_port()
    base_url = f"http://127.0.0.1:{port}/"
    log = temp_root / "related-rows-server.log"
    operations: list[dict[str, str]] = []
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "sqlite_scout", "open", str(DATABASE), "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(process, base_url, log)
            operations.append({"操作": "启动真实 CLI 网页入口并打开已提交演示库", "结果": "数据库以只读方式浏览"})
            verify_browser(base_url, operations)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    after = digest(DATABASE)
    assert before == after, "浏览器操作后演示数据库文件哈希发生变化"
    operations.append({"操作": "比较演示库浏览前后的 SHA-256", "结果": before, "一致": str(before == after)})
    output_path = args.output or temp_root / "related-rows-browser-operations.jsonl"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in operations), encoding="utf-8")
    print(f"真实浏览器冒烟通过，共记录 {len(operations)} 项操作；数据库 SHA-256：{before}")
    print(f"操作记录：{output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"浏览器冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1)
