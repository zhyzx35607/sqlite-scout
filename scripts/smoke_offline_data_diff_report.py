#!/usr/bin/env python3
"""通过已安装的 Chromium 验证独立离线表数据差异报告。"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TABLE = "records"
KEY_COLUMNS = ("区域", "编号")
INJECTION_PAYLOAD = (
    '</pre><script>window.__offline_report_injected = true;</script>'
    '<img id="offline-injected-marker" '
    'src="https://offline-report.invalid/pixel" '
    'onerror="window.__offline_report_injected = true">'
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def create_database(path: Path, rows: list[tuple[object, ...]]) -> None:
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as database:
        database.execute(
            'CREATE TABLE "records" ('
            '"区域" TEXT NOT NULL, '
            '"编号" INTEGER NOT NULL, '
            '"内容" TEXT, '
            '"备注" TEXT, '
            'PRIMARY KEY ("区域", "编号"))'
        )
        database.executemany('INSERT INTO "records" VALUES (?, ?, ?, ?)', rows)


def cli_environment(scratch: Path) -> dict[str, str]:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    if environment.get("PYTHONPATH"):
        source_path = os.pathsep.join((source_path, environment["PYTHONPATH"]))
    environment["PYTHONPATH"] = source_path
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
    environment["TMPDIR"] = str(scratch)
    return environment


def export_report(before: Path, after: Path, report: Path, scratch: Path) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "sqlite_scout",
            "table-data-diff",
            str(before),
            str(after),
            "--table",
            TABLE,
            "--key",
            ",".join(KEY_COLUMNS),
            "--type",
            "修改",
            "--markdown",
            str(report.with_suffix(".md")),
            "--html",
            str(report),
        ],
        cwd=ROOT,
        env=cli_environment(scratch),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    require(
        completed.returncode == 0,
        "离线 HTML 报告导出失败（退出码 "
        f"{completed.returncode}）：\n{completed.stdout}{completed.stderr}",
    )
    require(report.is_file(), "CLI 未生成离线 HTML 报告")
    markdown = report.with_suffix(".md")
    require(markdown.is_file(), "CLI 未生成原有 Markdown 差异报告")
    require("已导出离线 HTML 差异报告" in completed.stdout, "CLI 未确认离线 HTML 报告导出")
    markdown_text = markdown.read_text(encoding="utf-8")
    require("# SQLite 表数据差异报告" in markdown_text, "Markdown 差异报告标题不正确")
    require(
        "（SQL NULL）" in markdown_text and "（空字符串）" in markdown_text,
        "Markdown 差异报告未区分 SQL NULL 与空字符串",
    )


def find_record(page, region: str, number: int):
    record = (
        page.locator("#records details.record")
        .filter(has_text=f"区域 = 文本：{region}")
        .filter(has_text=f"编号 = 整数：{number}")
    )
    require(record.count() == 1, f"未找到唯一差异记录：区域={region}，编号={number}")
    return record


def verify_browser(report: Path, screenshot: Path) -> None:
    from playwright.sync_api import sync_playwright

    external_requests: list[str] = []
    page_errors: list[str] = []
    console_errors: list[str] = []

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Exception as error:
            raise RuntimeError(
                "无法启动 Playwright Chromium；请先安装浏览器："
                "python -m playwright install chromium"
            ) from error

        context = browser.new_context()
        context.set_offline(True)

        def block_http_requests(route) -> None:
            url = route.request.url
            if url.lower().startswith(("http://", "https://")):
                external_requests.append(url)
                route.abort()
            else:
                route.continue_()

        context.route("**/*", block_http_requests)
        page = context.new_page()
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on(
            "console",
            lambda message: console_errors.append(message.text)
            if message.type == "error"
            else None,
        )
        page.on(
            "request",
            lambda request: external_requests.append(request.url)
            if request.url.lower().startswith(("http://", "https://"))
            else None,
        )

        try:
            page.goto(report.resolve().as_uri(), wait_until="load")
            require(page.url.startswith("file://"), "报告未通过 file:// 本地文件方式打开")
            require(page.locator("html[lang='zh-CN']").count() == 1, "报告页面语言标记不正确")
            require("表数据差异离线报告" in page.title(), "报告标题不正确")
            require(page.locator("#records details.record").count() == 3, "--type 修改应作为初始筛选且仍保留全部报告数据")
            require(page.locator("#category-filter").input_value() == "修改", "CLI 指定的初始差异类型未应用")
            require(page.locator("#counts .count.added strong").inner_text() == "1", "新增记录数量不正确")
            require(page.locator("#counts .count.deleted strong").inner_text() == "1", "删除记录数量不正确")
            require(page.locator("#counts .count.modified strong").inner_text() == "3", "修改记录数量不正确")
            require(page.locator("#result-count").inner_text() == "显示 3 条差异", "初始筛选后的差异总数不正确")

            category_filter = page.locator("#category-filter")
            records = page.locator("#records details.record")
            for category, expected_count in (("新增", 1), ("删除", 1), ("修改", 3)):
                category_filter.select_option(category)
                require(
                    records.count() == expected_count,
                    f"按“{category}”筛选后的记录数不正确：{records.count()}",
                )
            category_filter.select_option("全部")
            require(records.count() == 5, "切换到全部类型后未显示完整差异记录")

            search = page.locator("#key-search")
            search.fill("华北")
            require(records.count() == 1, "按复合键首列值搜索未定位到唯一记录")
            require("修改" in records.first.inner_text(), "复合键搜索定位到错误记录")
            search.fill("1")
            require(records.count() == 2, "按复合键第二列值搜索未返回两条匹配记录")
            search.fill("不存在的键")
            require(records.count() == 0, "无匹配搜索仍显示了差异记录")
            require(page.locator("#result-count").inner_text() == "显示 0 条差异", "无匹配结果提示不正确")
            search.fill("")
            require(records.count() == 5, "清空搜索后未恢复全部差异记录")

            null_to_empty = find_record(page, "华东", 1)
            null_to_empty.locator("summary").click()
            null_row = null_to_empty.locator("tbody tr").filter(has_text="备注")
            require(null_row.count() == 1, "NULL 到空字符串的备注差异不存在")
            require(null_row.locator("td").nth(0).locator(".value-kind").inner_text() == "（SQL NULL）", "变化前 SQL NULL 显示不正确")
            empty_after = null_row.locator("td").nth(1)
            require(empty_after.locator(".value-kind").inner_text() == "（空字符串）", "变化后空字符串未与 SQL NULL 区分")
            require(empty_after.locator("pre").inner_text() == '""', "空字符串可视化内容不正确")

            empty_to_null = find_record(page, "华东", 2)
            empty_to_null.locator("summary").click()
            reverse_row = empty_to_null.locator("tbody tr").filter(has_text="备注")
            require(reverse_row.count() == 1, "空字符串到 NULL 的备注差异不存在")
            require(reverse_row.locator("td").nth(0).locator(".value-kind").inner_text() == "（空字符串）", "变化前空字符串未正确显示")
            require(reverse_row.locator("td").nth(1).locator(".value-kind").inner_text() == "（SQL NULL）", "变化后 SQL NULL 显示不正确")

            injection_record = find_record(page, "华北", 1)
            injection_record.locator("summary").click()
            payload_row = injection_record.locator("tbody tr").filter(has_text="内容")
            require(payload_row.count() == 1, "HTML 注入字符串差异不存在")
            require(
                payload_row.locator("td").nth(0).locator("pre").inner_text() == INJECTION_PAYLOAD,
                "HTML 注入字符串未作为原文显示",
            )
            require(page.evaluate("() => window.__offline_report_injected") is None, "报告执行了数据库中的脚本内容")
            require(page.locator("#records #offline-injected-marker").count() == 0, "报告将数据库内容解析成了 HTML 元素")
            require(page.locator("#records script").count() == 0, "报告明细中出现了可执行脚本元素")

            category_filter.select_option("全部")
            for region, number in (("华东", 1), ("华东", 2), ("华北", 1)):
                record = find_record(page, region, number)
                if record.locator("summary").get_attribute("aria-expanded") != "true":
                    record.locator("summary").click()
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshot), full_page=True)
            require(not external_requests, f"离线报告发出了 HTTP(S) 请求：{external_requests}")
            require(not page_errors, f"浏览器执行报告时发生 JavaScript 错误：{page_errors}")
            require(not console_errors, f"浏览器控制台出现错误：{console_errors}")
        finally:
            context.close()
            browser.close()


def run(scratch: Path, screenshot: Path) -> int:
    scratch.mkdir(parents=True, exist_ok=True)
    before = scratch / "变化前.sqlite"
    after = scratch / "变化后.sqlite"
    report = scratch / "离线差异报告.html"
    create_database(
        before,
        [
            ("华东", 1, "旧商品", None),
            ("华东", 2, "保持", ""),
            ("华北", 1, INJECTION_PAYLOAD, "旧值"),
            ("华南", 3, "待删除", "删除前"),
            ("华南", 4, "保持不变", "相同备注"),
        ],
    )
    create_database(
        after,
        [
            ("华东", 1, "新商品", ""),
            ("华东", 2, "保持", None),
            ("华北", 1, "已替换", "新值"),
            ("华东", 4, "新增商品", "新增备注"),
            ("华南", 4, "保持不变", "相同备注"),
        ],
    )
    original_hashes = {before: digest(before), after: digest(after)}

    try:
        export_report(before, after, report, scratch)
        verify_browser(report, screenshot)
    finally:
        for database, expected_hash in original_hashes.items():
            require(digest(database) == expected_hash, f"比较过程修改了输入数据库：{database.name}")

    print("通过：同次 CLI 导出 Markdown 与 HTML，Markdown 保留 SQL NULL/空字符串标记。")
    print("通过：离线 file:// Chromium 验证类别筛选、复合主键搜索、前后值并列、SQL NULL/空字符串区分、恶意内容按文本展示及无 HTTP(S) 请求。")
    print("通过：输入数据库比较前后 SHA-256 一致，数据库只读断言成立。")
    print(f"离线报告：{report}")
    print(f"Markdown 报告：{report.with_suffix('.md')}")
    print(f"验收截图：{screenshot}")
    print(f"变化前数据库 SHA-256：{hashlib.sha256(before.read_bytes()).hexdigest()}")
    print(f"变化后数据库 SHA-256：{hashlib.sha256(after.read_bytes()).hexdigest()}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        help="保留本轮生成的 Markdown/HTML 报告、合成数据库和浏览器截图",
    )
    arguments = parser.parse_args()

    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as error:
        raise RuntimeError(
            "缺少 Playwright Python 包；请安装 playwright，并运行 "
            "python -m playwright install chromium"
        ) from error

    if arguments.artifacts_dir:
        artifacts = arguments.artifacts_dir.expanduser().resolve()
        return run(artifacts, artifacts / "离线数据差异报告.png")

    temp_root = Path(tempfile.gettempdir()) / "sqlite-scout-offline-data-diff"
    temp_root.mkdir(parents=True, exist_ok=True)
    screenshot = temp_root / "offline-data-diff-report.png"
    with tempfile.TemporaryDirectory(prefix="offline-data-diff-report-", dir=temp_root) as directory:
        return run(Path(directory).resolve(), screenshot)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"离线数据差异报告冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1)
