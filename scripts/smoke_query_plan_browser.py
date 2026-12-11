#!/usr/bin/env python3
"""用真实 Chromium 操作网页，核对带参数查询的计划步骤。"""

from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

from smoke_query_plan import CREATE_INDEX, DEMO, ROOT, SQL, direct_plan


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


def verify_plan(page, expected: list[tuple[int, int, int, str]], *, indexed: bool) -> None:
    page.locator("#sql-editor").fill(SQL)
    page.locator('#query-parameter-fields [data-query-parameter="customer_id"]').fill("37")
    page.locator("#show-query-plan").click()
    page.locator("#query-plan-view .query-plan").wait_for()
    actual = page.locator("#query-plan-view .plan-raw code").all_text_contents()
    expected_details = [row[3] for row in expected]
    assert actual == expected_details, f"页面步骤与 SQLite 原始计划不一致：{actual!r} != {expected_details!r}"
    rendered = page.locator("#query-plan-view").inner_text()
    if indexed:
        assert "idx_orders_customer_id" in rendered and "全表扫描 orders" not in rendered, rendered
    else:
        assert "全表扫描 orders" in rendered and "SCAN orders" in actual, rendered


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright，请安装 playwright 并运行 `python -m playwright install chromium`") from error

    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    with tempfile.TemporaryDirectory(prefix=".smoke-query-plan-browser-", dir=ROOT) as scratch_name:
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
                    browser = playwright.chromium.launch(headless=True)
                    try:
                        page = browser.new_page()
                        page.goto(base_url, wait_until="networkidle")
                        before = direct_plan(database)
                        verify_plan(page, before, indexed=False)

                        subprocess.run(
                            [sys.executable, str(CREATE_INDEX), "--database", str(database)],
                            cwd=ROOT,
                            env=environment,
                            check=True,
                            capture_output=True,
                            text=True,
                        )
                        after = direct_plan(database)
                        verify_plan(page, after, indexed=True)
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

    print("通过：Chromium 已用参数值 37 查看无索引与建索引后的查询计划，页面原文与 SQLite 一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
