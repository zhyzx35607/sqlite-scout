#!/usr/bin/env python3
"""通过真实 CLI、网页服务和示例查询检查结果图表。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from smoke_query_notebook import ROOT, free_port, request, start_server, stop_server, wait_for_server

SQL = "SELECT status, total_amount FROM orders ORDER BY order_id"
SVG = {"svg": "http://www.w3.org/2000/svg"}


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
        finally:
            stop_server(process, log_file)

        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "图表查询修改了源数据库"
    print("查询图表冒烟通过：CLI 已导出有效柱状图和折线图，真实网页查询及图表资源正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
