#!/usr/bin/env python3
"""通过真实 CLI、网页服务和示例查询检查结果图表。"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from smoke_query_notebook import ROOT, free_port, request, start_server, stop_server, wait_for_server

SQL = "SELECT status, total_amount FROM orders ORDER BY order_id"
SVG = {"svg": "http://www.w3.org/2000/svg"}


def check_browser_chart_flow(
    base_url: str,
    scratch: Path,
    expected_rows: list[list[object]],
    expected_sums: dict[str, float],
    expected_counts: dict[str, int],
    expected_averages: dict[str, float],
) -> bool:
    if importlib.util.find_spec("playwright") is None:
        print("未安装 Playwright，跳过浏览器点击与 PNG 下载检查。")
        return False

    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(accept_downloads=True)
        page_errors: list[str] = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.goto(base_url, wait_until="networkidle")
        page.locator("#sql-editor").fill(SQL)
        page.get_by_role("button", name="运行查询").click()
        page.locator("#query-result-table tbody tr, #query-error:not(.hidden)").first.wait_for()
        assert page.locator("#query-result-table tbody tr").count(), (
            f"浏览器查询没有显示结果表，页面错误：{page_errors}，提示：{page.locator('#query-error').inner_text()}"
        )
        page.locator("#query-chart .query-chart-bar").first.wait_for()

        table_rows = page.locator("#query-result-table tbody tr").all()
        assert len(table_rows) == len(expected_rows), (
            f"浏览器结果表行数与 SQLite 查询结果不一致：{len(table_rows)} != {len(expected_rows)}"
        )
        for row_index, (table_row, expected_row) in enumerate(zip(table_rows, expected_rows)):
            displayed_values = table_row.locator("td").all_text_contents()
            assert len(displayed_values) == len(expected_row), (
                f"浏览器结果表第 {row_index + 1} 行列数不一致：{displayed_values} != {expected_row}"
            )
            for column_index, (displayed_value, expected_value) in enumerate(zip(displayed_values, expected_row)):
                if isinstance(expected_value, (int, float)):
                    try:
                        matches = float(displayed_value) == expected_value
                    except ValueError:
                        matches = False
                else:
                    matches = displayed_value == str(expected_value)
                assert matches, (
                    f"浏览器结果表第 {row_index + 1} 行第 {column_index + 1} 列"
                    f"与 SQLite 查询结果不一致：{displayed_value!r} != {expected_value!r}"
                )

        def assert_chart_values(selector: str, expected: dict[str, float]) -> None:
            titles = page.locator(f"#query-chart {selector} title").all_text_contents()
            actual: dict[str, float] = {}
            for title in titles:
                label, value = title.rsplit("：", 1)
                actual[label] = float(value)
            assert actual.keys() == expected.keys(), f"图表分类与查询数据不一致：{actual}"
            for label, value in expected.items():
                assert abs(actual[label] - value) <= max(1e-9, abs(value) * 1e-12), (
                    f"图表数值与 SQLite 查询结果不一致：{label} {actual[label]} != {value}"
                )

        assert page.locator("#chart-type").input_value() == "bar", "查询结果默认图表不是柱状图"
        assert page.locator("#chart-aggregation").input_value() == "count", "查询结果默认聚合方式不是计数"
        assert_chart_values(".query-chart-bar", expected_counts)
        page.locator("#chart-aggregation").select_option("sum")
        assert_chart_values(".query-chart-bar", expected_sums)

        with page.expect_download(timeout=10000) as download_event:
            page.locator("#download-chart-png").click()
        bar_image = scratch / "browser-bar-chart.png"
        download_event.value.save_as(bar_image)
        bar_bytes = bar_image.read_bytes()
        assert bar_bytes[:8] == b"\x89PNG\r\n\x1a\n", "柱状图下载内容不是 PNG 图片"
        bar_width, bar_height = struct.unpack(">II", bar_bytes[16:24])
        assert bar_width > 0 and bar_height > 0, "柱状图 PNG 尺寸无效"

        page.locator("#chart-type").select_option("line")
        assert page.locator("#query-chart polyline").count() == 1, "折线图切换后没有折线"
        assert_chart_values(".query-chart-point", expected_sums)
        with page.expect_download(timeout=10000) as download_event:
            page.locator("#download-chart-png").click()
        line_image = scratch / "browser-line-chart.png"
        download_event.value.save_as(line_image)
        assert line_image.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", "折线图下载内容不是 PNG 图片"

        page.locator("#chart-aggregation").select_option("average")
        assert_chart_values(".query-chart-point", expected_averages)
        page.locator("#chart-aggregation").select_option("count")
        assert_chart_values(".query-chart-point", expected_counts)

        page.screenshot(path=str(scratch / "query-chart-page.png"), full_page=True)
        page.locator("#return-query-table").click()
        assert page.locator("#query-result-table").is_visible(), "返回原结果表操作没有显示查询结果"
        browser.close()

    return True


def main() -> int:
    scout = shutil.which("sqlite-scout")
    if scout is None:
        raise RuntimeError("请先安装项目，再运行查询图表冒烟检查。")

    with tempfile.TemporaryDirectory(prefix=".sqlite-scout-smoke-", dir=ROOT) as directory:
        scratch = Path(directory)
        database = scratch / "orders.sqlite"
        environment = os.environ.copy()
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "data")
        environment["TMPDIR"] = str(scratch)
        subprocess.run(
            [sys.executable, str(ROOT / "examples/query_notebook/create_demo.py"), "--output", str(database)],
            cwd=ROOT, env=environment, check=True, capture_output=True, text=True,
        )
        original_hash = hashlib.sha256(database.read_bytes()).digest()
        with sqlite3.connect(database) as connection:
            expected_rows = [list(row) for row in connection.execute(SQL)]
            expected_titles = [
                f"{category}：{total:.6g}"
                for category, total in connection.execute(
                    "SELECT status, SUM(total_amount) FROM orders GROUP BY status ORDER BY MIN(order_id)"
                )
            ]
            expected_sums = dict(connection.execute(
                "SELECT status, SUM(total_amount) FROM orders GROUP BY status ORDER BY MIN(order_id)"
            ))
            expected_counts = dict(connection.execute(
                "SELECT status, COUNT(*) FROM orders GROUP BY status ORDER BY MIN(order_id)"
            ))
            expected_averages = dict(connection.execute(
                "SELECT status, AVG(total_amount) FROM orders GROUP BY status ORDER BY MIN(order_id)"
            ))

        help_result = subprocess.run(
            [scout, "chart", "--help"], cwd=ROOT, env=environment,
            check=True, capture_output=True, text=True,
        )
        assert "分类" in help_result.stdout and "数值" in help_result.stdout, "图表 CLI 缺少中文帮助"
        for chart_type, mark in (("bar", "rect"), ("line", "circle")):
            output = scratch / f"orders-{chart_type}.svg"
            subprocess.run(
                [scout, "chart", str(database), SQL, "--category", "status", "--value", "total_amount",
                 "--type", chart_type, "--title", "订单金额汇总", "--output", str(output)],
                cwd=ROOT, env=environment, check=True, capture_output=True, text=True,
            )
            document = ET.parse(output).getroot()
            assert document.tag == f"{{{SVG['svg']}}}svg" and document.get("viewBox"), "导出文件不是有效 SVG"
            assert document.findtext("svg:title", namespaces=SVG) == "订单金额汇总", "导出图表未保留标题"
            titles = [node.text for node in document.findall(f".//svg:{mark}/svg:title", SVG)]
            assert titles == expected_titles, f"{chart_type} 图表分类汇总数值不正确：{titles}"
            if chart_type == "line":
                line = document.find("svg:polyline", SVG)
                assert line is not None and len(line.get("points", "").split()) == len(expected_titles), "折线缺少数据点"

        invalid_text_output = scratch / "invalid-text.svg"
        invalid_text_sql = (
            "SELECT '分类<&' || char(0) || char(1) || char(65534) AS category, "
            "SUM(total_amount) AS amount FROM orders"
        )
        subprocess.run(
            [scout, "chart", str(database), invalid_text_sql, "--category", "category", "--value", "amount",
             "--title", "标题<&\x01", "--output", str(invalid_text_output)],
            cwd=ROOT, env=environment, check=True, capture_output=True, text=True,
        )
        invalid_text_document = ET.parse(invalid_text_output).getroot()
        assert invalid_text_document.findtext("svg:title", namespaces=SVG) == "标题<&\ufffd", "非法标题字符未安全替换"
        invalid_titles = [node.text for node in invalid_text_document.findall(".//svg:rect/svg:title", SVG)]
        assert invalid_titles == ["分类<&\ufffd\ufffd\ufffd：1962"], "SQLite 分类非法字符未安全替换"

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        log_path = scratch / "server.log"
        process, log_file = start_server(scout, database, port, environment, log_path)
        try:
            wait_for_server(process, base_url + "/", log_path)
            status, _, page = request(base_url + "/")
            page_text = page.decode("utf-8")
            assert status == 200 and 'id="sql-editor"' in page_text, "真实查询网页未打开"
            assert 'id="run-query"' in page_text and 'src="/static/app.js"' in page_text, "查询网页入口未接入"
            status, _, response = request(base_url + "/api/query", method="POST", payload={"sql": SQL})
            assert status == 200, f"网页查询失败：{response.decode('utf-8', errors='replace')}"
            result = json.loads(response)
            assert result["columns"] == ["status", "total_amount"], "网页查询字段不正确"
            assert result["rows"] == expected_rows and result["count"] == len(expected_rows), "网页查询结果不正确"
            status, _, response = request(base_url + "/api/query", method="POST", payload={
                "sql": "SELECT 9007199254740992 AS category, 1 AS amount "
                       "UNION ALL SELECT 9007199254740993, 2",
            })
            assert status == 200, "网页大整数分类查询失败"
            assert json.loads(response)["integer_cells"] == [
                [0, 0, "9007199254740992"], [1, 0, "9007199254740993"],
            ], "网页大整数分类丢失精度"
            status, _, script = request(base_url + "/static/app.js")
            script_text = script.decode("utf-8")
            assert status == 200, "网页图表脚本未加载"
            for marker in ("chart-category", "chart-value", "chart-type", "query-chart", "柱状图", "折线图"):
                assert marker in script_text, f"网页图表缺少操作：{marker}"
            assert "renderQueryChart(payload, rows)" in script_text and "drawQueryChart(preview" in script_text, "查询结果未接入图表绘制"
            browser_checked = check_browser_chart_flow(
                base_url, scratch, expected_rows, expected_sums, expected_counts, expected_averages
            )
        finally:
            stop_server(process, log_file)

        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "图表查询修改了源数据库"
    browser_result = "真实浏览器已生成两种 PNG 图表并验证聚合和返回结果表" if browser_checked else "真实网页查询及图表资源正常"
    print(f"查询图表冒烟通过：CLI 已导出有效柱状图和折线图，{browser_result}。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
