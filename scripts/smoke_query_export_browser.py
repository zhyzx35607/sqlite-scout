#!/usr/bin/env python3
"""启动真实 SQLite Scout，用 Chromium 下载并回读三种查询结果文件。"""

from __future__ import annotations

import csv
import json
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
SQL = 'SELECT "姓名", "编号", "备注" FROM "同事" WHERE "编号" <= :上限 ORDER BY "编号"'
COLUMNS = ["姓名", "编号", "备注"]


def wait_for_server(process: subprocess.Popen, url: str, log: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        try:
            with urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"网页服务未启动：\n{log.read_text(encoding='utf-8', errors='replace')}")


def check_download(path: Path, rows: list[list], output_format: str) -> None:
    if output_format == "csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            actual = list(csv.reader(handle))
        expected = [["" if value is None else str(value) for value in row] for row in rows]
        assert actual == [COLUMNS, *expected], "CSV 列顺序、中文、换行或空值与 SQLite 不一致"
    elif output_format == "json":
        assert json.loads(path.read_text(encoding="utf-8")) == {"columns": COLUMNS, "rows": rows}
    else:
        expected = ["| 姓名 | 编号 | 备注 |", "| --- | --- | --- |"]
        if rows:
            expected += ["| 林小雨 | 1 | 上海<br>第二行 \\| &lt;同事&gt; |", "| 周宁 | 2 | NULL |"]
            expected += [f"| 同事{number} | {number} | 记录 {number} |" for number in range(3, 605)]
        assert path.read_text(encoding="utf-8").splitlines() == expected, "Markdown 内容与 SQLite 不一致"


def main() -> int:
    from playwright.sync_api import expect, sync_playwright

    temporary_root = ROOT / ".tmp" / "query-export-browser"
    temporary_root.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(temporary_root)
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".tmp" / "ms-playwright"))
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    with tempfile.TemporaryDirectory(prefix="run-", dir=temporary_root) as temporary:
        scratch = Path(temporary)
        database = scratch / "同事.sqlite"
        with sqlite3.connect(database) as connection:
            connection.execute('CREATE TABLE "同事" ("编号" INTEGER, "姓名" TEXT, "备注" TEXT)')
            connection.executemany('INSERT INTO "同事" VALUES (?, ?, ?)', [
                (1, "林小雨", "上海\n第二行 | <同事>"), (2, "周宁", None),
                *[(number, f"同事{number}", f"记录 {number}") for number in range(3, 605)],
            ])
            expected_rows = [list(row) for row in connection.execute(SQL, {"上限": 604})]

        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        environment["TMPDIR"] = str(scratch)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        base_url = f"http://127.0.0.1:{port}"
        log_path = scratch / "server.log"
        with log_path.open("w", encoding="utf-8") as log:
            server = subprocess.Popen([
                sys.executable, "-m", "sqlite_scout", "open", str(database),
                "--host", "127.0.0.1", "--port", str(port), "--no-browser",
            ], cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT)
            try:
                wait_for_server(server, base_url, log_path)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(headless=True)
                    try:
                        page = browser.new_page(accept_downloads=True)
                        page.goto(base_url, wait_until="networkidle")
                        expect(page.locator("#download-csv")).to_be_disabled()
                        for upper_limit, rows in ((604, expected_rows), (0, [])):
                            page.locator("#sql-editor").fill(SQL)
                            parameter = page.locator('[data-query-parameter="上限"]')
                            parameter.fill(str(upper_limit))
                            with page.expect_response("**/api/query") as query_response:
                                page.locator("#run-query").click()
                            assert query_response.value.ok, query_response.value.text()
                            expect(page.locator("#download-csv")).to_be_enabled()
                            assert page.locator("#query-result-table thead th").all_text_contents() == COLUMNS
                            if rows:
                                expect(page.locator("#query-result-table tbody tr")).to_have_count(50)
                                expect(page.locator("#query-result-meta")).to_contain_text("本页 50 行")
                            else:
                                expect(page.locator("#query-result")).to_contain_text("查询没有返回数据")

                            # 草稿和参数变更后，导出仍使用页面中最近一次成功执行的查询。
                            parameter.fill("1")
                            page.locator("#sql-editor").fill("SELECT '尚未执行的草稿' AS 草稿")
                            for output_format, suffix in (("csv", "csv"), ("json", "json"), ("markdown", "md")):
                                page.locator(f"#download-{output_format}").click()
                                expect(page.locator("#query-export-row-count")).to_have_text(f"{len(rows)} 行")
                                expect(page.locator("#query-export-filename")).to_have_text(f"query.{suffix}")
                                expect(page.locator("#query-export-location")).to_contain_text(f"query.{suffix}")
                                expect(page.locator("#query-export-sql")).to_have_text(SQL)
                                expect(page.locator("#query-export-parameters")).to_contain_text(str(upper_limit))
                                with page.expect_download() as downloaded:
                                    page.locator("#query-export-confirm").click()
                                download = downloaded.value
                                assert download.failure() is None
                                assert download.suggested_filename == f"query.{suffix}"
                                destination = scratch / f"{upper_limit}-query.{suffix}"
                                download.save_as(destination)
                                check_download(destination, rows, output_format)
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

    print("通过：真实 Chromium 已下载并回读 604 行及空结果的 CSV、JSON、Markdown，列顺序、中文、NULL、换行与 SQLite 一致；预览显示当前查询、行数、文件名和位置。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
