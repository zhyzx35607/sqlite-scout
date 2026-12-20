#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
OUTPUT_DIR="${TMPDIR:-/tmp}/sqlite-scout-stats-plan-recovery"
mkdir -p -- "$OUTPUT_DIR"

export SQLITE_SCOUT_STATS_PLAN_ROOT="$ROOT"
export SQLITE_SCOUT_STATS_PLAN_OUTPUT="$OUTPUT_DIR"

python3 - <<'PY'
from __future__ import annotations

import csv
import json
import math
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen


ROOT = Path(os.environ["SQLITE_SCOUT_STATS_PLAN_ROOT"])
OUTPUT_DIR = Path(os.environ["SQLITE_SCOUT_STATS_PLAN_OUTPUT"])
sys.path.insert(0, str(ROOT / "scripts"))
from stats_plan_recovery_diagnostics import SmokeFailure, run_logged, save_screenshot, write_failure_log


TABLE = "stats_fixture"
QUERY = "SELECT id, category, amount FROM stats_fixture WHERE category = 'alpha'"
FAILURE_STAGE = "初始化"
CSV_HEADERS = [
    "表",
    "总行数",
    "字段",
    "声明类型",
    "SQLite 亲和类型",
    "实际类型",
    "空值数",
    "空值比例",
    "唯一值数",
    "最小值",
    "最大值",
    "常见值",
]


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def wait_for_server(process: subprocess.Popen[bytes], url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                "网页进程提前退出：\n" + log_path.read_text(encoding="utf-8", errors="replace")
            )
        try:
            with urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(
        "等待网页启动超时：\n" + log_path.read_text(encoding="utf-8", errors="replace")
    )


def numeric_value(value: str, affinity: str):
    if value == "":
        return None
    if affinity == "INTEGER":
        try:
            return int(value)
        except ValueError:
            pass
    try:
        return float(value)
    except ValueError:
        return value


