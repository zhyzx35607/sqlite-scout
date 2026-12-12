#!/usr/bin/env python3
"""启动真实只读网页，验证记录修改 SQL 可在 SQLite 副本中执行。"""

from __future__ import annotations

import hashlib
import json
import os
import argparse
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def read_json(url: str) -> dict:
    with urlopen(url, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def post_json(url: str, body: dict) -> dict:
    request = Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def exercise_browser(browser, base_url: str, database: Path, scratch: Path) -> None:
    changed_name = "林晓's SQL 修改"
    context = browser.new_context()
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base_url)
    page = context.new_page()
    page_errors: list[str] = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.goto(base_url, wait_until="domcontentloaded")

    # 通过网页表格按钮打开记录，编辑字段并核对显示的前后差异。
    page.locator('.table-item[data-table="customers"]').click()
    row = page.locator("#data-table tbody tr").filter(has_text="林晓")
    row.locator(".record-link").click()
    page.locator("#record-title").get_by_text("customers · 记录详情").wait_for()
    page.locator("#start-record-edit").click()
    page.locator('#record-edit-fields textarea[data-column="name"]').fill(f"TEXT:{changed_name}")
    sql_tools = page.locator("details.change-sql-box")
    sql_tools.locator("summary").click()
    assert sql_tools.evaluate("element => element.open"), "SQL 生成工具没有展开"
    assert "不会执行或修改当前数据库" in sql_tools.inner_text(), "SQL 工具没有说明仅预览、不执行"
    page.locator("#build-update-sql").click()
    page.locator("#change-sql-diff").wait_for(state="visible")
    differences = page.locator("#change-sql-diff-body tr").all_inner_texts()
    difference_text = differences[0].casefold() if len(differences) == 1 else ""
    assert len(differences) == 1 and all(
        item in difference_text for item in ("name", "林晓", changed_name.casefold())
    ), f"网页字段差异不正确：{differences}"
    update_sql = page.locator("#change-sql-output").input_value()
    assert "UPDATE \"customers\"" in update_sql and "林晓''s SQL 修改" in update_sql
    page.locator("#copy-change-sql").click()
    page.locator("#notice").filter(has_text="SQL 已复制").wait_for()
    assert page.evaluate("navigator.clipboard.readText()") == update_sql, "网页复制的 UPDATE SQL 不匹配"

    update_copy = scratch / "browser-update-copy.db"
    shutil.copy2(database, update_copy)
    with sqlite3.connect(update_copy) as connection:
        connection.executescript(update_sql)
        assert connection.execute(
            "SELECT name FROM customers WHERE customer_id=101 AND region='上海'"
        ).fetchone()[0] == changed_name, "网页生成的 UPDATE SQL 未能修改副本"

    # DELETE 使用同一条记录的完整复合主键，并只在副本执行。
    page.locator("#build-delete-sql").click()
    page.locator("#change-sql-preview").wait_for(state="visible")
    delete_sql = page.locator("#change-sql-output").input_value()
    assert delete_sql.startswith('DELETE FROM "customers"')
    page.locator("#copy-change-sql").click()
    page.locator("#notice").filter(has_text="SQL 已复制").wait_for()
    assert page.evaluate("navigator.clipboard.readText()") == delete_sql, "网页复制的 DELETE SQL 不匹配"
    delete_copy = scratch / "browser-delete-copy.db"
    shutil.copy2(database, delete_copy)
    with sqlite3.connect(delete_copy) as connection:
        connection.executescript(delete_sql)
        assert connection.execute(
            "SELECT COUNT(*) FROM customers WHERE customer_id=101 AND region='上海'"
        ).fetchone()[0] == 0, "网页生成的 DELETE SQL 未能删除副本中的记录"

    # NULL 可执行的示例表用来验证网页 INSERT 模板和复制按钮。
    page.locator('.table-item[data-table="sql_preview_demo"]').click()
    template_row = page.locator("#data-table tbody tr").filter(has_text="模板来源")
    template_row.locator(".record-link").click()
    page.locator("#record-title").get_by_text("sql_preview_demo · 记录详情").wait_for()
    page.locator("#build-insert-sql").click()
    page.locator("#insert-sql-preview").wait_for(state="visible")
    insert_sql = page.locator("#insert-sql-output").input_value()
    assert insert_sql.startswith('INSERT INTO "sql_preview_demo"'), "网页没有生成 INSERT 模板"
    page.locator("#copy-insert-sql").click()
    page.locator("#notice").filter(has_text="SQL 已复制").wait_for()
    assert page.evaluate("navigator.clipboard.readText()") == insert_sql, "网页复制的 INSERT SQL 不匹配"
    insert_copy = scratch / "browser-insert-copy.db"
    shutil.copy2(database, insert_copy)
    with sqlite3.connect(insert_copy) as connection:
        connection.executescript(insert_sql)
        assert connection.execute("SELECT COUNT(*) FROM sql_preview_demo").fetchone()[0] == 2

    assert not page_errors, f"浏览器页面发生 JavaScript 错误：{page_errors}"
    print("浏览器验证通过：网页选择并编辑记录，检查差异，复制 UPDATE/DELETE/INSERT，并在数据库副本执行。")


