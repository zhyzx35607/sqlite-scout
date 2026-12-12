#!/usr/bin/env python3
"""用真实 CLI 和 Chromium 验证 SQLite 外键关联浏览与只读行为。"""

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
import traceback
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def create_fixture(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            '''
            PRAGMA foreign_keys = OFF;
            CREATE TABLE "客户" (
                "客户编号" TEXT NOT NULL,
                "地区" TEXT NOT NULL,
                "姓名" TEXT NOT NULL,
                PRIMARY KEY ("客户编号", "地区")
            );
            CREATE TABLE "订单" (
                "订单号" INTEGER PRIMARY KEY,
                "客户编号" TEXT,
                "客户地区" TEXT,
                "订单状态" TEXT NOT NULL,
                FOREIGN KEY ("客户编号", "客户地区")
                    REFERENCES "客户" ("客户编号", "地区")
            );
            CREATE TABLE "订单明细" (
                "订单号" INTEGER NOT NULL REFERENCES "订单" ("订单号"),
                "行号" INTEGER NOT NULL,
                "商品" TEXT NOT NULL,
                PRIMARY KEY ("订单号", "行号")
            );
            INSERT INTO "客户" VALUES ('C101', '上海', '林晓');
            INSERT INTO "客户" VALUES ('C102', '杭州', '周宁');
            INSERT INTO "订单" VALUES (5001, 'C101', '上海', '已完成');
            INSERT INTO "订单明细" VALUES (5001, 1, '帆布包');
            INSERT INTO "订单明细" VALUES (5001, 2, '保温杯');
            '''
        )
        connection.executemany(
            'INSERT INTO "订单" VALUES (?, ?, ?, ?)',
            [
                (order_id, "C101", "上海", "已完成")
                for order_id in range(5002, 5028)
            ]
            + [
                (5998, None, None, "空客户外键"),
                (5999, "不存在的客户", "火星", "悬空客户外键"),
            ],
        )


def verify_fixture(path: Path) -> None:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
        connection.execute("PRAGMA query_only=ON")
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute('SELECT count(*) FROM "订单"').fetchone()[0] == 29
        assert connection.execute(
            'SELECT count(*) FROM "订单" WHERE "客户编号" IS NULL AND "客户地区" IS NULL'
        ).fetchone()[0] == 1
        assert connection.execute(
            'SELECT count(*) FROM "订单" WHERE "订单号"=5999'
        ).fetchone()[0] == 1
        assert connection.execute('SELECT count(*) FROM "订单明细"').fetchone()[0] == 2
        assert len(connection.execute("PRAGMA foreign_key_check").fetchall()) == 1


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


def verify_browser(
    base_url: str,
    screenshot_path: Path,
    browser_executable: Path | None,
    operations: list[dict[str, str]],
) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright，请安装浏览器冒烟依赖") from error

    browser_errors: list[str] = []
    with sync_playwright() as playwright:
        launch_options = {"headless": True}
        if browser_executable:
            launch_options["executable_path"] = str(browser_executable)
        browser = playwright.chromium.launch(**launch_options)
        page = browser.new_page()
        page.on("console", lambda message: browser_errors.append(f"console: {message.text}") if message.type == "error" else None)
        page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
        page.on(
            "response",
            lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}")
            if response.status >= 500
            else None,
        )
        try:
            page.goto(base_url, wait_until="networkidle")
            assert page.locator('html[lang="zh-CN"]').count() == 1
            page.locator('.table-item[data-table="订单"]').click()

            order = page.locator("#data-table tbody tr").filter(has_text="5001")
            order.locator(".record-link").click()
            page.locator("#record-title").get_by_text("订单 · 记录详情").wait_for()
            customer_relation = page.locator("#record-relations .relationship-link").filter(
                has_text="客户"
            )
            assert "客户编号 → 客户编号" in customer_relation.inner_text()
            assert "客户地区 → 地区" in customer_relation.inner_text()
            customer_relation.click()
            page.locator("#related-title").get_by_text("客户").wait_for()
            customer = page.locator("#related-table tbody tr").filter(has_text="林晓")
            customer.locator(".record-link").click()
            page.locator("#record-title").get_by_text("客户 · 记录详情").wait_for()
            incoming = page.locator("#record-relations .relationship-link").filter(has_text="订单")
            incoming.get_by_text("27 条记录").wait_for()
            incoming.click()
            page.locator("#related-title").get_by_text("订单").wait_for()
            page.locator("#related-count").get_by_text("27 条记录").wait_for()
            assert page.locator("#related-page-label").inner_text() == "第 1 / 2 页"
            page.locator("#related-next-page").click()
            page.locator("#related-page-label").get_by_text("第 2 / 2 页").wait_for()
            assert page.locator("#related-table tbody tr").count() == 2
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshot_path), full_page=True)
            operations.append(
                {
                    "操作": "从订单 5001 打开客户，再分页查看该客户的订单",
                    "结果": "复合外键正确打开林晓；反向列表共 27 条，显示第 2 / 2 页",
                }
            )

            related_order = page.locator("#related-table tbody tr").filter(has_text="5027")
            related_order.locator(".record-link").click()
            page.locator("#record-title").get_by_text("订单 · 记录详情").wait_for()
            page.locator("#record-back").click()
            page.locator("#related-page-label").get_by_text("第 2 / 2 页").wait_for()
            page.locator("#related-back").click()
            page.locator("#record-title").get_by_text("客户 · 记录详情").wait_for()
            page.locator("#record-back").click()
            page.locator("#related-title").get_by_text("客户").wait_for()
            page.locator("#related-back").click()
            page.locator("#record-title").get_by_text("订单 · 记录详情").wait_for()
            item_relation = page.locator("#record-relations .relationship-link").filter(
                has_text="订单明细"
            )
            item_relation.get_by_text("2 条记录").wait_for()
            item_relation.click()
            page.locator("#related-title").get_by_text("订单明细").wait_for()
            assert "帆布包" in page.locator("#related-table").inner_text()
            assert "保温杯" in page.locator("#related-table").inner_text()
            page.locator("#related-back").click()
            page.locator("#record-title").get_by_text("订单 · 记录详情").wait_for()
            page.locator("#record-back").click()
            page.locator('.table-item[data-table="订单"]').wait_for()
            operations.append(
                {
                    "操作": "沿浏览路径返回并打开中文表名订单明细",
                    "结果": "订单详情显示 2 条订单明细；返回后回到订单列表",
                }
            )

            page.locator("#table-search-keyword").fill("空客户外键")
            page.locator("#table-search-keyword").press("Enter")
            null_order = page.locator("#data-table tbody tr").filter(has_text="5998")
            assert null_order.locator(".foreign-key-link").count() == 0
            assert "NULL" in null_order.inner_text()
            operations.append({"操作": "检查空外键订单 5998", "结果": "显示 NULL，不提供关联入口"})

            page.locator("#table-search-keyword").fill("悬空客户外键")
            page.locator("#table-search-keyword").press("Enter")
            dangling = page.locator("#data-table tbody tr").filter(has_text="5999")
            dangling.locator('.foreign-key-link[aria-label^="通过 客户编号"]').click()
            page.locator("#related-title").get_by_text("客户").wait_for()
            page.locator("#related-count").get_by_text("0 条记录").wait_for()
            page.locator("#related-table").get_by_text("没有匹配的关联记录").wait_for()
            operations.append(
                {"操作": "检查指向不存在客户的订单 5999", "结果": "关联列表显示 0 条记录和空结果提示"}
            )
        finally:
            browser.close()
    assert not browser_errors, "浏览器错误或 HTTP 5xx：" + "；".join(browser_errors)


