#!/usr/bin/env python3
"""用真实 SQLite 示例库验证记录编辑接口和可选的浏览器页面流程。"""

from __future__ import annotations

import argparse
import json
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
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
SOURCE_DATABASE = ROOT / "examples" / "data_profile" / "orders.sqlite"
RECORD_KEY = {"order_id": 1}
CHANGES = {
    "region": "TEXT:华北",
    "amount": "130.75",
    "quantity": "5",
    "note": "NULL",
}
EXPECTED_VALUES = {
    "region": "华北",
    "amount": 130.75,
    "quantity": 5,
    "note": None,
}


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(url: str, *, method: str = "GET", payload: dict | None = None) -> tuple[int, bytes]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    with urlopen(Request(url, data=data, headers=headers, method=method), timeout=5) as response:
        return response.status, response.read()


def wait_for_server(process: subprocess.Popen, url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页服务提前退出：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            status, _ = request(url)
            if status == 200:
                return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待网页服务超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def start_server(database: Path, scratch: Path) -> tuple[subprocess.Popen, str, Path]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    log_path = scratch / "web.log"
    environment = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "SQLITE_SCOUT_DATA_DIR": str(scratch / "app-data"),
    }
    with log_path.open("w", encoding="utf-8") as log_file:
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
    wait_for_server(process, base_url + "/", log_path)
    return process, base_url, log_path


def stop_server(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def record_url(base_url: str) -> str:
    query = urlencode({"key": json.dumps(RECORD_KEY, ensure_ascii=False)})
    return f"{base_url}/api/record/orders?{query}"


def verify_database(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        actual = dict(
            zip(
                EXPECTED_VALUES,
                connection.execute(
                    "SELECT region, amount, quantity, note FROM orders WHERE order_id = ?",
                    (RECORD_KEY["order_id"],),
                ).fetchone(),
            )
        )
    assert actual == EXPECTED_VALUES, f"独立 SQLite 查询结果不符：{actual!r}"


def verify_http_flow(base_url: str, database: Path) -> None:
    status, page = request(base_url + "/")
    assert status == 200 and b"record-editor" in page, "记录详情页未包含编辑界面"

    status, body = request(record_url(base_url))
    assert status == 200
    detail = json.loads(body)
    assert detail["can_edit"] is True, "真实示例记录没有显示可编辑"
    assert detail["values"]["order_id"] == RECORD_KEY["order_id"]

    status, body = request(
        base_url + "/api/change-sql/record/orders",
        method="POST",
        payload={"action": "update", "key": RECORD_KEY, "changes": CHANGES},
    )
    assert status == 200
    preview = json.loads(body)
    differences = {difference["column"]: difference for difference in preview["differences"]}
    assert set(differences) == set(EXPECTED_VALUES), f"字段差异不符：{differences!r}"
    for column, expected in EXPECTED_VALUES.items():
        assert differences[column]["after"] == expected, f"{column} 的预览值不符"

    status, body = request(
        base_url + "/api/record/orders/update",
        method="POST",
        payload={"key": RECORD_KEY, "changes": CHANGES},
    )
    assert status == 200
    update = json.loads(body)
    assert update["affected_rows"] == 1, f"应影响一条记录，实际响应：{update!r}"

    status, body = request(record_url(base_url))
    assert status == 200
    updated_detail = json.loads(body)
    for column, expected in EXPECTED_VALUES.items():
        assert updated_detail["values"][column] == expected, f"详情页未返回更新后的 {column}"
    verify_database(database)


def verify_browser_flow(base_url: str, database: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("浏览器验证需要 Playwright，请先安装 playwright 和 Chromium。") from exc

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            page.goto(base_url, wait_until="networkidle")
            page.locator('.table-item[data-table="orders"]').click()
            page.locator("#data-table tbody .record-link").first.click()
            page.locator("#record-panel:not(.hidden)").wait_for()
            page.get_by_role("button", name="编辑记录").click()
            for column, value in CHANGES.items():
                page.locator(f'textarea[data-column="{column}"]').fill(value)

            page.get_by_role("button", name="预览变更").click()
            diff_body = page.locator("#record-update-diff-body")
            page.wait_for_function(
                "columns => { const text = (document.querySelector('#record-update-diff-body')?.textContent || '').toLowerCase(); "
                "return columns.every(column => text.includes(column.toLowerCase())); }",
                arg=list(EXPECTED_VALUES),
            )
            actual_differences = {}
            for row in diff_body.locator("tr").all():
                column = row.locator("th").evaluate("element => element.textContent").casefold()
                values = row.locator("td").all_inner_texts()
                actual_differences[column] = tuple(value.strip() for value in values)
            expected_differences = {
                "region": ("华东", "华北"),
                "amount": ("120.5", "130.75"),
                "quantity": ("2", "5"),
                "note": ("加急", "NULL"),
            }
            assert actual_differences == expected_differences, (
                f"页面字段差异不符：{actual_differences!r}"
            )
            page.get_by_role("button", name="确认并保存").click()

            page.locator("#record-fields").get_by_text("华北", exact=True).wait_for()
            notice = page.locator("#notice").inner_text()
            assert "1" in notice, f"页面没有清楚提示受影响记录：{notice!r}"
            verify_database(database)
        finally:
            browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="验证真实记录编辑接口和网页流程")
    parser.add_argument(
        "--require-browser",
        action="store_true",
        help="通过 Playwright 操作记录详情页完成编辑并验证落盘",
    )
    args = parser.parse_args()

    scratch_parent = ROOT / ".tmp"
    scratch_parent.mkdir(exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="row-editor-", dir=scratch_parent) as temp_dir:
            scratch = Path(temp_dir)
            database = scratch / "orders.sqlite"
            shutil.copyfile(SOURCE_DATABASE, database)
            process, base_url, _log_path = start_server(database, scratch)
            try:
                if args.require_browser:
                    verify_browser_flow(base_url, database)
                else:
                    verify_http_flow(base_url, database)
            finally:
                stop_server(process)
    finally:
        try:
            scratch_parent.rmdir()
        except OSError:
            pass

    flow = "浏览器页面" if args.require_browser else "HTTP 页面接口"
    print(f"记录编辑真实冒烟通过：{flow}完成预览、确认 UPDATE 和独立 SQLite 落盘复查。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