def verify_browser(base_url: str, database: Path, scratch: Path, require_browser: bool) -> bool:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        if require_browser:
            raise RuntimeError("缺少 Playwright，请安装 playwright 并运行 `python -m playwright install chromium`") from error
        print("跳过浏览器操作：未安装 Playwright。")
        return False

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except PlaywrightError as error:
            if require_browser:
                raise RuntimeError(f"无法启动 Chromium：{error}") from error
            print(f"跳过浏览器操作：Chromium 不可用（{error}）。")
            return False
        try:
            exercise_browser(browser, base_url, database, scratch)
            return True
        finally:
            browser.close()


def wait_for_server(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页服务提前退出：{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            with urlopen(base_url, timeout=2) as response:
                page = response.read().decode("utf-8")
                if response.status == 200 and "SQLite Scout" in page:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.2)
    raise RuntimeError(f"等待网页服务超时：{log_path.read_text(encoding='utf-8', errors='replace')}")


def main() -> int:
    parser = argparse.ArgumentParser(description="启动只读 SQLite 网页并验证可复制的修改 SQL")
    parser.add_argument("--require-browser", action="store_true", help="Playwright 或 Chromium 不可用时返回失败")
    args = parser.parse_args()
    scratch_root = Path(os.environ.get("TMPDIR") or ROOT / ".tmp")
    scratch_root.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(scratch_root)
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(scratch_root / "ms-playwright"))
    with tempfile.TemporaryDirectory(prefix="change-sql-smoke-", dir=scratch_root) as temp_name:
        scratch = Path(temp_name)
        database = scratch / "shop.db"
        log_path = scratch / "server.log"
        subprocess.run(
            [sys.executable, str(ROOT / "examples/related_rows/create_demo.py"), "--output", str(database)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        # A nullable table makes the generated INSERT template directly executable.
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE sql_preview_demo (id INTEGER PRIMARY KEY, name TEXT, note TEXT)")
            connection.execute(
                "INSERT INTO sql_preview_demo(name, note) VALUES ('模板来源', '只用于生成 INSERT 模板')"
            )
        original_hash = hashlib.sha256(database.read_bytes()).digest()
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        environment = os.environ.copy()
        environment["PYTHONPATH"] = os.pathsep.join(
            item for item in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if item
        )

        with log_path.open("w", encoding="utf-8") as log_file:
            server = subprocess.Popen(
                [sys.executable, "-m", "sqlite_scout", "open", str(database),
                 "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
                cwd=ROOT,
                env=environment,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            try:
                wait_for_server(server, base_url, log_path)

                key = {"customer_id": 101, "region": "上海"}
                record_query = urlencode({"key": json.dumps(key, ensure_ascii=False)})
                record = read_json(f"{base_url}/api/record/customers?{record_query}")
                assert record["values"]["name"] == "林晓", "没有从网页读取所选记录"

                changed_name = "林晓's SQL 修改"
                update = post_json(
                    f"{base_url}/api/change-sql/record/customers",
                    {"action": "update", "key": key, "changes": {"name": changed_name}},
                )
                update_sql = update["sql"]
                assert "林晓''s SQL 修改" in update_sql, "UPDATE 文本值未正确转义"
                assert update["differences"] == [
                    {"column": "name", "before": "林晓", "after": changed_name}
                ], "详情差异没有反映修改前后值"

                update_copy = scratch / "update-copy.db"
                shutil.copy2(database, update_copy)
                with sqlite3.connect(update_copy) as connection:
                    connection.executescript(update_sql)
                    assert connection.execute(
                        "SELECT name FROM customers WHERE customer_id=101 AND region='上海'"
                    ).fetchone()[0] == changed_name

                insert = read_json(f"{base_url}/api/change-sql/insert/sql_preview_demo")
                insert_sql = insert["sql"]
                assert insert_sql.startswith('INSERT INTO "sql_preview_demo"'), "缺少新增记录 INSERT 模板"
                insert_copy = scratch / "insert-copy.db"
                shutil.copy2(database, insert_copy)
                with sqlite3.connect(insert_copy) as connection:
                    connection.executescript(insert_sql)
                    assert connection.execute("SELECT COUNT(*) FROM sql_preview_demo").fetchone()[0] == 2

                delete = post_json(
                    f"{base_url}/api/change-sql/record/customers",
                    {"action": "delete", "key": key},
                )
                delete_copy = scratch / "delete-copy.db"
                shutil.copy2(database, delete_copy)
                with sqlite3.connect(delete_copy) as connection:
                    connection.executescript(delete["sql"])
                    assert connection.execute(
                        "SELECT COUNT(*) FROM customers WHERE customer_id=101 AND region='上海'"
                    ).fetchone()[0] == 0

                browser_verified = verify_browser(base_url, database, scratch, args.require_browser)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)

        final_hash = hashlib.sha256(database.read_bytes()).digest()
        assert final_hash == original_hash, "网页生成 SQL 时修改了源数据库"
        browser_status = "含真实浏览器" if browser_verified else "未运行浏览器"
        print(f"SQL 修改预览冒烟通过（{browser_status}）：网页读取记录，生成并在副本执行 UPDATE、INSERT、DELETE；源数据库保持不变。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print("SQL 修改预览冒烟失败，完整异常堆栈如下：", file=sys.stderr)
        traceback.print_exc()
        raise SystemExit(1)
