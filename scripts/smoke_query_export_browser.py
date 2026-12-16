#!/usr/bin/env python3
"""用 Chromium 下载四种查询结果文件，停止服务后断网回读 HTML。"""

from __future__ import annotations

from contextlib import closing
import csv
from datetime import datetime, timedelta
import hashlib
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


def stop_server(server: subprocess.Popen) -> None:
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def check_download(path: Path, rows: list[list], output_format: str) -> None:
    if output_format == "csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            actual = list(csv.reader(handle))
        expected = [["" if value is None else str(value) for value in row] for row in rows]
        assert actual == [COLUMNS, *expected], "CSV 列顺序、中文、换行或空值与 SQLite 不一致"
        if rows:
            assert actual[1] == ["林小雨", "1", "上海\n第二行 | <同事>"]
            assert actual[2] == ["周宁", "2", ""]
            assert actual[3] == ["同事3", "3", ""]
    elif output_format == "json":
        document = json.loads(path.read_text(encoding="utf-8"))
        assert document.get("columns") == COLUMNS and document.get("rows") == rows, (
            "JSON 列或数据与 SQLite 不一致"
        )
        if rows:
            assert document["columns"] == ["姓名", "编号", "备注"]
            assert document["rows"][0] == ["林小雨", 1, "上海\n第二行 | <同事>"]
            assert document["rows"][1] == ["周宁", 2, None]
            assert document["rows"][2] == ["同事3", 3, ""]
        metadata = document.get("metadata")
        assert isinstance(metadata, dict), "JSON 元信息缺失"
        assert metadata.get("row_count") == len(rows), "JSON 元信息行数与 SQLite 不一致"
        generated_at = datetime.fromisoformat(metadata["generated_at"].replace("Z", "+00:00"))
        assert generated_at.tzinfo is not None and generated_at.utcoffset() == timedelta(0), (
            "JSON 生成时间不是 UTC"
        )
    else:
        expected = ["| 姓名 | 编号 | 备注 |", "| --- | --- | --- |"]
        if rows:
            expected += [
                "| 林小雨 | 1 | 上海<br>第二行 \\| &lt;同事&gt; |",
                "| 周宁 | 2 | NULL |",
                "| 同事3 | 3 |  |",
            ]
            expected += [f"| 同事{number} | {number} | 记录 {number} |" for number in range(4, 605)]
        assert path.read_text(encoding="utf-8").splitlines() == expected, "Markdown 内容与 SQLite 不一致"


def save_download(page, destination: Path) -> None:
    with page.expect_download() as downloaded:
        page.locator("#query-export-confirm").click()
    download = downloaded.value
    assert download.failure() is None
    assert download.suggested_filename == f"query{destination.suffix}"
    download.save_as(destination)


def configure_html_export(page, title: str, *, include_notes: bool = True) -> None:
    from playwright.sync_api import expect

    field = page.locator("#query-export-title")
    expect(field).to_be_editable()
    field.fill(title)
    expect(field).to_have_value(title)
    columns = page.locator('#query-export-columns input[type="checkbox"]')
    expect(columns).to_have_count(len(COLUMNS))
    for index, name in enumerate(COLUMNS):
        expect(page.locator("#query-export-columns")).to_contain_text(name)
        column = columns.nth(index)
        expect(column).to_have_value(str(index))
        expect(column).to_be_checked()
        column.uncheck()
    expect(page.locator("#query-export-confirm")).to_be_disabled()
    columns.nth(0).check()
    columns.nth(1).check()
    columns.nth(2).set_checked(include_notes)
    expect(page.locator("#query-export-confirm")).to_be_enabled()


def check_offline_html(page, path: Path, columns: list[str], rows: list[list], title: str) -> None:
    from playwright.sync_api import expect

    page.goto(path.as_uri())
    assert not page.evaluate("navigator.onLine"), "浏览器尚未断网"
    expect(page.locator("h1")).to_have_text(title)
    data = json.loads(page.locator("#result-data").text_content())
    assert data == {"columns": columns, "rows": rows}, "HTML 完整结果与 SQLite 不一致"
    count = page.locator("#result-count")
    records = page.locator("tbody tr")
    headers = page.locator("thead th button")
    expect(headers).to_have_count(len(columns))
    expect(headers).to_contain_text(columns)
    expect(count).to_have_text(f"共 {len(rows)} 条记录")
    expect(records).to_have_count(min(100, len(rows)))
    if not rows:
        return

    if "备注" in columns:
        assert records.first.locator("td").last.text_content() == rows[0][2]
        expect(records.nth(1).locator("td").last).to_have_text("NULL")
    else:
        document = path.read_text(encoding="utf-8")
        assert "备注" not in document and "上海" not in document, "HTML 仍包含未选列的内容"
    expect(page.locator("#page-info")).to_be_visible()
    page.locator("#next-page").click()
    expect(records.first).to_contain_text("同事101")
    page.locator("#prev-page").click()
    expect(records.first).to_contain_text("林小雨")

    search = page.locator("#search")
    search.fill("同事60")
    expect(count).to_have_text("匹配 6 条，共 604 条记录")
    expect(records).to_have_count(6)
    search.fill("同事604")
    expect(count).to_have_text("匹配 1 条，共 604 条记录")
    expect(records).to_have_count(1)
    expect(records.first).to_contain_text("同事604")
    page.locator("#clear-search").click()
    expect(search).to_have_value("")
    expect(count).to_have_text("共 604 条记录")
    expect(records).to_have_count(100)
    headers.nth(1).click()
    expect(records.first).to_contain_text("林小雨")
    headers.nth(1).click()
    expect(records.first).to_contain_text("同事604")
    search.fill("不存在的同事")
    expect(count).to_have_text("匹配 0 条，共 604 条记录")
    expect(records).to_have_count(0)


