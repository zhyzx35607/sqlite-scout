#!/usr/bin/env python3
"""用真实 SQLite、CLI 服务和 Chromium 验收结构图及离线导出。"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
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
from urllib.parse import urlparse
from urllib.request import urlopen
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
TABLES = {"customers", "orders", "import_notes"}


def make_database(path: Path, *, foreign_keys: bool = True) -> None:
    reference = "REFERENCES customers(id)" if foreign_keys else ""
    with sqlite3.connect(path) as connection:
        connection.executescript(
            f"""
            PRAGMA foreign_keys = ON;
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            CREATE UNIQUE INDEX idx_customers_name ON customers(name);
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL {reference},
                total NUMERIC NOT NULL
            );
            CREATE INDEX idx_orders_customer ON orders(customer_id);
            CREATE TABLE import_notes (source TEXT, note TEXT);
            INSERT INTO customers VALUES (1, 'Alice');
            INSERT INTO orders VALUES (101, 1, 42.5);
            INSERT INTO import_notes VALUES ('import.csv', 'standalone');
            """
        )


@contextmanager
def cli_server(database: Path, environment: dict[str, str], scratch: Path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    log_path = scratch / f"{database.stem}-server.log"
    with log_path.open("w", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            [
                sys.executable, "-m", "sqlite_scout", "schema-diagram", str(database),
                "--host", "127.0.0.1", "--port", str(port), "--no-browser",
            ],
            cwd=ROOT, env=environment, stdout=log_file, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(log_path.read_text(encoding="utf-8"))
                try:
                    with urlopen(base_url + "/schema-diagram/", timeout=2) as response:
                        if response.status == 200:
                            break
                except (URLError, TimeoutError, OSError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("CLI 网页启动超时\n" + log_path.read_text(encoding="utf-8"))
            yield base_url, port
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def cli_exports(database: Path, directory: Path, environment: dict[str, str], port: int) -> list[Path]:
    paths = [directory / f"schema #1.{extension}" for extension in ("svg", "html")]
    for path in paths:
        command = [
            sys.executable, "-m", "sqlite_scout", "schema-diagram", str(database),
            "--" + path.suffix[1:], str(path), "--port", str(port),
        ]
        if path.suffix == ".html":
            command.extend(["--table", "orders"])
        result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        assert path.is_file() and path.stat().st_size > 0, result.stdout
    return paths


def verify_interactions(page, expect, base_url: str) -> None:
    response = page.goto(base_url + "/schema-diagram/?table=orders")
    assert response.status == 200
    assert set(page.locator(".table-node").evaluate_all("nodes => nodes.map(n => n.dataset.tableName)")) == TABLES
    expect(page.locator('.table-detail[data-table-name="orders"]')).to_have_attribute("open", "")
    expect(page.locator("svg path[marker-end]")).to_have_count(1)
    expect(page.locator(".relations")).to_contain_text("customer_id → id")
    expect(page.locator('.table-node[data-table-name="import_notes"] .independent')).to_have_text("独立表 · 无外键")

    for name, expected in (
        ("customers", ("id", "INTEGER", "主键", "name", "TEXT", "idx_customers_name", "唯一")),
        ("orders", ("customer_id", "外键", "total", "NUMERIC", "idx_orders_customer", "普通")),
    ):
        page.locator(f'.table-node[data-table-name="{name}"] .field-name').first.click()
        detail = page.locator(f'.table-detail[data-table-name="{name}"]')
        expect(detail).to_have_attribute("open", "")
        for text in expected:
            expect(detail).to_contain_text(text)

    svg = page.locator(".diagram svg")
    width = float(svg.get_attribute("width"))
    page.locator('[data-zoom="in"]').click()
    assert svg.evaluate("node => parseFloat(node.style.width)") > width
    expect(page.locator("#zoom-level")).to_have_text("118%")
    page.locator('[data-zoom="out"]').click()
    assert svg.evaluate("node => parseFloat(node.style.width)") < width * 1.18
    page.locator('[data-zoom="fit"]').click()
    assert 25 <= int(page.locator("#zoom-level").inner_text().rstrip("%")) <= 100
    page.locator('[data-zoom="reset"]').click()
    expect(page.locator("#zoom-level")).to_have_text("100%")
    page.locator("#table-search").fill("ORDERS")
    expect(page.locator(".table-detail:visible")).to_have_count(1)
    assert page.locator('.table-node[data-table-name="customers"]').evaluate("node => node.style.opacity") == "0.18"
    page.locator("#table-search").fill("")
    expect(page.locator(".table-detail:visible")).to_have_count(3)
    print("通过：真实字段、普通/唯一索引、外键和独立表，表节点查看字段，缩放四按钮及表名搜索。")

    page.locator('svg a[aria-label="浏览 orders 表数据"]').click()
    expect(page.locator('#table-list .table-item.active')).to_have_attribute("data-table", "orders")
    expect(page.locator("#data-table tbody tr").first).to_contain_text("101")
    expect(page.locator("#data-table tbody tr").first).to_contain_text("42.5")
    page.locator('.topbar-actions a[href="/schema-diagram/"]').click()
    expect(page.locator(".table-node")).to_have_count(3)
    page.locator('svg a[aria-label="在 SQL 编辑器中查询 orders"]').click()
    expect(page.locator("#sql-editor")).to_have_value('SELECT * FROM "orders" LIMIT 100;')
    assert urlparse(page.url).fragment == "query-panel"
    page.locator("#run-query").click()
    expect(page.locator("#query-result-table tbody tr")).to_have_text(["101142.5"])
    page.locator("#open-relationship-diagram").click()
    expect(page.locator('.table-detail[data-table-name="orders"]')).to_have_attribute("open", "")
    response = page.goto(base_url + "/relationship-diagram/?table=orders")
    assert response.status == 200
    expect(page.locator('.table-detail[data-table-name="orders"]')).to_have_attribute("open", "")
    print("通过：CLI 网页进程、首页结构图入口及兼容路由，跳转真实表数据，SQL 预填并执行得到 101/1/42.5。")


def download_exports(page, directory: Path) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for extension in ("svg", "html"):
        with page.expect_download() as pending:
            page.locator(f'nav a[data-export="{extension}"]').click()
        download = pending.value
        target = directory / download.suggested_filename
        download.save_as(target)
        assert download.failure() is None
        paths.append(target)
    return paths


def open_export(page, expect, path: Path) -> None:
    if path.suffix == ".svg":
        document = ET.parse(path).getroot()
        assert document.tag == "{http://www.w3.org/2000/svg}svg"
    page.goto(path.as_uri())
    expect(page.locator("parsererror")).to_have_count(0)
    expect(page.locator(".table-node")).to_have_count(3)
    expect(page.locator("svg")).to_contain_text("customer_id")


def verify_export_files(page, expect, paths: list[Path], *, base_url: str) -> None:
    for path in paths:
        open_export(page, expect, path)
        if path.suffix == ".html":
            # 单独移动 HTML，确认再次导出不依赖旁边存在 SVG 文件。
            standalone_directory = path.parent / f"{path.stem}-standalone"
            standalone_directory.mkdir()
            standalone = standalone_directory / "diagram.html"
            shutil.copy2(path, standalone)
            open_export(page, expect, standalone)
            page.locator("#table-search").fill("import_notes")
            expect(page.locator(".table-detail:visible")).to_have_count(1)
            page.locator("#table-search").fill("")
            page.locator('[data-zoom="in"]').click()
            expect(page.locator("#zoom-level")).to_have_text("118%")
            offline_exports = download_exports(page, standalone_directory / "downloads")
            for downloaded in offline_exports:
                open_export(page, expect, downloaded)
            page.locator("#table-search").fill("orders")
            expect(page.locator(".table-detail:visible")).to_have_count(1)
            page.locator('svg a[aria-label="浏览 orders 表数据"]').click()
            assert page.url.startswith(base_url + "/?table=orders")
            expect(page.locator("#data-table tbody tr").first).to_contain_text("101")
            page.goto(offline_exports[-1].as_uri())
            page.locator('svg a[aria-label="在 SQL 编辑器中查询 orders"]').click()
            assert page.url.startswith(base_url + "/?table=orders")
            expect(page.locator("#sql-editor")).to_have_value('SELECT * FROM "orders" LIMIT 100;')
    print("通过：CLI、网页及离线二次下载的 SVG/HTML 均由 Chromium 以 file:// 打开，独立 HTML 搜索、缩放、再次导出及回到表浏览/SQL 可用。")


def run_browser(playwright, expect, scratch: Path, environment: dict[str, str], databases: list[Path]) -> None:
    executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    if not executable and not Path(playwright.chromium.executable_path).is_file():
        candidates = sorted((Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux*/chrome"))
        executable = str(candidates[-1]) if candidates else None
    browser = playwright.chromium.launch(headless=True, executable_path=executable)
    try:
        page = browser.new_page(accept_downloads=True, viewport={"width": 1440, "height": 1000})
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        with cli_server(databases[0], environment, scratch) as (base_url, port):
            exports = cli_exports(databases[0], scratch, environment, port)
            verify_interactions(page, expect, base_url)
            exports.extend(download_exports(page, scratch / "web-exports"))
            verify_export_files(page, expect, exports, base_url=base_url)
        with cli_server(databases[1], environment, scratch) as (base_url, _):
            page.goto(base_url + "/schema-diagram/")
            expect(page.locator(".table-node")).to_have_count(3)
            expect(page.locator("svg .independent")).to_have_count(3)
            expect(page.locator("svg path[marker-end]")).to_have_count(0)
            expect(page.locator(".details")).to_contain_text("没有显式外键关系，各表以独立表展示。")
        assert not errors, errors
        print("通过：全库没有外键时三个表均展示为独立表，全部页面无 JavaScript 异常。")
    finally:
        browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-browser", action="store_true", help="缺少 Playwright 或 Chromium 时返回失败")
    parser.add_argument("--artifacts-dir", type=Path, help="保留本轮实际验收的 SVG/HTML，便于检查和扫描")
    args = parser.parse_args()
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError as error:
        if args.require_browser:
            raise RuntimeError("请安装 playwright，并运行 python -m playwright install chromium") from error
        print("跳过：缺少 Playwright，请用 --require-browser 将浏览器依赖缺失视为失败。")
        return 0
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    with tempfile.TemporaryDirectory(prefix=".sqlite-scout-smoke-schema-", dir=ROOT) as temporary:
        scratch = Path(temporary)
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        databases = [scratch / "shop.sqlite3", scratch / "independent.sqlite3"]
        for database in databases:
            make_database(database, foreign_keys=database == databases[0])
        digests = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in databases}
        with sync_playwright() as playwright:
            run_browser(playwright, expect, scratch, environment, databases)
        for database in databases:
            assert hashlib.sha256(database.read_bytes()).hexdigest() == digests[database], database.name
            with sqlite3.connect(database) as connection:
                assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        print("通过：两个 SQLite 源文件 SHA-256 均保持一致，integrity_check=ok，foreign_key_check 无违规。")
        if args.artifacts_dir:
            for path in scratch.rglob("*"):
                if path.suffix in {".svg", ".html"}:
                    target = args.artifacts_dir / path.relative_to(scratch)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)
            print(f"导出验收产物已保留：{args.artifacts_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
