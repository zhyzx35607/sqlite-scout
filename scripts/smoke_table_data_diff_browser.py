#!/usr/bin/env python3
"""用 Chromium 验证表数据差异页面、筛选、字段对照和 CSV 导出。"""

from __future__ import annotations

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
SAMPLES = ROOT / "examples" / "table_data_diff"
BEFORE = SAMPLES / "before.db"
AFTER = SAMPLES / "after.db"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def start_server(base_url: str, work: Path) -> subprocess.Popen:
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            part for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", "")) if part
        ),
        "TMPDIR": str(work),
    }
    log = (work / "server.log").open("w", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-m", "sqlite_scout", "open", str(BEFORE),
         "--host", "127.0.0.1", "--port", base_url.rsplit(":", 1)[1], "--no-browser"],
        cwd=ROOT,
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log.close()
            raise RuntimeError(f"网页服务提前退出：{(work / 'server.log').read_text(encoding='utf-8')}")
        try:
            with urlopen(base_url + "/table-data-diff/", timeout=2) as response:
                if response.status == 200:
                    log.close()
                    return process
        except (URLError, TimeoutError, OSError):
            time.sleep(0.2)
    process.terminate()
    log.close()
    raise RuntimeError(f"等待网页服务超时：{(work / 'server.log').read_text(encoding='utf-8')}")


def stop_server(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def verify_page(base_url: str, downloaded_csv: Path) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            page.goto(base_url + "/table-data-diff/", wait_until="networkidle")
            assert page.locator("html[lang='zh-CN']").count() == 1
            assert "表数据差异" in page.title()
            assert page.locator("link[href*='table_data_diff.css']").count() == 1
            page.locator("#before-file").set_input_files(str(BEFORE))
            page.locator("#after-file").set_input_files(str(AFTER))
            page.locator("#before-table-select option[value='订单']").wait_for(state="attached")
            page.locator("#before-table-select").select_option("订单")
            page.locator("#after-table-select").select_option("订单")
            page.locator("#key-fields input[value='门店']").wait_for()
            assert page.locator("#key-fields input:checked").count() == 2, "组合主键未默认选中"
            page.locator("#compare-button").click()
            page.locator("#notice.success").filter(has_text="比较完成").wait_for()

            counts = {
                item.inner_text().replace(item.locator("strong").inner_text(), "").strip():
                item.locator("strong").inner_text()
                for item in page.locator("#counts .count").all()
            }
            assert counts == {"新增记录": "1", "删除记录": "1", "修改记录": "2"}, counts
            records = page.locator("#record-list details.record")
            assert records.count() == 4, f"差异记录数量不正确：{records.count()}"
            added = records.filter(has_text="新增").filter(has_text="单号=104")
            deleted = records.filter(has_text="删除").filter(has_text="单号=102")
            null_edit = records.filter(has_text="修改").filter(has_text="单号=101")
            status_edit = records.filter(has_text="修改").filter(has_text="单号=103")
            assert all(item.count() == 1 for item in (added, deleted, null_edit, status_edit))

            null_edit.locator("summary").click()
            null_row = null_edit.locator("tbody tr").filter(has_text="备注")
            assert null_row.locator("td.changed-before").inner_text() == "（SQL NULL）"
            assert null_row.locator("td.changed-after").inner_text() == "已补录发票"
            status_edit.locator("summary").click()
            status_row = status_edit.locator("tbody tr").filter(has_text="状态")
            assert status_row.locator("td.changed-before").inner_text() == "待处理"
            assert status_row.locator("td.changed-after").inner_text() == "已处理"

            page.locator("#status-filter").select_option("新增")
            assert page.locator("#record-list details.record").count() == 1
            assert page.locator("#page-label").inner_text().startswith("1 条差异")
            page.locator("#status-filter").select_option("修改")
            assert page.locator("#record-list details.record").count() == 2
            page.locator("#status-filter").select_option("全部")
            with page.expect_download(timeout=10000) as download_info:
                page.locator("#download-csv").click()
            download_info.value.save_as(downloaded_csv)
        finally:
            browser.close()


def verify_csv(path: Path) -> None:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert {row["差异类型"] for row in rows} == {"新增", "删除", "修改"}
    assert any(row["字段"] == "备注" and row["变化前"] == "（SQL NULL）" and row["变化后"] == "已补录发票" for row in rows)
    assert any(row["差异类型"] == "新增" and row["变化后"] == "苏晴" for row in rows)
    assert any(row["差异类型"] == "删除" and row["变化前"] == "周宁" for row in rows)
    assert any(row["字段"] == "状态" and row["变化前"] == "待处理" and row["变化后"] == "已处理" for row in rows)


def main() -> int:
    if not BEFORE.is_file() or not AFTER.is_file():
        raise FileNotFoundError("样例数据库不存在；请先运行 python3 examples/table_data_diff/create_demo.py")
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as error:
        raise RuntimeError("缺少 Playwright；请安装 playwright 并运行 python3 -m playwright install chromium") from error

    temp_root = ROOT / ".tmp"
    temp_root.mkdir(exist_ok=True)
    before_hash, after_hash = digest(BEFORE), digest(AFTER)
    base_url = f"http://127.0.0.1:{free_port()}"
    with tempfile.TemporaryDirectory(prefix="table-data-diff-browser-", dir=temp_root) as directory:
        work = Path(directory)
        process = start_server(base_url, work)
        try:
            verify_page(base_url, work / "表数据差异.csv")
        finally:
            stop_server(process)
        verify_csv(work / "表数据差异.csv")

    assert digest(BEFORE) == before_hash and digest(AFTER) == after_hash, "页面比较修改了样例数据库"
    print("通过：Chromium 完成两份样例上传、组合键选择、四条差异检查、类型筛选、CSV 下载；数据库 SHA-256 未改变。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"浏览器冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1)