def read_and_verify_csv(path: Path) -> tuple[dict, list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == CSV_HEADERS, reader.fieldnames
        rows = list(reader)

    assert len(rows) == 3, rows
    assert {row["字段"] for row in rows} == {"id", "category", "amount"}, rows
    assert {int(row["总行数"]) for row in rows} == {7}, rows
    by_name = {row["字段"]: row for row in rows}
    expected = {
        "id": ("INTEGER", "INTEGER", "integer", 0, 0.0, 7, "1", "7", []),
        "category": (
            "TEXT", "TEXT", "text", 2, 2 / 7, 2, "", "",
            [{"value": "alpha", "count": 3}, {"value": "beta", "count": 2}],
        ),
        "amount": ("INTEGER", "INTEGER", "integer", 2, 2 / 7, 3, "10", "40", []),
    }
    profile_columns = []
    for name, (declared_type, affinity, observed, null_count, null_ratio, unique_count,
               minimum, maximum, common_values) in expected.items():
        row = by_name[name]
        assert row["声明类型"] == declared_type, row
        assert row["SQLite 亲和类型"] == affinity, row
        assert row["实际类型"] == observed, row
        assert int(row["空值数"]) == null_count, row
        assert math.isclose(float(row["空值比例"]), null_ratio, rel_tol=1e-12), row
        assert int(row["唯一值数"]) == unique_count, row
        assert row["最小值"] == minimum, row
        assert row["最大值"] == maximum, row
        assert json.loads(row["常见值"]) == common_values, row
        profile_columns.append(
            {
                "name": name,
                "type": declared_type,
                "declared_type": declared_type,
                "affinity": affinity,
                "observed_types": [observed],
                "null_count": null_count,
                "null_ratio": float(row["空值比例"]),
                "unique_count": unique_count,
                "min_value": numeric_value(row["最小值"], affinity),
                "max_value": numeric_value(row["最大值"], affinity),
                "common_values": common_values,
            }
        )

    profile = {"table": TABLE, "row_count": 7, "columns": profile_columns}
    return profile, rows


def stop_server(server: subprocess.Popen[bytes]) -> None:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def chromium_executable(chromium) -> Path:
    expected = Path(chromium.executable_path).expanduser()
    if expected.is_file():
        return expected

    cache_roots = []
    configured_cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured_cache and configured_cache != "0":
        cache_roots.append(Path(configured_cache).expanduser())
    if len(expected.parents) >= 3:
        cache_roots.append(expected.parents[2])

    browser_layouts = (
        "chromium-*/chrome-linux64/chrome",
        "chromium-*/chrome-linux/chrome",
        "chromium-*/chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        "chromium-*/chrome-win/chrome.exe",
        "chromium-*/chrome-win64/chrome.exe",
    )
    candidates = set()
    for cache_root in cache_roots:
        for layout in browser_layouts:
            candidates.update(path for path in cache_root.glob(layout) if path.is_file())
    if candidates:
        return max(
            candidates,
            key=lambda path: int(path.parents[1].name.removeprefix("chromium-")),
        )
    raise RuntimeError(
        f"Playwright Chromium 可执行文件不存在：{expected}；未在浏览器缓存中找到可用版本。"
    )


def main() -> int:
    (OUTPUT_DIR / "failure.log").unlink(missing_ok=True)
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "缺少 Playwright；请使用现有安装的 Playwright 和 Chromium 后重试。"
        ) from error

    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if item
    )
    with tempfile.TemporaryDirectory(
        prefix="sqlite-scout-stats-plan-", dir=os.environ.get("TMPDIR") or None
    ) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "stats.sqlite"
        csv_path = OUTPUT_DIR / "profile.csv"
        json_path = OUTPUT_DIR / "profile.json"
        field_screenshot = OUTPUT_DIR / "field-stats.png"
        plan_screenshot = OUTPUT_DIR / "query-plan.png"
        result_path = OUTPUT_DIR / "result.json"

        with sqlite3.connect(database) as connection:
            connection.execute(
                "CREATE TABLE stats_fixture (id INTEGER PRIMARY KEY, category TEXT, amount INTEGER)"
            )
            connection.executemany(
                "INSERT INTO stats_fixture (id, category, amount) VALUES (?, ?, ?)",
                [
                    (1, "alpha", 10),
                    (2, "alpha", 10),
                    (3, "beta", None),
                    (4, "beta", 30),
                    (5, None, 30),
                    (6, "alpha", 40),
                    (7, None, None),
                ],
            )

        command = [
            sys.executable,
            "-m",
            "sqlite_scout",
            "profile",
            str(database),
            "--table",
            TABLE,
            "--csv",
            str(csv_path),
        ]
        run_logged(
            command,
            cwd=ROOT,
            env=environment,
            log_path=OUTPUT_DIR / "field-statistics-cli.log",
            stage="字段统计 CLI",
        )
        profile, csv_rows = read_and_verify_csv(csv_path)
        json_path.write_text(
            json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        with sqlite3.connect(database) as connection:
            expected_plan = [
                {"id": int(row[0]), "parent": int(row[1]), "notused": int(row[2]), "detail": str(row[3])}
                for row in connection.execute(f"EXPLAIN QUERY PLAN {QUERY}").fetchall()
            ]
        expected_details = [step["detail"] for step in expected_plan]
        assert expected_details and any("SCAN stats_fixture" in detail for detail in expected_details), expected_plan

        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        log_path = OUTPUT_DIR / "server.log"
        with log_path.open("w", encoding="utf-8") as log_file:
            server = subprocess.Popen(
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
            try:
                global FAILURE_STAGE
                FAILURE_STAGE = "启动网页服务"
                wait_for_server(server, base_url, log_path)
                with sync_playwright() as playwright:
                    try:
                        executable = chromium_executable(playwright.chromium)
                        browser = playwright.chromium.launch(
                            headless=True,
                            executable_path=str(executable),
                        )
                    except PlaywrightError as error:
                        raise RuntimeError(f"无法启动已安装的 Chromium：{error}") from error
                    try:
                        FAILURE_STAGE = "字段统计浏览器页面验收"
                        browser_version = browser.version
                        page = browser.new_page(viewport={"width": 1440, "height": 1100})
                        console_errors: list[str] = []
                        page_errors: list[str] = []
                        server_errors: list[tuple[int, str]] = []
                        profile_requests: list[str] = []
                        page.on(
                            "console",
                            lambda message: console_errors.append(message.text)
                            if message.type == "error" else None,
                        )
                        page.on("pageerror", lambda error: page_errors.append(str(error)))
                        page.on(
                            "request",
                            lambda request: profile_requests.append(request.url)
                            if urlsplit(request.url).path.startswith("/api/profile") else None,
                        )
                        page.on(
                            "response",
                            lambda response: server_errors.append((response.status, response.url))
                            if response.status >= 500 else None,
                        )
                        page.goto(base_url, wait_until="networkidle")
                        page.locator('.table-item[data-table="stats_fixture"]').click()
                        page.wait_for_function(
                            "document.querySelector('#table-title').textContent === 'stats_fixture'"
                        )
                        page.locator("#open-profile").click()
                        page.locator("#profile-column:not([disabled])").wait_for()
                        page.wait_for_load_state("networkidle")
                        assert profile_requests == [], profile_requests
                        assert page.locator("#profile-table").count() == 0
                        assert page.locator("#profile-top").input_value() == "10"
                        assert page.locator("#profile-column option").evaluate_all(
                            "options => options.map(option => option.value)"
                        ) == ["id", "category", "amount"]

                        expected_fields = {
                            "id": (
                                ["id", "INTEGER", "integer", "7", "0", "0.0%", "7", "7", "1", "7"],
                                [str(value) for value in range(1, 8)],
                                ["integer · 1 次"] * 7,
                            ),
                            "category": (
                                ["category", "TEXT", "text", "7", "2", "28.6%", "5", "2", "—", "—"],
                                ["alpha", "beta"],
                                ["text · 3 次", "text · 2 次"],
                            ),
                            "amount": (
                                ["amount", "INTEGER", "integer", "7", "2", "28.6%", "5", "3", "10", "40"],
                                ["10", "30", "40"],
                                ["integer · 2 次", "integer · 2 次", "integer · 1 次"],
                            ),
                        }
                        for field, (expected_cells, expected_values, expected_counts) in expected_fields.items():
                            page.locator("#profile-column").select_option(field)
                            assert page.locator("#profile-table").count() == 0
                            request_count = len(profile_requests)
                            page.wait_for_load_state("networkidle")
                            assert len(profile_requests) == request_count
                            with page.expect_response(
                                lambda response: urlsplit(response.url).path == "/api/profile"
                            ) as profile_response:
                                page.locator("#analyze-profile").click()
                            assert profile_response.value.status == 200
                            assert parse_qs(urlsplit(profile_response.value.url).query) == {
                                "table": [TABLE], "column": [field], "top": ["10"],
                            }
                            payload = profile_response.value.json()
                            assert payload["row_count"] == 7
                            assert [column["name"] for column in payload["columns"]] == [field]
                            row = page.locator(f'#profile-table tbody tr[data-profile-field="{field}"]')
                            row.wait_for()
                            assert page.locator("#profile-table tbody tr[data-profile-field]").count() == 1
                            assert page.locator("#profile-row-count").inner_text() == "共 7 行"
                            displayed_cells = row.evaluate(
                                "row => [...row.cells].slice(0, 10).map(cell => cell.innerText.trim())"
                            )
                            assert displayed_cells == expected_cells, displayed_cells
                            assert row.locator(".profile-values li > span").all_text_contents() == expected_values
                            assert row.locator(".profile-values li > small").all_text_contents() == expected_counts

                        request_count = len(profile_requests)
                        page.locator("#profile-top").fill("1")
                        assert page.locator("#profile-table").count() == 0
                        page.wait_for_load_state("networkidle")
                        assert len(profile_requests) == request_count
                        with page.expect_response(
                            lambda response: urlsplit(response.url).path == "/api/profile"
                        ) as limited_response:
                            page.locator("#analyze-profile").click()
                        assert limited_response.value.status == 200
                        limited_column = limited_response.value.json()["columns"][0]
                        assert limited_column["common_values"] == payload["columns"][0]["common_values"][:1]
                        for key in ("null_count", "null_ratio", "non_null_count", "unique_count"):
                            assert limited_column[key] == payload["columns"][0][key]
                        page.wait_for_function(
                            "document.querySelectorAll('#profile-table .profile-values li').length === 1"
                        )
                        field_screenshot = field_screenshot.resolve()
                        save_screenshot(
                            page,
                            field_screenshot,
                            OUTPUT_DIR / "field-stats-recovery.png",
                            "保存字段统计浏览器截图",
                        )

                        FAILURE_STAGE = "查询计划浏览器页面验收"
                        page.locator("#sql-editor").fill(QUERY)
                        page.locator("#show-query-plan").click()
                        page.locator("#query-plan-view .query-plan").wait_for()
                        actual_plan = page.locator(
                            "#query-plan-view .plan-raw code"
                        ).all_text_contents()
                        assert actual_plan == expected_details, (
                            f"页面计划与 SQLite 原始计划不一致：{actual_plan!r} != {expected_details!r}"
                        )
                        assert any("SCAN stats_fixture" in detail for detail in actual_plan), actual_plan
                        plan_screenshot = plan_screenshot.resolve()
                        save_screenshot(
                            page,
                            plan_screenshot,
                            OUTPUT_DIR / "query-plan-recovery.png",
                            "保存查询计划浏览器截图",
                        )

                        assert not console_errors, console_errors
                        assert not page_errors, page_errors
                        assert not server_errors, server_errors
                    finally:
                        browser.close()
            finally:
                stop_server(server)

        result = {
            "status": "passed",
            "browser": f"Chromium {browser_version}",
            "table": TABLE,
            "row_count": profile["row_count"],
            "profile_csv_rows": len(csv_rows),
            "query": QUERY,
            "query_plan": expected_plan,
            "artifacts": {
                "profile_csv": str(csv_path),
                "profile_json": str(json_path),
                "field_stats_screenshot": str(field_screenshot),
                "query_plan_screenshot": str(plan_screenshot),
            },
        }
        result_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    print(f"通过：SQLite CLI 统计和 Chromium 页面验证完成。产物：{OUTPUT_DIR}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        stage = error.stage if isinstance(error, SmokeFailure) else FAILURE_STAGE
        failure_path = write_failure_log(OUTPUT_DIR, stage, error)
        print(f"验收失败，阶段：{stage}；完整诊断：{failure_path}", file=sys.stderr)
        raise
PY
