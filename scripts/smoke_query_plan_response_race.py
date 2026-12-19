#!/usr/bin/env python3
"""用真实 Chromium 验证迟到查询响应不会覆盖当前计划。"""

from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading

from werkzeug.serving import WSGIRequestHandler, make_server


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sqlite_scout.web import create_app


FIRST_SQL = "SELECT label FROM old_rows WHERE row_id = :row_id"
CURRENT_SQL = "SELECT label FROM current_rows WHERE label = :label"
EXPLAIN_SQL = "EXPLAIN QUERY PLAN SELECT label FROM old_rows WHERE row_id = 1"


class QuietRequestHandler(WSGIRequestHandler):
    def log(self, type: str, message: str, *args: object) -> None:
        return


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            "CREATE TABLE old_rows (row_id INTEGER PRIMARY KEY, label TEXT NOT NULL);"
            "INSERT INTO old_rows VALUES (1, 'older result'), (2, 'other result');"
            "CREATE TABLE current_rows (row_id INTEGER PRIMARY KEY, label TEXT NOT NULL);"
            "INSERT INTO current_rows VALUES (1, 'current result');"
            "CREATE INDEX idx_current_rows_label ON current_rows(label);"
        )


def direct_plan(database: Path, sql: str, parameters: dict[str, str]) -> list[str]:
    with sqlite3.connect(database) as connection:
        return [row[3] for row in connection.execute(f"EXPLAIN QUERY PLAN {sql}", parameters)]


def plan_details(payload: dict[str, object]) -> list[str]:
    query_plan = payload.get("query_plan")
    if not isinstance(query_plan, dict):
        return []
    steps = query_plan.get("steps", [])
    return [step["detail"] for step in steps]


def database_hash(database: Path) -> str:
    digest = hashlib.sha256()
    with database.open("rb") as database_file:
        for chunk in iter(lambda: database_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


async def verify_race(page, database: Path, sql: str, parameters: dict[str, str], result_text: str) -> None:
    hold = {"ready": asyncio.Event(), "release": asyncio.Event(), "payload": None, "request": None}
    await page.locator("#sql-editor").fill(sql)
    for name, value in parameters.items():
        await page.locator(f'#query-parameter-fields [data-query-parameter="{name}"]').fill(value)

    async def hold_next_query(route) -> None:
        response = await route.fetch()
        hold["request"] = route.request.post_data_json
        hold["payload"] = await response.json()
        if response.status != 200:
            hold["ready"].set()
            raise AssertionError(f"迟到的查询返回 HTTP {response.status}: {hold['payload']!r}")
        hold["ready"].set()
        await hold["release"].wait()
        await route.fulfill(response=response)

    await page.route("**/api/query", hold_next_query, times=1)
    await page.locator("#run-query").click()
    await asyncio.wait_for(hold["ready"].wait(), timeout=10)
    assert hold["request"] == {"sql": sql, "parameters": parameters, "page": 1, "page_size": 50}, hold["request"]
    late_payload = hold["payload"]
    assert isinstance(late_payload, dict), late_payload
    assert late_payload.get("sql") == sql, late_payload
    expected_late_plan = plan_details(late_payload)
    if sql.startswith("EXPLAIN QUERY PLAN "):
        assert expected_late_plan == [], late_payload
    else:
        expected_direct_plan = direct_plan(database, sql, parameters)
        assert expected_late_plan == expected_direct_plan, (expected_late_plan, expected_direct_plan)

    await page.locator("#sql-editor").fill(CURRENT_SQL)
    await page.locator('#query-parameter-fields [data-query-parameter="label"]').fill("current result")
    await page.locator("#show-query-plan").click()
    await page.locator("#query-plan-view .query-plan").wait_for()
    expected_current_plan = direct_plan(database, CURRENT_SQL, {"label": "current result"})
    current_plan_before = await page.locator("#query-plan-view .plan-raw code").all_text_contents()
    assert current_plan_before == expected_current_plan, (current_plan_before, expected_current_plan)

    hold["release"].set()
    await page.locator("#query-result-table").get_by_text(result_text, exact=False).wait_for()
    await page.locator("#query-result-status").wait_for(state="hidden")
    current_plan_after = await page.locator("#query-plan-view .plan-raw code").all_text_contents()
    print(
        f"迟到 SQL={sql!r}; payload_plan={expected_late_plan!r}; "
        f"current_plan_before={current_plan_before!r}; current_plan_after={current_plan_after!r}",
        flush=True,
    )
    assert current_plan_after == current_plan_before, (
        f"迟到的普通查询响应覆盖当前计划：{current_plan_before!r} -> {current_plan_after!r}"
    )
    assert result_text in await page.locator("#query-result-table").inner_text()


async def run_browser(base_url: str, database: Path) -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright；请安装 playwright Python 包。") from error

    console_errors: list[str] = []
    page_errors: list[str] = []
    api_errors: list[tuple[int, str]] = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.on(
                "response",
                lambda response: api_errors.append((response.status, response.url))
                if "/api/" in response.url and response.status >= 400
                else None,
            )
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.locator("#sql-editor").wait_for()
            await verify_race(page, database, FIRST_SQL, {"row_id": "1"}, "older result")
            await verify_race(page, database, EXPLAIN_SQL, {}, "old_rows")
            assert not console_errors, console_errors
            assert not page_errors, page_errors
            assert not api_errors, api_errors
        finally:
            await browser.close()


def main() -> int:
    tmp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    tmp_root.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(tmp_root)
    with tempfile.TemporaryDirectory(prefix="smoke-query-plan-race-", dir=tmp_root) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "race.sqlite"
        create_database(database)
        expected_hash = database_hash(database)
        os.environ["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        server = make_server(
            "127.0.0.1",
            0,
            create_app(database),
            threaded=True,
            request_handler=QuietRequestHandler,
        )
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            asyncio.run(run_browser(f"http://127.0.0.1:{server.server_port}", database))
        finally:
            server.shutdown()
            server_thread.join(timeout=5)
            server.server_close()
        assert database_hash(database) == expected_hash, "网页查询意外修改了只读测试数据库"
    print("通过：迟到的普通查询响应保留当前 SQL 查询计划。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
