#!/usr/bin/env python3
"""用 Chromium 网页选择迁移前后 SQLite 文件并核对结构比较交互。"""

from __future__ import annotations

import argparse
import hashlib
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
sys.path.insert(0, str(ROOT))
from examples.schema_compare.create_demo import create_demo


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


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


def stop_server(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def table_names(page) -> list[str]:
    return page.locator("#table-results .table-name").all_inner_texts()


def start_server(before: Path, base_url: str, log: Path, data_dir: Path) -> subprocess.Popen:
    port = int(base_url.rsplit(":", 1)[1])
    environment = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "SQLITE_SCOUT_DATA_DIR": str(data_dir),
    }
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "sqlite_scout", "open", str(before), "--host", "127.0.0.1",
             "--port", str(port), "--no-browser"],
            cwd=ROOT,
            env=environment,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    try:
        wait_for_server(process, base_url + "/schema-compare/", log)
    except Exception:
        stop_server(process)
        raise
    return process


def verify_browser(base_url: str, before: Path, after: Path) -> None:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright；请安装 playwright 并运行 `python -m playwright install chromium`") from error

    before_hash, after_hash = digest(before), digest(after)
    with sync_playwright() as playwright:
        try:
            executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
            if not executable and not Path(playwright.chromium.executable_path).is_file():
                candidates = sorted((Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux*/chrome"))
                executable = str(candidates[-1]) if candidates else None
            browser = playwright.chromium.launch(headless=True, executable_path=executable)
        except PlaywrightError as error:
            raise RuntimeError(f"无法启动 Chromium：{error}") from error
        page = browser.new_page()
        try:
            page.goto(base_url + "/schema-compare/", wait_until="networkidle")
            page.locator("#before-file").set_input_files(str(before))
            page.locator("#after-file").set_input_files(str(after))
            page.get_by_role("button", name="比较结构").click()
            page.locator("#notice.success").wait_for()
            assert set(table_names(page)) == {"customers", "invoices", "retired_notes"}

            page.locator("#change-filter").select_option("columns")
            column_tables = table_names(page)
            assert column_tables == ["customers"], f"字段筛选应只显示 customers，实际为 {column_tables}"
            customer = page.locator(".table-result").filter(has=page.locator(".table-name", has_text="customers"))
            customer.locator("summary").click()
            rows = customer.locator("tbody tr").evaluate_all(
                "rows => rows.map(row => [...row.cells].map(cell => cell.innerText.trim()))"
            )
            name_row = next(row for row in rows if row[0] == "字段" and row[2] == "name")
            assert "TEXT" in name_row[3] and "VARCHAR(80)" in name_row[4], "左右对照应显示字段类型变化"

            def verify_catalog(link, side: str, expected: str, absent: str = "", focused: bool = False):
                with page.expect_popup() as opened:
                    link.click()
                catalog = opened.value
                try:
                    catalog.wait_for_load_state("domcontentloaded")
                    assert "/schema-compare/catalog/" in catalog.url and f"/{side}?" in catalog.url
                    assert catalog.locator(".catalog-table h2").all_inner_texts() == ["customers"]
                    contents = catalog.locator("#catalog-target" if focused else ".catalog-table").inner_text()
                    assert expected in contents, f"{side} 结构说明缺少 {expected}：{contents}"
                    assert not absent or absent not in contents, f"{side} 结构说明错误包含 {absent}"
                    if focused:
                        assert catalog.locator("#catalog-target").get_attribute("class") == "catalog-focus"
                finally:
                    catalog.close()

            name_details = customer.locator("tbody tr").filter(has=page.get_by_role("cell", name="name", exact=True))
            verify_catalog(name_details.locator('.definition-link[data-side="before"]'), "before", "TEXT", "VARCHAR(80)", True)
            verify_catalog(name_details.locator('.definition-link[data-side="after"]'), "after", "VARCHAR(80)", focused=True)
            verify_catalog(customer.locator('.catalog-link[data-side="before"]'), "before", "legacy_code", "idx_customers_email")
            verify_catalog(customer.locator('.catalog-link[data-side="after"]'), "after", "idx_customers_email", "legacy_code")
            before_index = customer.locator("tbody tr").filter(has=page.get_by_role("cell", name="idx_customers_name", exact=True))
            after_index = customer.locator("tbody tr").filter(has=page.get_by_role("cell", name="idx_customers_email", exact=True))
            verify_catalog(before_index.locator(".definition-link"), "before", "idx_customers_name", focused=True)
            verify_catalog(after_index.locator(".definition-link"), "after", "idx_customers_email", focused=True)

            for filter_value, expected in (
                ("indexes", ["customers"]),
                ("added", ["invoices"]),
                ("deleted", ["retired_notes"]),
                ("unchanged", ["orders"]),
                ("all", ["customers", "invoices", "orders", "retired_notes"]),
            ):
                page.locator("#change-filter").select_option(filter_value)
                actual = sorted(table_names(page))
                assert actual == sorted(expected), f"{filter_value} 筛选结果错误：{actual}"

            assert digest(before) == before_hash and digest(after) == after_hash, "网页比较修改了迁移样例"
        finally:
            browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="真实 SQLite 迁移前后结构比较的浏览器冒烟")
    parser.add_argument("--keep-artifacts", action="store_true", help="保留生成的数据库及网页日志")
    args = parser.parse_args()
    temp_parent = ROOT / ".tmp"
    temp_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="schema-compare-browser-", dir=temp_parent) as temporary_directory:
        scratch = Path(temporary_directory)
        before, after = create_demo(scratch / "migration")
        startup = scratch / "unrelated.sqlite"
        with sqlite3.connect(startup) as connection:
            connection.execute("CREATE TABLE startup_only (id INTEGER PRIMARY KEY)")
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        log = scratch / "server.log"
        process = start_server(startup, base_url, log, scratch / "app-data")
        try:
            verify_browser(base_url, before, after)
        finally:
            stop_server(process)
        if args.keep_artifacts:
            kept = ROOT / ".tmp" / "schema-compare-browser-last"
            if kept.exists():
                import shutil
                shutil.rmtree(kept)
            scratch.rename(kept)
        print("通过：Chromium 网页选择了迁移前后 SQLite 文件，变化类型筛选、字段左右对照和结构说明跳转均正常；源文件未改变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