def main() -> int:
    parser = argparse.ArgumentParser(description="用真实 CLI 和浏览器验证 SQLite 外键关联浏览")
    parser.add_argument("--require-browser", action="store_true", help="Playwright 或 Chromium 不可用时返回失败")
    parser.add_argument("--output", type=Path, help="浏览器操作记录 JSONL 输出路径")
    parser.add_argument("--screenshot", type=Path, help="关联记录分页截图路径")
    parser.add_argument("--browser-executable", type=Path, help="复用已安装的 Chromium 可执行文件")
    args = parser.parse_args()
    temp_root = Path(os.environ.get("TMPDIR") or "/tmp")
    temp_root.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(temp_root)
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(temp_root / "ms-playwright"))
    browser_executable = args.browser_executable
    if browser_executable is None and os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
        browser_executable = Path(os.environ["PLAYWRIGHT_CHROMIUM_EXECUTABLE"])
    if browser_executable and not browser_executable.is_file():
        raise FileNotFoundError(f"Chromium 可执行文件不存在：{browser_executable}")

    database = temp_root / "related-rows-browser.sqlite3"
    database.unlink(missing_ok=True)
    create_fixture(database)
    verify_fixture(database)
    before = digest(database)
    port = free_port()
    base_url = f"http://127.0.0.1:{port}/"
    log = temp_root / "related-rows-server.log"
    screenshot_path = args.screenshot or temp_root / "related-rows-browser.png"
    operations: list[dict[str, str]] = []
    startup_command = [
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
    ]
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            startup_command,
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(process, base_url, log)
            operations.append(
                {
                    "操作": "通过真实 CLI 启动应用并打开临时客户、订单样例库",
                    "结果": " " .join(startup_command),
                }
            )
            verify_browser(base_url, screenshot_path, browser_executable, operations)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    after = digest(database)
    assert before == after, "浏览器操作后 SQLite 数据库 SHA-256 发生变化"
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
        connection.execute("PRAGMA query_only=ON")
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute('SELECT count(*) FROM "订单"').fetchone()[0] == 29
    operations.append({"操作": "比较浏览前后的数据库 SHA-256", "结果": before, "一致": str(before == after)})
    output_path = args.output or temp_root / "related-rows-browser-operations.jsonl"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in operations),
        encoding="utf-8",
    )
    print(f"真实浏览器冒烟通过，共记录 {len(operations)} 项操作；数据库 SHA-256：{before}")
    print(f"CLI 启动命令：{' '.join(startup_command)}")
    print(f"浏览器截图：{screenshot_path}")
    print(f"操作记录：{output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"浏览器冒烟失败（{type(error).__name__}）：{error!r}", file=sys.stderr)
        traceback.print_exc()
        raise SystemExit(1)
