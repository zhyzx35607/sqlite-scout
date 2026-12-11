#!/usr/bin/env python3
"""用真实 Chromium 浏览器核对联系人行数据差异与 CSV 下载。"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
BEFORE = ROOT / "examples" / "before.db"
AFTER = ROOT / "examples" / "after.db"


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


def start_server(base_url: str, log: Path, temp_root: Path) -> subprocess.Popen:
    port = int(base_url.rsplit(":", 1)[1])
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
        "TMPDIR": str(temp_root),
    }
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "sqlite_scout",
                "open",
                str(BEFORE),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--no-browser",
            ],
            cwd=ROOT,
            env=environment,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    try:
        wait_for_server(process, base_url + "/table-compare/", log)
    except Exception:
        stop_server(process)
        raise
    return process


def verify_browser(base_url: str, downloaded_csv: Path) -> None:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright；请安装 playwright 并运行 `python -m playwright install chromium`") from error

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except PlaywrightError as error:
            raise RuntimeError(f"无法启动 Chromium：{error}") from error
        page = browser.new_page()
        try:
            page.goto(base_url + "/table-compare/", wait_until="networkidle")
            assert page.locator("html[lang='zh-CN']").count() == 1, "表比较页面未使用简体中文"
            page.locator("#before-file").set_input_files(str(BEFORE))
            page.locator("#after-file").set_input_files(str(AFTER))
            page.locator("#before-table-select option[value='contacts']").wait_for(state="attached")
            page.locator("#before-table-select").select_option("contacts")
            page.locator("#after-table-select").select_option("contacts")
            key = page.locator("#key-fields input[type='checkbox'][value='id']")
            key.wait_for()
            if not key.is_checked():
                key.check()
            page.locator("#compare-button").click()
            page.locator("#notice.success").filter(has_text="比较完成").wait_for()

            counts = {
                item.locator("strong").inner_text(): item.inner_text().replace(item.locator("strong").inner_text(), "").strip()
                for item in page.locator("#counts .count").all()
            }
            assert counts == {"1": "新增记录", "1": "删除记录", "1": "修改记录"} or sorted(
                item.inner_text() for item in page.locator("#counts .count").all()
            ) == sorted(["1新增记录", "1删除记录", "1修改记录"]), f"差异分类不正确：{counts}"

            records = page.locator("#record-list details.record")
            assert records.count() == 3, f"应显示新增、删除、修改各一条，实际 {records.count()} 条"
            added = records.filter(has_text="新增").filter(has_text="id=4")
            deleted = records.filter(has_text="删除").filter(has_text="id=2")
            modified = records.filter(has_text="修改").filter(has_text="id=1")
            assert added.count() == 1, "未找到 id=4 新增记录"
            assert deleted.count() == 1, "未找到 id=2 删除记录"
            assert modified.count() == 1, "未找到 id=1 修改记录"
            modified.locator("summary").click()
            changed_fields = modified.locator("tbody tr").evaluate_all(
                "rows => rows.map(row => [...row.cells].map(cell => cell.innerText.trim()))"
            )
            assert ["status", "正常", "已核验"] in changed_fields, f"状态字段前后值不正确：{changed_fields}"
            assert ["note", "来自旧通讯录", "补充了核验状态"] in changed_fields, (
                f"备注字段前后值不正确：{changed_fields}"
            )
            status_change = modified.locator("tbody tr").filter(has_text="status")
            assert status_change.locator("td.changed-before").inner_text() == "正常", "修改前字段未高亮或值不正确"
            assert status_change.locator("td.changed-after").inner_text() == "已核验", "修改后字段未高亮或值不正确"

            with page.expect_download(timeout=10000) as download_info:
                page.locator("#download-csv").click()
            download = download_info.value
            assert download.suggested_filename == "contacts-差异.csv", (
                f"CSV 文件名不正确：{download.suggested_filename}"
            )
            download.save_as(downloaded_csv)
        finally:
            browser.close()


def verify_csv(path: Path) -> None:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows, "下载的 CSV 没有差异记录"
    actual = {(row["差异类型"], row["匹配字段"], row["变化字段"], row["变化前"], row["变化后"]) for row in rows}
    assert ("修改", '{"id":"1"}', "status", "正常", "已核验") in actual, f"CSV 缺少修改字段前后值：{actual}"
    assert ("删除", '{"id":"2"}', "display_name", "联系对象乙", "（该行不存在）") in actual, f"CSV 缺少删除记录：{actual}"
    assert ("新增", '{"id":"4"}', "display_name", "（该行不存在）", "联系对象丁") in actual, f"CSV 缺少新增记录：{actual}"


def main() -> int:
    parser = argparse.ArgumentParser(description="用真实 Chromium 浏览器验证联系人行数据比较与 CSV 导出")
    parser.add_argument(
        "--require-browser",
        action="store_true",
        help="Playwright 或 Chromium 不可用时返回失败；默认情况下仅报告跳过",
    )
    args = parser.parse_args()

    if not BEFORE.is_file() or not AFTER.is_file():
        raise FileNotFoundError("缺少 examples/before.db 或 examples/after.db；请先运行 python3 examples/create_contacts_demo.py")
    try:
        from playwright.sync_api import Error as PlaywrightError  # noqa: F401
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError as error:
        if args.require_browser:
            raise RuntimeError("缺少 Playwright；请安装 playwright 并运行 `python -m playwright install chromium`") from error
        print("跳过：缺少 Playwright；安装浏览器依赖后可传入 --require-browser 强制验证。")
        return 0

    temp_root = ROOT / ".tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = str(temp_root)
    before_hash, after_hash = digest(BEFORE), digest(AFTER)
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="table-compare-browser-", dir=temp_root) as temporary_directory:
        scratch = Path(temporary_directory)
        process = start_server(base_url, scratch / "server.log", scratch)
        try:
            verify_browser(base_url, scratch / "contacts-差异.csv")
        finally:
            stop_server(process)
        verify_csv(scratch / "contacts-差异.csv")

    assert digest(BEFORE) == before_hash and digest(AFTER) == after_hash, "网页比较或上传过程修改了源数据库"
    print("通过：Chromium 完成两个真实 SQLite 文件上传、contacts 主键比较、字段前后值检查和 CSV 下载；源库 SHA-256 未改变。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"浏览器冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1)