def main() -> int:
    from playwright.sync_api import expect, sync_playwright

    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".tmp" / "ms-playwright"))
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    with tempfile.TemporaryDirectory(prefix="query-export-browser-") as temporary:
        scratch = Path(temporary)
        database = scratch / "同事.sqlite"
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute('CREATE TABLE "同事" ("编号" INTEGER, "姓名" TEXT, "备注" TEXT)')
            connection.executemany('INSERT INTO "同事" VALUES (?, ?, ?)', [
                (1, "林小雨", "上海\n第二行 | <同事>"), (2, "周宁", None),
                (3, "同事3", ""),
                *[(number, f"同事{number}", f"记录 {number}") for number in range(4, 605)],
            ])
            expected_rows = [list(row) for row in connection.execute(SQL, {"上限": 604})]
        assert expected_rows[0] == ["林小雨", 1, "上海\n第二行 | <同事>"]
        assert expected_rows[1] == ["周宁", 2, None]
        assert expected_rows[2] == ["同事3", 3, ""]
        original_hash = hashlib.sha256(database.read_bytes()).digest()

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
                        errors = []
                        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
                        page.on("pageerror", lambda error: errors.append(str(error)))
                        page.on("response", lambda res: errors.append(f"HTTP {res.status}: {res.url}")
                                if res.status >= 500 else None)
                        page.goto(base_url, wait_until="networkidle")
                        expect(page.locator("#download-csv")).to_be_disabled()
                        json_download = page.get_by_role(
                            "button", name="下载最近一次成功查询的完整 JSON 结果"
                        )
                        expect(json_download).to_have_text("下载 JSON")
                        expect(json_download).to_be_disabled()
                        expect(page.locator("#download-html")).to_be_disabled()
                        cases = ((604, expected_rows, "同事名册"), (0, [], "空名册"))
                        selected_path = scratch / "selected.html"
                        selected_title = "同事名册（不含附注）"
                        for upper_limit, rows, title in cases:
                            page.locator("#sql-editor").fill(SQL)
                            parameter = page.locator('[data-query-parameter="上限"]')
                            parameter.fill(str(upper_limit))
                            with page.expect_response("**/api/query") as query_response:
                                page.locator("#run-query").click()
                            assert query_response.value.ok, query_response.value.text()
                            expect(page.locator("#download-csv")).to_be_enabled()
                            expect(json_download).to_be_enabled()
                            expect(page.locator("#download-html")).to_be_enabled()
                            assert page.locator("#query-result-table thead th").all_text_contents() == COLUMNS
                            if rows:
                                expect(page.locator("#query-result-table tbody tr")).to_have_count(50)
                                expect(page.locator("#query-result-meta")).to_contain_text("本页 50 行")
                            else:
                                expect(page.locator("#query-result")).to_contain_text("查询没有返回数据")

                            # 草稿和参数变更后，导出仍使用页面中最近一次成功执行的查询。
                            parameter.fill("1")
                            page.locator("#sql-editor").fill("SELECT '尚未执行的草稿' AS 草稿")
                            for output_format, suffix in (("csv", "csv"), ("json", "json"), ("markdown", "md"), ("html", "html")):
                                download_button = (
                                    json_download
                                    if output_format == "json"
                                    else page.locator(f"#download-{output_format}")
                                )
                                download_button.click()
                                expect(page.locator("#query-export-row-count")).to_have_text(f"{len(rows)} 行")
                                assert page.locator("#query-export-generated-at").inner_text().strip()
                                expect(page.locator("#query-export-filename")).to_have_text(f"query.{suffix}")
                                expect(page.locator("#query-export-location")).to_contain_text(f"query.{suffix}")
                                expect(page.locator("#query-export-sql")).to_have_text(SQL)
                                expect(page.locator("#query-export-parameters")).to_contain_text(str(upper_limit))
                                if output_format == "html":
                                    configure_html_export(page, title)
                                destination = scratch / f"{upper_limit}-query.{suffix}"
                                save_download(page, destination)
                                expect(page.locator("#query-export-status")).to_contain_text(f"已导出 {len(rows)} 行")
                                if output_format != "html":
                                    check_download(destination, rows, output_format)
                            if rows:
                                page.locator("#download-html").click()
                                configure_html_export(page, selected_title, include_notes=False)
                                save_download(page, selected_path)

                        page.goto("about:blank")
                        stop_server(server)
                        page.context.set_offline(True)
                        page.on("request", lambda req: errors.append(f"离线页请求网络资源：{req.url}")
                                if req.url.startswith(("http://", "https://")) else None)
                        for upper_limit, rows, title in cases:
                            check_offline_html(page, scratch / f"{upper_limit}-query.html", COLUMNS, rows, title)
                        check_offline_html(page, selected_path, COLUMNS[:2], [row[:2] for row in expected_rows], selected_title)
                        assert not errors, errors
                    finally:
                        browser.close()
            finally:
                stop_server(server)
        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "查询导出修改了源数据库"

    print("通过：Chromium 已下载并回读 604 行及空结果的 CSV、JSON、Markdown、HTML；预览、标题和选列正确，"
          "停服断网后 HTML 分页、筛选、清除及排序正常，源库哈希不变，控制台错误、页面异常和 HTTP 5xx 均为 0。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
