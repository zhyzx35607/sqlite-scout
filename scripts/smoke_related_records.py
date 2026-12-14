#!/usr/bin/env python3
"""Exercise related-record navigation against a disposable SQLite database."""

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
import traceback
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
CUSTOMER_KEY = {"客户编号": "C101", "地区": "上海"}
MANUAL_COLUMNS = [
    {"record_column": "客户编号", "related_column": "legacy_customer_id"},
    {"record_column": "地区", "related_column": "legacy_customer_region"},
]


class BrowserUnavailable(RuntimeError):
    """Playwright or a usable Chromium installation is not available."""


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
            CREATE TABLE "legacy_orders" (
                "legacy_order_id" INTEGER PRIMARY KEY,
                "legacy_customer_id" TEXT NOT NULL,
                "legacy_customer_region" TEXT NOT NULL,
                "说明" TEXT NOT NULL
            );
            INSERT INTO "客户" VALUES ('C101', '上海', '林晓');
            INSERT INTO "客户" VALUES ('C102', '杭州', '周宁');
            INSERT INTO "订单明细" VALUES (5001, 1, '帆布包');
            INSERT INTO "订单明细" VALUES (5001, 2, '保温杯');
            INSERT INTO "legacy_orders" VALUES (8001, 'C101', '上海', '旧系统订单一');
            INSERT INTO "legacy_orders" VALUES (8002, 'C101', '上海', '旧系统订单二');
            '''
        )
        connection.executemany(
            'INSERT INTO "订单" VALUES (?, ?, ?, ?)',
            [
                (order_id, "C101", "上海", "已完成")
                for order_id in range(5001, 5028)
            ]
            + [
                (5998, None, None, "空客户外键"),
                (5999, "不存在的客户", "火星", "悬空客户外键"),
            ],
        )


def verify_fixture(path: Path) -> dict[str, Any]:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
        connection.execute("PRAGMA query_only=ON")
        integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
        assert integrity == "ok", f"fixture integrity_check failed: {integrity}"
        assert connection.execute('SELECT count(*) FROM "订单"').fetchone()[0] == 29
        assert connection.execute(
            'SELECT count(*) FROM "订单" WHERE "客户编号" IS NULL AND "客户地区" IS NULL'
        ).fetchone()[0] == 1
        assert connection.execute(
            'SELECT count(*) FROM "订单" WHERE "订单号"=5999'
        ).fetchone()[0] == 1
        assert connection.execute('SELECT count(*) FROM "订单明细"').fetchone()[0] == 2
        assert connection.execute('SELECT count(*) FROM "legacy_orders"').fetchone()[0] == 2
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        assert len(violations) == 1, f"expected one dangling foreign key, found {len(violations)}"
    return {"integrity_check": integrity, "foreign_key_violations": 1}


def request_json(url: str, *, method: str = "GET", payload: dict[str, Any] | None = None):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=6) as response:
            raw = response.read()
            status = response.status
    except HTTPError as error:
        raw = error.read()
        status = error.code
    return status, json.loads(raw.decode("utf-8"))


def wait_for_server(process: subprocess.Popen, url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"web process exited early:\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            with urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (HTTPError, URLError, TimeoutError, OSError):
            time.sleep(0.2)
    raise RuntimeError(f"timed out waiting for web server:\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def start_server(database: Path, run_dir: Path, stage: str) -> tuple[subprocess.Popen, str, Path, Any, list[str]]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    log_path = run_dir / f"server-{stage}.log"
    command = [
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
    log_file = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_for_server(process, base_url + "/", log_path)
    except Exception:
        stop_server((process, base_url, log_path, log_file, command))
        raise
    return process, base_url, log_path, log_file, command


def stop_server(server: tuple[subprocess.Popen, str, Path, Any, list[str]] | None) -> None:
    if server is None:
        return
    process, _url, _log_path, log_file, _command = server
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log_file.close()


def api_get(base_url: str, path: str) -> dict[str, Any]:
    status, payload = request_json(base_url + path)
    assert status == 200, f"GET {path} failed ({status}): {payload}"
    return payload


def record_payload(base_url: str, table: str, key: dict[str, Any]) -> dict[str, Any]:
    query = urlencode({"key": json.dumps(key, ensure_ascii=False)})
    return api_get(base_url, f"/api/record/{quote(table, safe='')}?{query}")


def related_payload(
    base_url: str, table: str, key: dict[str, Any], relation_id: str, *, page: int = 1, page_size: int = 25
) -> dict[str, Any]:
    query = urlencode(
        {
            "key": json.dumps(key, ensure_ascii=False),
            "relation": relation_id,
            "page": page,
            "page_size": page_size,
        }
    )
    return api_get(base_url, f"/api/related/{quote(table, safe='')}?{query}")


def find_relation(record: dict[str, Any], *, table: str, direction: str, source: str = "database") -> dict[str, Any]:
    return next(
        relation
        for relation in record["relationships"]
        if relation["table"] == table
        and relation["direction"] == direction
        and relation.get("source", "database") == source
    )


def verify_api(base_url: str, operations: list[dict[str, Any]]) -> None:
    order = record_payload(base_url, "订单", {"订单号": 5001})
    outgoing = find_relation(order, table="客户", direction="outgoing")
    assert outgoing["count"] == 1
    assert outgoing["columns"] == [
        {"record_column": "客户编号", "related_column": "客户编号"},
        {"record_column": "客户地区", "related_column": "地区"},
    ]
    customer = related_payload(base_url, "订单", {"订单号": 5001}, outgoing["id"])
    assert customer["total"] == 1 and customer["rows"][0]["姓名"] == "林晓"

    incoming = find_relation(order, table="订单明细", direction="incoming")
    items = related_payload(base_url, "订单", {"订单号": 5001}, incoming["id"])
    assert items["total"] == 2
    assert {row["商品"] for row in items["rows"]} == {"帆布包", "保温杯"}

    customer_record = record_payload(base_url, "客户", CUSTOMER_KEY)
    orders = find_relation(customer_record, table="订单", direction="incoming")
    assert orders["count"] == 27
    order_page = related_payload(base_url, "客户", CUSTOMER_KEY, orders["id"], page_size=25)
    assert order_page["total"] == 27 and order_page["pages"] == 2
    assert order_page["page"] == 1 and len(order_page["rows"]) == 25
    second_page = related_payload(base_url, "客户", CUSTOMER_KEY, orders["id"], page=2, page_size=25)
    assert second_page["page"] == 2 and len(second_page["rows"]) == 2
    assert {row["订单号"] for row in second_page["rows"]} == {5026, 5027}
    operations.extend(
        [
            {"source": "api", "action": "inspect composite outgoing foreign key", "result": "order 5001 resolves to customer C101/上海"},
            {"source": "api", "action": "inspect incoming order items", "result": "order 5001 has both item rows"},
            {"source": "api", "action": "paginate incoming orders", "result": "customer C101/上海 has 27 orders over pages of 25 and 2"},
        ]
    )

    for order_id, expected_status in ((5998, "空客户外键"), (5999, "悬空客户外键")):
        bad_order = record_payload(base_url, "订单", {"订单号": order_id})
        assert bad_order["values"]["订单状态"] == expected_status
        foreign_key = find_relation(bad_order, table="客户", direction="outgoing")
        assert foreign_key["count"] == 0
        result = related_payload(base_url, "订单", {"订单号": order_id}, foreign_key["id"])
        assert result["total"] == 0 and result["rows"] == []
    assert order["values"]["客户编号"] == "C101"
    assert record_payload(base_url, "订单", {"订单号": 5998})["values"]["客户编号"] is None
    operations.extend(
        [
            {"source": "api", "action": "inspect NULL foreign key", "result": "order 5998 retains NULL and resolves to no related records"},
            {"source": "api", "action": "inspect dangling foreign key", "result": "order 5999 resolves to an empty customer result"},
        ]
    )


def configure_manual_relation_api(base_url: str, operations: list[dict[str, Any]]) -> None:
    status, payload = request_json(
        base_url + "/api/related/config",
        method="POST",
        payload={"table": "客户", "related_table": "legacy_orders", "columns": MANUAL_COLUMNS},
    )
    assert status == 200, f"manual relation configuration failed ({status}): {payload}"
    relation = payload["relation"]
    assert relation["id"].startswith("manual:")
    operations.append(
        {"source": "api-fallback", "action": "configure composite manual relation", "result": "customer C101/上海 maps to legacy_orders"}
    )


def verify_manual_persistence(base_url: str, operations: list[dict[str, Any]], *, after_restart: bool) -> dict[str, Any]:
    customer = record_payload(base_url, "客户", CUSTOMER_KEY)
    relation = find_relation(customer, table="legacy_orders", direction="outgoing", source="manual")
    assert relation["count"] == 2
    result = related_payload(base_url, "客户", CUSTOMER_KEY, relation["id"], page=2, page_size=1)
    assert result["total"] == 2 and result["pages"] == 2 and result["page"] == 2
    assert result["rows"][0]["legacy_order_id"] == 8002
    assert result["query"]["parameters"] == ["C101", "上海", 1, 1]
    operations.append(
        {
            "source": "api",
            "action": "verify manual relation after server restart" if after_restart else "verify manual relation",
            "result": "two legacy rows match the composite customer key; page two returns 8002",
        }
    )
    return {"id": relation["id"], "matching_rows": relation["count"], "persisted_after_restart": after_restart}


def verify_browser(
    base_url: str,
    screenshot_path: Path,
    browser_executable: Path | None,
    operations: list[dict[str, Any]],
) -> None:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise BrowserUnavailable(f"Playwright is not installed: {error}") from error

    playwright = sync_playwright().start()
    browser = None
    try:
        launch_options: dict[str, Any] = {"headless": True}
        if browser_executable is not None:
            launch_options["executable_path"] = str(browser_executable)
        try:
            browser = playwright.chromium.launch(**launch_options)
        except PlaywrightError as error:
            raise BrowserUnavailable(f"Chromium could not launch: {error}") from error

        page = browser.new_page()
        browser_errors: list[str] = []
        page.on("console", lambda message: browser_errors.append(f"console: {message.text}") if message.type == "error" else None)
        page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
        page.on(
            "response",
            lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}")
            if response.status >= 500
            else None,
        )
        page.goto(base_url, wait_until="networkidle")
        assert page.locator('html[lang="zh-CN"]').count() == 1
        assert "只读模式" in page.locator(".readonly-badge").inner_text()

        page.locator('.table-item[data-table="订单"]').click()
        order_row = page.locator("#data-table tbody tr").filter(has_text="5001")
        order_row.locator(".record-link").click()
        page.locator("#record-title").get_by_text("订单 · 记录详情").wait_for()
        customer_relation = page.locator("#record-relations .relationship-link").filter(has_text="客户")
        assert "客户编号 → 客户编号" in customer_relation.inner_text()
        assert "客户地区 → 地区" in customer_relation.inner_text()
        customer_relation.click()
        page.locator("#related-title").get_by_text("客户").wait_for()
        page.locator("#related-table tbody tr").filter(has_text="林晓").locator(".record-link").click()
        page.locator("#record-title").get_by_text("客户 · 记录详情").wait_for()
        incoming_orders = page.locator("#record-relations .relationship-link").filter(has_text="订单")
        incoming_orders.get_by_text("27 条记录").wait_for()
        incoming_orders.click()
        page.locator("#related-title").get_by_text("订单").wait_for()
        page.locator("#related-count").get_by_text("27 条记录").wait_for()
        assert page.locator("#related-page-label").inner_text() == "第 1 / 2 页"
        page.locator("#related-next-page").click()
        page.locator("#related-page-label").get_by_text("第 2 / 2 页").wait_for()
        assert page.locator("#related-table tbody tr").count() == 2
        assert "5026" in page.locator("#related-table").inner_text()
        assert "5027" in page.locator("#related-table").inner_text()
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screenshot_path), full_page=True)
        operations.append(
            {"source": "browser", "action": "navigate through composite FK and paginate incoming orders", "result": "27 related orders display as two pages; screenshot saved"}
        )

        page.locator("#related-table tbody tr").filter(has_text="5027").locator(".record-link").click()
        page.locator("#record-title").get_by_text("订单 · 记录详情").wait_for()
        page.locator("#record-back").click()
        page.locator("#related-page-label").get_by_text("第 2 / 2 页").wait_for()
        page.locator("#related-back").click()
        page.locator("#record-title").get_by_text("客户 · 记录详情").wait_for()
        page.locator("#record-back").click()
        page.locator("#related-title").get_by_text("客户").wait_for()
        page.locator("#related-back").click()
        page.locator("#record-title").get_by_text("订单 · 记录详情").wait_for()
        item_relation = page.locator("#record-relations .relationship-link").filter(has_text="订单明细")
        item_relation.get_by_text("2 条记录").wait_for()
        item_relation.click()
        page.locator("#related-title").get_by_text("订单明细").wait_for()
        assert "帆布包" in page.locator("#related-table").inner_text()
        assert "保温杯" in page.locator("#related-table").inner_text()
        page.locator("#related-back").click()
        page.locator("#record-title").get_by_text("订单 · 记录详情").wait_for()
        page.locator("#record-back").click()
        page.locator('.table-item[data-table="订单"]').wait_for()

        # Capture a real table-browser state before following a record link.
        # The matching 27 orders span two pages, and descending order makes
        # page two contain 5002 then 5001 so both page and row position can be
        # checked after returning from the related customer record.
        page.locator("#table-search-keyword").fill("C101")
        page.locator("#filter-sort-column").select_option(label="订单号")
        page.locator("#filter-sort-direction").select_option(value="desc")
        page.locator("#apply-row-filter").click()
        page.locator("#table-meta").get_by_text("符合条件 27 行").wait_for()
        assert page.locator("#page-label").inner_text() == "第 1 / 2 页"
        page.locator("#next-page").click()
        page.locator("#page-label").get_by_text("第 2 / 2 页").wait_for()
        assert page.locator("#data-table tbody tr").count() == 2
        assert page.locator("#data-table tbody tr").nth(0).locator("td").nth(0).inner_text().strip() == "5002"
        assert page.locator("#data-table tbody tr").nth(1).locator("td").nth(0).inner_text().strip() == "5001"

        page.locator("#data-table tbody tr").nth(0).locator(".record-link").click()
        page.locator("#record-title").get_by_text("订单 · 记录详情").wait_for()
        customer_relation = page.locator("#record-relations .relationship-link").filter(has_text="客户")
        assert "客户编号 → 客户编号" in customer_relation.inner_text()
        assert "客户地区 → 地区" in customer_relation.inner_text()
        customer_relation.click()
        page.locator("#related-title").get_by_text("客户").wait_for()
        assert page.locator("#related-table tbody tr").count() == 1
        page.locator("#related-table tbody tr").locator(".record-link").click()
        page.locator("#record-title").get_by_text("客户 · 记录详情").wait_for()
        page.locator("#record-back").click()
        page.locator("#related-title").get_by_text("客户").wait_for()
        page.locator("#related-back").click()
        page.locator("#record-title").get_by_text("订单 · 记录详情").wait_for()
        page.locator("#record-back").click()
        page.locator(".table-item[data-table=\"订单\"]").wait_for()
        page.locator("#table-search-keyword").wait_for()
        assert page.locator("#table-search-keyword").input_value() == "C101"
        assert page.locator("#filter-sort-column").input_value() == "订单号"
        assert page.locator("#filter-sort-direction").input_value() == "desc"
        assert page.locator("#page-label").inner_text() == "第 2 / 2 页"
        restored_rows = page.locator("#data-table tbody tr")
        assert restored_rows.count() == 2
        assert restored_rows.nth(0).locator("td").nth(0).inner_text().strip() == "5002"
        assert restored_rows.nth(1).locator("td").nth(0).inner_text().strip() == "5001"
        operations.append(
            {
                "source": "browser",
                "action": "restore filtered, sorted, paginated order table after order-to-customer navigation",
                "result": "search C101, descending order-number sort, page 2, and row position 5002/5001 are restored",
            }
        )

        page.locator("#reset-row-filter").click()
        page.locator("#table-meta").get_by_text("符合条件 29 行").wait_for()
        page.locator("#table-search-keyword").fill("空客户外键")
        page.locator("#table-search-keyword").press("Enter")
        null_order = page.locator("#data-table tbody tr").filter(has_text="5998")
        null_order.wait_for()
        assert null_order.locator(".foreign-key-link").count() == 0
        assert "NULL" in null_order.inner_text()
        page.locator("#table-search-keyword").fill("悬空客户外键")
        page.locator("#table-search-keyword").press("Enter")
        dangling = page.locator("#data-table tbody tr").filter(has_text="5999")
        dangling.wait_for()
        dangling.locator('.foreign-key-link[aria-label^="通过 客户编号"]').click()
        page.locator("#related-title").get_by_text("客户").wait_for()
        page.locator("#related-count").get_by_text("0 条记录").wait_for()
        page.locator("#related-table").get_by_text("没有匹配的关联记录").wait_for()
        operations.append(
            {"source": "browser", "action": "inspect NULL and dangling foreign keys", "result": "NULL has no link; dangling customer opens an empty result"}
        )

        page.locator("#related-back").click()
        page.locator("#table-search-keyword").wait_for(state="visible")
        page.locator("#table-search-keyword").fill("")
        page.locator("#table-search-keyword").press("Enter")
        page.locator('.table-item[data-table="客户"]').click()
        page.locator("#data-table tbody tr").filter(has_text="林晓").locator(".record-link").click()
        page.locator("#record-title").get_by_text("客户 · 记录详情").wait_for()
        page.locator("#manual-related-table").select_option(value="legacy_orders")
        page.locator(".record-field-choice").nth(0).select_option(label="客户编号")
        page.locator(".related-field-choice").nth(0).select_option(label="legacy_customer_id")
        page.locator("#add-field-pair").click()
        page.locator(".record-field-choice").nth(1).select_option(label="地区")
        page.locator(".related-field-choice").nth(1).select_option(label="legacy_customer_region")
        page.locator('#manual-relation-form button[type="submit"]').click()
        page.locator("#notice").get_by_text("手动关联已保存在本机配置中。", exact=True).wait_for()
        manual_relation = page.locator("#record-relations .relationship-link").filter(has_text="legacy_orders")
        manual_relation.get_by_text("2 条记录").wait_for()
        assert "手动" in manual_relation.inner_text()
        manual_relation.click()
        page.locator("#related-title").get_by_text("legacy_orders").wait_for()
        page.locator("#related-count").get_by_text("2 条记录").wait_for()
        assert "8001" in page.locator("#related-table").inner_text()
        assert "8002" in page.locator("#related-table").inner_text()
        operations.append(
            {"source": "browser", "action": "configure and browse a composite manual relationship", "result": "customer C101/上海 maps to both legacy_orders rows and is saved in the sidecar"}
        )
        assert not browser_errors, "browser console/page errors or HTTP 5xx: " + "; ".join(browser_errors)
    finally:
        if browser is not None:
            browser.close()
        playwright.stop()


def verify_readonly_database(database: Path, expected_hash: str) -> dict[str, Any]:
    actual_hash = digest(database)
    assert actual_hash == expected_hash, "the source database SHA-256 changed during the smoke run"
    uri = database.as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.execute("PRAGMA query_only=ON")
        integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
        assert integrity == "ok", f"final integrity_check failed: {integrity}"
        assert connection.execute('SELECT count(*) FROM "订单"').fetchone()[0] == 29
        try:
            connection.execute('UPDATE "订单" SET "订单状态"="changed" WHERE "订单号"=5001')
        except sqlite3.OperationalError:
            write_rejected = True
        else:
            write_rejected = False
        assert write_rejected, "read-only fixture unexpectedly accepted a write"
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        assert len(violations) == 1
    assert digest(database) == expected_hash, "read-only check changed the database bytes"
    return {
        "sha256_before": expected_hash,
        "sha256_after": actual_hash,
        "unchanged": actual_hash == expected_hash,
        "read_only_write_rejected": True,
        "integrity_check": integrity,
        "foreign_key_violations": len(violations),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="End-to-end related-record navigation smoke test")
    parser.add_argument(
        "--allow-browser-skip",
        action="store_true",
        help="allow the smoke test to pass without browser checks when Playwright/Chromium is unavailable",
    )
    parser.add_argument(
        "--require-browser",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--artifact-dir", type=Path, help="directory under which a unique run artifact folder is created")
    parser.add_argument("--output", type=Path, help="JSONL operation log path")
    parser.add_argument("--screenshot", type=Path, help="related-record pagination screenshot path")
    parser.add_argument("--verification", type=Path, help="JSON verification artifact path")
    parser.add_argument("--browser-executable", type=Path, help="Chromium executable to use")
    args = parser.parse_args()

    browser_executable = args.browser_executable
    if browser_executable is None and os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
        browser_executable = Path(os.environ["PLAYWRIGHT_CHROMIUM_EXECUTABLE"])
    if browser_executable is not None and not browser_executable.is_file():
        raise FileNotFoundError(f"Chromium executable does not exist: {browser_executable}")

    artifact_root = args.artifact_dir or Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    artifact_root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="sqlite-scout-related-records-", dir=artifact_root))
    database = run_dir / "fixture.sqlite3"
    screenshot_path = args.screenshot or run_dir / "related-records.png"
    output_path = args.output or run_dir / "operations.jsonl"
    verification_path = args.verification or run_dir / "verification.json"
    operations: list[dict[str, Any]] = []
    verification: dict[str, Any] = {
        "status": "running",
        "run_directory": str(run_dir),
        "database": str(database),
        "screenshot": None,
        "operations_log": str(output_path),
    }
    server = None
    require_browser_failure = False

    try:
        create_fixture(database)
        verification["fixture"] = verify_fixture(database)
        initial_hash = digest(database)
        verification["database_sha256_before"] = initial_hash

        server = start_server(database, run_dir, "initial")
        process, base_url, _log, _log_file, command = server
        verification["cli_command"] = command
        operations.append({"source": "cli", "action": "start local app with temporary fixture", "result": "server ready", "command": command})
        verify_api(base_url, operations)

        try:
            verify_browser(base_url, screenshot_path, browser_executable, operations)
            verification["browser"] = {"status": "passed", "screenshot": str(screenshot_path)}
            verification["screenshot"] = str(screenshot_path)
        except BrowserUnavailable as error:
            verification["browser"] = {"status": "skipped", "reason": str(error)}
            operations.append({"source": "browser", "action": "run Chromium checks", "result": "skipped", "reason": str(error)})
            print(f"Browser checks skipped: {error}", file=sys.stderr)
            if not args.allow_browser_skip:
                require_browser_failure = True
            configure_manual_relation_api(base_url, operations)

        if verification.get("browser", {}).get("status") == "passed":
            verification["manual_relation_before_restart"] = verify_manual_persistence(base_url, operations, after_restart=False)
        else:
            # The fallback path above configures the relationship through the API.
            verification["manual_relation_before_restart"] = verify_manual_persistence(base_url, operations, after_restart=False)

        stop_server(server)
        server = None
        restarted_server = start_server(database, run_dir, "restarted")
        server = restarted_server
        _, restarted_url, _restart_log, _restart_handle, restart_command = restarted_server
        operations.append({"source": "cli", "action": "restart app against the same fixture", "result": "server ready", "command": restart_command})
        verification["manual_relation_after_restart"] = verify_manual_persistence(restarted_url, operations, after_restart=True)
        verification["database"] = verify_readonly_database(database, initial_hash)
        operations.append(
            {
                "source": "sqlite",
                "action": "verify source integrity, read-only behavior, and SHA-256",
                "result": "integrity_check=ok; write rejected; database bytes unchanged",
                "sha256": initial_hash,
                "foreign_key_violations": verification["database"]["foreign_key_violations"],
            }
        )
        verification["manual_config_sidecar"] = str(database.with_name(database.name + ".sqlite-scout.json"))
        verification["status"] = "failed" if require_browser_failure else "passed"
    except Exception as error:
        verification["status"] = "failed"
        verification["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        stop_server(server)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in operations),
            encoding="utf-8",
        )
        verification["operation_count"] = len(operations)
        verification_path.parent.mkdir(parents=True, exist_ok=True)
        verification_path.write_text(json.dumps(verification, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Related-record smoke {verification['status']}; recorded {len(operations)} operations.")
    print(f"Artifacts: {run_dir}")
    print(f"Operation log: {output_path}")
    print(f"Verification: {verification_path}")
    if verification.get("screenshot"):
        print(f"Screenshot: {screenshot_path}")
    if require_browser_failure:
        print("Browser checks could not run; pass --allow-browser-skip to accept an API-only run.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"Related-record smoke failed ({type(error).__name__}): {error!r}", file=sys.stderr)
        traceback.print_exc()
        raise SystemExit(1)
