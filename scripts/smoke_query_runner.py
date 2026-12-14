#!/usr/bin/env python3
"""通过真实 CLI 和网页服务验证查询、分页、导出及历史重开。"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from smoke_query_notebook import ROOT, free_port, request, start_server, stop_server, wait_for_server


DATABASE = ROOT / "examples/data_profile/orders.sqlite"
SQL = "SELECT order_id, region, amount, status FROM orders ORDER BY order_id"
INVALID_SQL = "SELECT order_id\nFROM orders\nWHERE = 1"


def cli_result(command: list[str], environment: dict[str, str]) -> str:
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def assert_json_export(
    document: dict[str, Any], expected_columns: list[str], expected_rows: list[list[Any]], label: str
) -> None:
    assert document.get("columns") == expected_columns and document.get("rows") == expected_rows, (
        f"{label} 内容与示例数据库不一致"
    )
    metadata = document.get("metadata")
    assert isinstance(metadata, dict), f"{label} 元信息缺失"
    assert metadata.get("row_count") == len(expected_rows), f"{label} 元信息行数不匹配"
    generated_at = datetime.fromisoformat(metadata["generated_at"].replace("Z", "+00:00"))
    assert generated_at.tzinfo is not None and generated_at.utcoffset() == timedelta(0), (
        f"{label} 生成时间不是 UTC"
    )


def main() -> int:
    scout = shutil.which("sqlite-scout")
    if scout is None:
        raise RuntimeError("请先安装项目，再运行查询运行器冒烟检查。")

    with tempfile.TemporaryDirectory(prefix=".query-runner-smoke-", dir=ROOT) as temporary_directory:
        scratch = Path(temporary_directory)
        data_directory = scratch / "data"
        environment = os.environ.copy()
        environment["SQLITE_SCOUT_DATA_DIR"] = str(data_directory)
        environment["TMPDIR"] = str(scratch)
        csv_path = scratch / "orders-cli.csv"
        json_path = scratch / "orders-cli.json"
        log_path = scratch / "web.log"
        process = None
        log_file = None

        original_hash = hashlib.sha256(DATABASE.read_bytes()).digest()
        with sqlite3.connect(f"file:{DATABASE.resolve()}?mode=ro", uri=True) as connection:
            expected_columns = ["order_id", "region", "amount", "status"]
            expected_rows = [
                list(row)
                for row in connection.execute(
                    "SELECT order_id, region, amount, status FROM orders ORDER BY order_id"
                )
            ]

        help_text = cli_result([scout, "query", "--help"], environment)
        assert "用法：" in help_text and "历史" in help_text and "导出" in help_text, (
            "查询 CLI 帮助未显示简体中文功能说明"
        )

        generated_output = cli_result(
            [scout, "query", str(DATABASE), "--table", "orders", "--columns", "order_id,region", "--page-size", "2"],
            environment,
        )
        assert "1" in generated_output and "华东" in generated_output and "第 1 页" in generated_output, (
            "CLI 未能从表名和字段生成可执行查询"
        )

        first_page = cli_result(
            [scout, "query", str(DATABASE), SQL, "--page-size", "3"],
            environment,
        )
        second_page = cli_result(
            [scout, "query", str(DATABASE), SQL, "--page", "2", "--page-size", "3"],
            environment,
        )
        assert all(str(row[0]) in first_page for row in expected_rows[:3]), "CLI 第一页缺少预期订单"
        assert all(str(row[0]) in second_page for row in expected_rows[3:6]), "CLI 第二页缺少预期订单"
        assert "第 1 页" in first_page and "有下一页" in first_page, "CLI 第一页分页状态不正确"
        assert "第 2 页" in second_page and "耗时 " in second_page, "CLI 第二页或执行耗时未显示"

        csv_output = cli_result(
            [scout, "query", str(DATABASE), SQL, "--csv", str(csv_path), "--format", "csv"],
            environment,
        )
        json_output = cli_result(
            [scout, "query", str(DATABASE), SQL, "--csv", str(json_path), "--format", "json"],
            environment,
        )
        assert f"导出完整结果 {len(expected_rows)} 行" in csv_output, "CLI CSV 导出行数不正确"
        assert "格式：JSON" in json_output, "CLI JSON 导出格式未报告"
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            exported_csv = list(csv.reader(handle))
        assert exported_csv == [
            expected_columns,
            *[["" if value is None else str(value) for value in row] for row in expected_rows],
        ], "CLI CSV 文件内容与示例数据库不一致"
        cli_json = json.loads(json_path.read_text(encoding="utf-8"))
        assert_json_export(cli_json, expected_columns, expected_rows, "CLI JSON 文件")

        history_text = cli_result([scout, "query", str(DATABASE), "--history"], environment)
        history_record = next(
            (line.split("\t", 2) for line in history_text.splitlines() if line.endswith(SQL)),
            None,
        )
        assert history_record is not None, "CLI 查询历史中没有刚执行的 SQL"
        history_id = history_record[0]
        reopened_output = cli_result(
            [scout, "query", str(DATABASE), "--open", history_id, "--page-size", "3"],
            environment,
        )
        assert "第 1 页" in reopened_output and "华东" in reopened_output, "CLI 无法重新执行历史查询"

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        process, log_file = start_server(scout, DATABASE, port, environment, log_path)
        try:
            wait_for_server(process, base_url + "/", log_path)
            status, _, page_bytes = request(base_url + "/")
            page = page_bytes.decode("utf-8")
            assert status == 200 and 'id="sql-editor"' in page and 'id="run-query"' in page, (
                "真实网页服务没有打开 SQL 查询界面"
            )
            assert "历史查询" in page and "CSV" in page and "JSON" in page, "查询网页缺少历史或导出操作"

            status, _, response = request(
                base_url + "/api/query",
                method="POST",
                payload={"sql": SQL, "page": 1, "page_size": 3},
            )
            assert status == 200, f"网页第一页查询失败：{response.decode('utf-8', errors='replace')}"
            web_first = json.loads(response)
            assert web_first["columns"] == expected_columns and web_first["rows"] == expected_rows[:3], (
                "网页第一页列或数据与数据库不一致"
            )
            assert web_first["page"] == 1 and web_first["page_size"] == 3 and web_first["has_more"], (
                "网页第一页分页信息不正确"
            )
            assert web_first["elapsed_ms"] >= 0, "网页查询未返回执行耗时"

            status, _, response = request(
                base_url + "/api/query",
                method="POST",
                payload={"sql": SQL, "page": 2, "page_size": 3},
            )
            assert status == 200, f"网页第二页查询失败：{response.decode('utf-8', errors='replace')}"
            web_second = json.loads(response)
            assert web_second["rows"] == expected_rows[3:6] and web_second["page"] == 2, (
                "网页第二页结果不正确"
            )

            status, _, response = request(
                base_url + "/api/query",
                method="POST",
                payload={"sql": INVALID_SQL},
            )
            assert status == 400, "网页没有拒绝语法错误 SQL"
            error = json.loads(response)
            assert error["location"] == {"line": 3, "column": 7}, "网页 SQL 错误定位行列不正确"

            status, headers, response = request(
                base_url + "/query.csv",
                method="POST",
                payload={"sql": SQL},
            )
            assert status == 200 and "text/csv" in headers.get("Content-Type", ""), "网页 CSV 导出失败"
            web_csv = list(csv.reader(response.decode("utf-8-sig").splitlines()))
            assert web_csv == [
                expected_columns,
                *[["" if value is None else str(value) for value in row] for row in expected_rows],
            ], "网页 CSV 内容与示例数据库不一致"

            status, headers, response = request(
                base_url + "/query.json",
                method="POST",
                payload={"sql": SQL},
            )
            assert status == 200 and "application/json" in headers.get("Content-Type", ""), "网页 JSON 导出失败"
            web_json = json.loads(response)
            assert_json_export(web_json, expected_columns, expected_rows, "网页 JSON 文件")

            status, _, response = request(
                base_url + "/api/query-from-table",
                method="POST",
                payload={"table": "orders", "columns": ["order_id", "region"]},
            )
            assert status == 200, f"网页从表格生成查询失败：{response.decode('utf-8', errors='replace')}"
            generated_sql = json.loads(response)["sql"]
            status, _, response = request(
                base_url + "/api/query",
                method="POST",
                payload={"sql": generated_sql, "page_size": 2},
            )
            assert status == 200 and json.loads(response)["rows"] == [row[:2] for row in expected_rows[:2]], (
                "网页生成的基础查询结果不正确"
            )

            status, _, response = request(base_url + "/api/query/history")
            assert status == 200, f"网页读取查询历史失败：{response.decode('utf-8', errors='replace')}"
            history_records = json.loads(response)["queries"]
            matching_history = next((item for item in history_records if item["sql"] == SQL), None)
            assert matching_history is not None, "网页查询历史没有记录刚执行的 SQL"

            stop_server(process, log_file)
            process = None
            log_file = None
            process, log_file = start_server(scout, DATABASE, port, environment, log_path)
            wait_for_server(process, base_url + "/", log_path)
            status, _, response = request(
                base_url + "/api/query/history",
            )
            assert status == 200, f"网页重启后读取历史失败：{response.decode('utf-8', errors='replace')}"
            reopened_history = json.loads(response)["queries"]
            reopened_record = next(
                (item for item in reopened_history if item["id"] == matching_history["id"]),
                None,
            )
            assert reopened_record is not None, "网页重启后历史查询记录没有保留"
            status, _, response = request(
                base_url + "/api/query",
                method="POST",
                payload={"sql": reopened_record["sql"], "page": 1, "page_size": 50},
            )
            assert status == 200, f"网页重新执行历史查询失败：{response.decode('utf-8', errors='replace')}"
            reopened_web = json.loads(response)
            assert reopened_web["sql"] == SQL and reopened_web["rows"] == expected_rows[:50], (
                "网页重启后重新打开历史查询结果不正确"
            )
        finally:
            if process is not None and log_file is not None:
                stop_server(process, log_file)

        assert hashlib.sha256(DATABASE.read_bytes()).digest() == original_hash, "只读查询或导出修改了源数据库"

    print("查询运行器冒烟通过：CLI 和真实网页已验证分页、耗时、SQL 错误定位、CSV/JSON 导出及历史重开。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
