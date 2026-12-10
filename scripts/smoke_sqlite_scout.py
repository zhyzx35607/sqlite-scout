#!/usr/bin/env python3
"""安装并端到端检查 SQLite Scout，无需浏览器或外部服务。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parents[1]
QUERY = "SELECT name FROM customers ORDER BY id"
EXPECTED_NAMES = ["林晓", "周宁", "陈默", "赵晨", "苏晴"]


def request(url: str, *, method: str = "GET", payload: Optional[dict] = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    with urlopen(Request(url, data=data, headers=headers, method=method), timeout=5) as response:
        return response.status, response.headers, response.read()


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def wait_for_server(process: subprocess.Popen, url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页进程提前退出：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            status, _, _ = request(url)
            if status == 200:
                return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待网页启动超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def verify_related_rows(scout: Path, scratch: Path, environment: dict[str, str]) -> None:
    database = scratch / "related-shop.db"
    subprocess.run(
        [sys.executable, str(ROOT / "examples/related_rows/create_demo.py"), "--output", str(database)],
        cwd=ROOT,
        env=environment,
        check=True,
    )
    port = free_port()
    log_path = scratch / "related-server.log"
    with log_path.open("w", encoding="utf-8") as log_file:
        server = subprocess.Popen(
            [str(scout), "open", str(database), "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
            cwd=ROOT,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        base_url = f"http://127.0.0.1:{port}"
        try:
            wait_for_server(server, base_url + "/", log_path)
            original_hash = hashlib.sha256(database.read_bytes()).digest()

            _, _, table_bytes = request(f"{base_url}/api/table/customers?page=1&page_size=10")
            table = json.loads(table_bytes)
            assert table["primary_key"] == ["customer_id", "region"], "复合主键顺序不正确"

            customer_key = {"customer_id": 101, "region": "上海"}
            customer_query = urlencode({"key": json.dumps(customer_key, ensure_ascii=False)})
            _, _, customer_bytes = request(f"{base_url}/api/record/customers?{customer_query}")
            customer = json.loads(customer_bytes)
            orders_relation = next(item for item in customer["relationships"] if item["direction"] == "incoming")
            assert orders_relation["source"] == "database", "数据库外键来源标记不正确"
            assert orders_relation["count"] == 2, "复合外键的反向引用数量不正确"
            orders_query = urlencode(
                {"key": json.dumps(customer_key, ensure_ascii=False), "relation": orders_relation["id"]}
            )
            _, _, orders_bytes = request(f"{base_url}/api/related/customers?{orders_query}")
            orders = json.loads(orders_bytes)
            assert orders["query"]["parameters"] == [101, "上海", 25, 0], "关联查询没有返回实际绑定条件"
            assert "LIMIT ? OFFSET ?" in orders["query"]["sql"], "关联查询没有显示分页条件"
            with sqlite3.connect(database) as connection:
                expected_orders = {
                    row[0]
                    for row in connection.execute(
                        "SELECT order_id FROM orders WHERE customer_id = ? AND customer_region = ?",
                        (customer_key["customer_id"], customer_key["region"]),
                    )
                }
            assert {row["order_id"] for row in orders["rows"]} == expected_orders, "复合外键结果与 SQL 不一致"

            order_key = {"order_id": 5001}
            order_query = urlencode({"key": json.dumps(order_key)})
            _, _, order_bytes = request(f"{base_url}/api/record/orders?{order_query}")
            order = json.loads(order_bytes)
            customer_relation = next(item for item in order["relationships"] if item["direction"] == "outgoing")
            assert customer_relation["count"] == 1, "正向复合外键数量不正确"
            customer_query = urlencode(
                {"key": json.dumps(order_key), "relation": customer_relation["id"]}
            )
            _, _, customer_result = request(f"{base_url}/api/related/orders?{customer_query}")
            assert json.loads(customer_result)["rows"][0]["customer_id"] == 101
            items_relation = next(item for item in order["relationships"] if item["direction"] == "incoming")
            assert items_relation["count"] == 2, "订单反向引用明细的数量不正确"
            items_query = urlencode(
                {"key": json.dumps(order_key), "relation": items_relation["id"]}
            )
            _, _, items_bytes = request(f"{base_url}/api/related/orders?{items_query}")
            items = json.loads(items_bytes)
            with sqlite3.connect(database) as connection:
                expected_items = set(
                    connection.execute(
                        "SELECT order_id, line_no FROM order_items WHERE order_id = ?", (5001,)
                    ).fetchall()
                )
            assert {(row["order_id"], row["line_no"]) for row in items["rows"]} == expected_items

            for order_id in (5998, 5999):
                _, _, dangling_bytes = request(
                    f"{base_url}/api/record/orders?{urlencode({'key': json.dumps({'order_id': order_id})})}"
                )
                dangling = json.loads(dangling_bytes)
                customer_relation = next(item for item in dangling["relationships"] if item["direction"] == "outgoing")
                assert customer_relation["count"] == 0, "空值或不存在的客户不应产生关联记录"
                related_query = urlencode(
                    {"key": json.dumps({"order_id": order_id}), "relation": customer_relation["id"]}
                )
                _, _, related_bytes = request(f"{base_url}/api/related/orders?{related_query}")
                assert json.loads(related_bytes)["total"] == 0

            empty_key = {"customer_id": 104, "region": "成都"}
            empty_query = urlencode({"key": json.dumps(empty_key, ensure_ascii=False)})
            _, _, empty_bytes = request(f"{base_url}/api/record/customers?{empty_query}")
            empty_customer = json.loads(empty_bytes)
            empty_relation = empty_customer["relationships"][0]
            assert empty_relation["count"] == 0, "空关联的记录数量应为零"
            empty_related_query = urlencode(
                {"key": json.dumps(empty_key, ensure_ascii=False), "relation": empty_relation["id"]}
            )
            _, _, empty_related_bytes = request(f"{base_url}/api/related/customers?{empty_related_query}")
            assert json.loads(empty_related_bytes)["total"] == 0
            with sqlite3.connect(database) as connection:
                empty_rows = connection.execute(
                    "SELECT order_id FROM orders WHERE customer_id = ? AND customer_region = ?",
                    (empty_key["customer_id"], empty_key["region"]),
                ).fetchall()
            assert not empty_rows, "无订单客户的直接 SQL 结果应为空"

            status, _, saved_bytes = request(
                f"{base_url}/api/related/config",
                method="POST",
                payload={
                    "table": "customers",
                    "related_table": "legacy_orders",
                    "columns": [
                        {"record_column": "customer_id", "related_column": "legacy_customer_id"},
                        {"record_column": "region", "related_column": "legacy_customer_region"},
                    ],
                },
            )
            saved_relation = json.loads(saved_bytes)["relation"]
            assert status == 200 and saved_relation["id"].startswith("manual:"), "没有保存用户指定关系"
            manual_query = urlencode(
                {
                    "key": json.dumps(customer_key, ensure_ascii=False),
                    "relation": saved_relation["id"],
                    "page": 2,
                    "page_size": 1,
                }
            )
            _, _, manual_bytes = request(f"{base_url}/api/related/customers?{manual_query}")
            manual = json.loads(manual_bytes)
            assert manual["total"] == 2 and manual["rows"][0]["legacy_order_id"] == 8002
            assert manual["query"]["parameters"] == [101, "上海", 1, 1], "手动关系查询条件或分页参数错误"

            server.terminate()
            server.wait(timeout=5)
            restarted_port = free_port()
            restarted_url = f"http://127.0.0.1:{restarted_port}"
            restarted_log = scratch / "related-server-restarted.log"
            with restarted_log.open("w", encoding="utf-8") as restarted_log_file:
                server = subprocess.Popen(
                    [str(scout), "open", str(database), "--host", "127.0.0.1", "--port", str(restarted_port), "--no-browser"],
                    cwd=ROOT,
                    env=environment,
                    stdout=restarted_log_file,
                    stderr=subprocess.STDOUT,
                )
                wait_for_server(server, restarted_url + "/", restarted_log)
                reopen_customer_query = urlencode(
                    {"key": json.dumps(customer_key, ensure_ascii=False)}
                )
                _, _, reopened_bytes = request(
                    f"{restarted_url}/api/record/customers?{reopen_customer_query}"
                )
                reopened = json.loads(reopened_bytes)
                reopened_relation = next(
                    item for item in reopened["relationships"] if item["source"] == "manual"
                )
                assert reopened_relation["count"] == 2, "重启后没有恢复本地手动关系"
                assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "关联浏览修改了源数据库"
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


def verify_row_filter(scout: Path, scratch: Path, environment: dict[str, str]) -> None:
    database = scratch / "row-filter-orders.db"
    subprocess.run(
        [sys.executable, str(ROOT / "examples/row_filter/create_demo.py"), "--output", str(database)],
        cwd=ROOT,
        env=environment,
        check=True,
    )
    original_hash = hashlib.sha256(database.read_bytes()).digest()
    filters = [
        {"field": "customer_name", "op": "contains", "value": "林"},
        {"field": "amount", "op": "range", "min": "200", "max": "600"},
        {"field": "remark", "op": "is_null"},
    ]
    columns = ["order_id", "customer_name", "amount", "remark"]
    page_size = 5
    port = free_port()
    log_path = scratch / "row-filter-server.log"
    with log_path.open("w", encoding="utf-8") as log_file:
        server = subprocess.Popen(
            [str(scout), "open", str(database), "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
            cwd=ROOT,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        base_url = f"http://127.0.0.1:{port}"
        request_body = {
            "table": "orders",
            "filters": filters,
            "columns": columns,
            "sort_by": "amount",
            "descending": False,
            "page_size": page_size,
        }
        try:
            wait_for_server(server, base_url + "/", log_path)
            with sqlite3.connect(database) as connection:
                expected_rows = connection.execute(
                    """SELECT order_id, customer_name, amount, remark FROM orders
                       WHERE instr(customer_name, ?) > 0 AND amount >= ? AND amount <= ?
                         AND remark IS NULL
                       ORDER BY amount ASC""",
                    ("林", 200, 600),
                ).fetchall()
            assert len(expected_rows) == 32, "示例订单的组合筛选基准数量不正确"

            request_body["page"] = 2
            status, _, page_bytes = request(base_url + "/api/filter", method="POST", payload=request_body)
            page = json.loads(page_bytes.decode("utf-8"))
            expected_page = expected_rows[page_size : page_size * 2]
            assert status == 200 and page["total"] == len(expected_rows), "网页筛选总数与 SQLite 直接查询不一致"
            assert page["rows"] == [list(row) for row in expected_page], "网页筛选翻页或排序结果不正确"
            assert page["page"] == 2 and page["pages"] == 7, "网页筛选分页信息不正确"
            assert "?" in page["sql"] and page["params"], "网页未返回参数化 SQL 与实际参数"

            status, headers, csv_bytes = request(base_url + "/filter.csv", method="POST", payload=request_body)
            exported_rows = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
            assert status == 200 and "text/csv" in headers.get("Content-Type", ""), "网页筛选没有返回 CSV"
            assert len(exported_rows) == len(expected_rows) + 1, "网页 CSV 只导出了当前页或总数不正确"
            assert exported_rows[0] == columns, "网页 CSV 展示列顺序不正确"
            assert exported_rows[1:] == [["" if value is None else str(value) for value in row] for row in expected_rows], (
                "网页 CSV 与 SQLite 直接查询结果不一致"
            )

            cli_base = [
                str(scout), "filter", str(database), "orders",
                "--contains", "customer_name=林", "--range", "amount=200,600", "--null", "remark",
                "--columns", ",".join(columns), "--sort", "amount", "--page-size", str(page_size),
            ]
            cli_page = subprocess.run(
                cli_base + ["--page", "2"], cwd=ROOT, env=environment,
                check=True, capture_output=True, text=True, encoding="utf-8",
            )
            assert all(str(row[0]) in cli_page.stdout for row in expected_page), "CLI 筛选页与网页结果不一致"

            cli_csv_path = scratch / "row-filter-cli.csv"
            subprocess.run(
                cli_base + ["--csv", str(cli_csv_path)], cwd=ROOT, env=environment, check=True,
                capture_output=True, text=True, encoding="utf-8",
            )
            with cli_csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
                cli_csv_rows = list(csv.reader(csv_file))
            assert cli_csv_rows == exported_rows, "CLI 与网页筛选 CSV 不一致"
            assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "网页或 CLI 筛选修改了源数据库"
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


def verify_cli_help(scout: Path, environment: dict[str, str]) -> None:
    checks = (
        (["--help"], ("用法：", "选项：")),
        (["demo", "--help"], ("数据库", "主机地址", "端口")),
        (["open", "--help"], ("数据库", "主机地址", "端口")),
        (["query", "--help"], ("数据库", "只读SQL", "最大行数")),
        (["filter", "--help"], ("数据库", "表名", "页码", "每页行数")),
        (["diff", "--help"], ("变化前数据库", "变化后数据库")),
    )
    for arguments, expected in checks:
        result = subprocess.run(
            [str(scout), *arguments], cwd=ROOT, env=environment,
            check=True, capture_output=True, text=True, encoding="utf-8",
        )
        assert all(label in result.stdout for label in expected), f"命令行帮助缺少简体中文文案：{arguments}"
        assert "usage:" not in result.stdout, f"命令行帮助仍显示英文标题：{arguments}"
        for placeholder in (" database", " table ", " sql ", " HOST", " PORT", " PAGE", " PAGE_SIZE", " MAX_ROWS"):
            assert placeholder not in result.stdout, f"命令行帮助仍显示英文占位符 {placeholder}：{arguments}"


def verify_snapshot_diff(python: Path, scout: Path, scratch: Path, environment: dict[str, str]) -> None:
    before = ROOT / "examples/snapshot_diff/before.db"
    after = ROOT / "examples/snapshot_diff/after.db"
    original_hashes = [hashlib.sha256(path.read_bytes()).digest() for path in (before, after)]
    report = scratch / "snapshot-diff.html"
    result = subprocess.run(
        [str(python), "-m", "sqlite_scout.snapshot_diff", str(before), str(after), "--html", str(report)],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    for expected in (
        "新增表",
        "audit_log",
        "删除表",
        "legacy_notes",
        "字段变化",
        "+ 字段 city",
        "- 字段 email",
        "没有可用主键或关联键",
    ):
        assert expected in result.stdout, f"快照终端摘要缺少：{expected}"
    assert "库存商品 A" not in result.stdout, "无键表的记录不应出现在终端摘要中"
    html_report = report.read_text(encoding="utf-8")
    assert "<details" in html_report and "金卡" in html_report and "林晓" in html_report, "HTML 未包含可展开的记录变化"
    assert "字段不存在" in html_report, "已删除字段在新增记录中应显示为字段不存在"
    assert "没有可用主键或关联键" in html_report and "库存商品 A" not in html_report, "无键表被错误地推测为记录变化"
    assert "--key sync_items=字段[,字段...]" in html_report, "无键表没有提示如何指定关联键"

    keyed_report = scratch / "snapshot-diff-keyed.html"
    keyed = subprocess.run(
        [
            str(python), "-m", "sqlite_scout.snapshot_diff", str(before), str(after),
            "--table", "sync_items", "--key", "sync_items=source_ref", "--html", str(keyed_report),
        ],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    keyed_html = keyed_report.read_text(encoding="utf-8")
    assert (
        "erp-A" in keyed.stdout and "erp-B" in keyed.stdout and "erp-C" in keyed.stdout
    ), "指定关联键没有识别增删改记录"
    assert (
        "erp-A" in keyed_html and "<td><pre>1</pre></td><td><pre>5</pre></td>" in keyed_html
    ), "指定关联键报告没有展示前后值"
    assert "order_lines" not in keyed_html, "表筛选仍展示了其他表"

    cli_report = scratch / "snapshot-diff-cli.html"
    cli_result = subprocess.run(
        [str(scout), "diff", str(before), str(after), "--table", "order_lines", "--html", str(cli_report)],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    cli_html = cli_report.read_text(encoding="utf-8")
    assert "主键（order_id, line_no）" in cli_result.stdout, "CLI 摘要没有识别复合主键"
    assert (
        "修改 {order_id=100, line_no=1}：quantity：1 → 2" in cli_result.stdout
    ), "CLI 摘要没有逐列显示主键记录变化"
    assert (
        "<td>quantity</td><td><pre>1</pre></td><td><pre>2</pre></td>" in cli_html
        and "（记录不存在）" in cli_html
    ), "CLI HTML 没有展示复合主键记录的逐列变化和增删记录"

    cli_keyed_report = scratch / "snapshot-diff-cli-keyed.html"
    cli_keyed = subprocess.run(
        [
            str(scout),
            "diff",
            str(before),
            str(after),
            "--table",
            "sync_items",
            "--key",
            "sync_items=source_ref",
            "--html",
            str(cli_keyed_report),
        ],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    cli_keyed_html = cli_keyed_report.read_text(encoding="utf-8")
    assert (
        "指定键（source_ref）" in cli_keyed.stdout
        and "新增 {source_ref=\"erp-C\"}" in cli_keyed.stdout
        and "删除 {source_ref=\"erp-B\"}" in cli_keyed.stdout
        and "修改 {source_ref=\"erp-A\"}：quantity：1 → 5" in cli_keyed.stdout
    ), "CLI 摘要没有按自选关联键逐列比较记录"
    assert (
        "<td>quantity</td><td><pre>1</pre></td><td><pre>5</pre></td>" in cli_keyed_html
        and "erp-A" in cli_keyed_html
        and "erp-B" in cli_keyed_html
        and "erp-C" in cli_keyed_html
    ), "CLI HTML 没有展示自选关联键的逐列变化和增删记录"

    cli_unkeyed_report = scratch / "snapshot-diff-cli-unkeyed.html"
    cli_unkeyed = subprocess.run(
        [
            str(scout),
            "diff",
            str(before),
            str(after),
            "--table",
            "sync_items",
            "--html",
            str(cli_unkeyed_report),
        ],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    cli_unkeyed_html = cli_unkeyed_report.read_text(encoding="utf-8")
    assert (
        "没有可用主键或关联键" in cli_unkeyed.stdout
        and "库存商品 A" not in cli_unkeyed.stdout
        and "没有可用主键或关联键" in cli_unkeyed_html
        and "库存商品 A" not in cli_unkeyed_html
    ), "CLI 没有按无键表规则跳过记录匹配"
    assert [hashlib.sha256(path.read_bytes()).digest() for path in (before, after)] == original_hashes, (
        "快照对比修改了源数据库"
    )


def verify_group_summary(scout: Path, scratch: Path, environment: dict[str, str]) -> None:
    database = ROOT / "examples/group_summary/orders.db"
    csv_path = scratch / "group-summary-cli.csv"
    original_hash = hashlib.sha256(database.read_bytes()).digest()
    request_body = {
        "table": "orders",
        "group_by": ["region", "product"],
        "metrics": [
            {"operation": "count"},
            {"operation": "count_non_null", "field": "amount"},
            {"operation": "sum", "field": "amount"},
            {"operation": "avg", "field": "amount"},
        ],
    }

    cli = subprocess.run(
        [
            str(scout), "summarize", str(database), "orders",
            "--group-by", "region", "--group-by", "product",
            "--count", "--count-non-null", "amount", "--sum", "amount", "--avg", "amount",
            "--show-sql", "--csv", str(csv_path),
        ],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    generated_sql = cli.stdout.splitlines()[0]
    assert generated_sql.lower().startswith("select "), "CLI 没有展示生成的汇总 SQL"
    with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
        cli_csv = list(csv.reader(csv_file))
    with sqlite3.connect(database) as connection:
        cursor = connection.execute(generated_sql)
        sql_columns = [column[0] for column in cursor.description]
        sql_rows = [list(row) for row in cursor.fetchall()]
    assert cli_csv == [sql_columns] + [
        ["" if value is None else str(value) for value in row] for row in sql_rows
    ], "CLI CSV 与直接执行展示的 SQL 不一致"

    expected = {
        (None, None): (1, 1, 100, 100.0),
        (None, "笔记本"): (2, 1, 1000, 1000.0),
        ("华东", "咖啡机"): (2, 1, 300, 300.0),
        ("华东", "笔记本"): (2, 2, 2000, 1000.0),
        ("华北", None): (1, 1, 50, 50.0),
        ("华北", "键盘"): (1, 1, 200, 200.0),
        ("华南", "咖啡机"): (2, 2, 1000, 500.0),
        ("华南", "笔记本"): (1, 1, 1500, 1500.0),
    }
    sql_result = {
        (row[0], row[1]): tuple(row[2:])
        for row in sql_rows
    }
    assert sql_result == expected, "地区与商品的订单数、非空计数、合计或平均值不正确"

    port = free_port()
    log_path = scratch / "group-summary-server.log"
    with log_path.open("w", encoding="utf-8") as log_file:
        server = subprocess.Popen(
            [str(scout), "open", str(database), "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
            cwd=ROOT,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        base_url = f"http://127.0.0.1:{port}"
        try:
            wait_for_server(server, base_url + "/", log_path)
            status, _, page = request(base_url + "/")
            page_text = page.decode("utf-8")
            assert status == 200 and "分组汇总" in page_text, "网页表详情没有分组汇总入口"
            status, _, script = request(base_url + "/static/app.js")
            assert status == 200 and b"group-summary" in script, "网页没有加载分组汇总交互代码"

            status, _, response = request(
                base_url + "/api/group-summary", method="POST", payload=request_body
            )
            summary = json.loads(response.decode("utf-8"))
            assert status == 200 and summary["sql"] == generated_sql, "网页汇总 SQL 与 CLI 不一致"
            assert summary["columns"] == sql_columns and summary["rows"] == sql_rows, "网页汇总与 CLI 生成的 SQL 不一致"
            assert summary["count"] == len(expected), "网页汇总分组数量不正确"

            status, headers, download = request(
                base_url + "/api/group-summary/csv", method="POST", payload=request_body
            )
            web_csv = list(csv.reader(io.StringIO(download.decode("utf-8-sig"))))
            assert status == 200 and "text/csv" in headers.get("Content-Type", ""), "网页没有返回汇总 CSV"
            assert web_csv == cli_csv, "网页 CSV 与 CLI CSV 不一致"
            assert web_csv == [sql_columns] + [
                ["" if value is None else str(value) for value in row] for row in sql_rows
            ], "网页 CSV 与直接执行展示的 SQL 不一致"
            assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "分组汇总修改了源数据库"
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


def verify_snapshot_diff(scout: Path, scratch: Path, environment: dict[str, str]) -> None:
    before = ROOT / "examples/snapshot_diff/before.db"
    after = ROOT / "examples/snapshot_diff/after.db"
    original_hashes = [hashlib.sha256(path.read_bytes()).digest() for path in (before, after)]
    csv_path = scratch / "orders-diff.csv"
    report = scratch / "snapshot-diff.html"
    result = subprocess.run(
        [str(scout), "diff", str(before), str(after), "--table", "orders", "--csv", str(csv_path), "--html", str(report)],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert "新增 2，删除 1，修改 2" in result.stdout, "订单差异数量不正确"
    assert "orders" in result.stdout, "CLI 没有比较订单表"
    html_report = report.read_text(encoding="utf-8")
    assert (
        "<details" in html_report and "已付款" in html_report and "待付款" in html_report
        and "新增字段" in html_report and "删除字段" in html_report
    ), "HTML 未包含逐行前后值或独立字段结构变化"
    with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
        rows = list(csv.DictReader(csv_file))
    assert rows and {"表", "变化类型", "匹配键", "字段", "变化前", "变化后"} <= set(rows[0]), "差异 CSV 列不完整"
    assert len({row["匹配键"] for row in rows if row["变化类型"] == "新增"}) == 2, "CSV 新增记录数量不正确"
    assert len({row["匹配键"] for row in rows if row["变化类型"] == "删除"}) == 1, "CSV 删除记录数量不正确"
    assert len({row["匹配键"] for row in rows if row["变化类型"] == "修改"}) == 2, "CSV 修改记录数量不正确"
    assert sum(row["变化类型"] == "修改" for row in rows) == 3, "CSV 修改字段行数不正确"
    assert any(row["字段"] == "status" and row["变化前"] == "待付款" and row["变化后"] == "已付款" for row in rows), "CSV 缺少订单状态前后值"
    assert any(row["字段"] == "total_cents" and row["变化前"] == "8800" and row["变化后"] == "9200" for row in rows), "CSV 缺少订单金额前后值"
    assert any(row["变化类型"] == "新增字段" and row["字段"] == "channel" for row in rows), "CSV 没有单独列出新增字段"
    assert any(row["变化类型"] == "删除字段" and row["字段"] == "legacy_note" for row in rows), "CSV 没有单独列出删除字段"

    keyed = subprocess.run(
        [str(scout), "diff", str(before), str(after), "--table", "orders", "--key", "orders=customer"],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert "关联键：指定键（customer）" in keyed.stdout, "CLI 没有应用用户指定的唯一匹配字段"
    assert [hashlib.sha256(path.read_bytes()).digest() for path in (before, after)] == original_hashes, "快照对比修改了源数据库"


def post_multipart(url: str, fields: dict[str, str], files: dict[str, Path]):
    boundary = "----sqlite-scout-smoke-boundary"
    chunks = []
    for name, value in fields.items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
        )
    for name, path in files.items():
        chunks.extend(
            [
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{path.name}\"\r\n".encode(),
                b"Content-Type: application/octet-stream\r\n\r\n",
                path.read_bytes(),
                b"\r\n",
            ]
        )
    chunks.append(f"--{boundary}--\r\n".encode())
    request = Request(
        url,
        data=b"".join(chunks),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except HTTPError as response:
        return response.code, json.loads(response.read())


def verify_snapshot_diff_web(base_url: str, scratch: Path) -> None:
    before = ROOT / "examples/snapshot_diff/before.db"
    after = ROOT / "examples/snapshot_diff/after.db"
    original_hashes = [hashlib.sha256(path.read_bytes()).digest() for path in (before, after)]
    status, _, page = request(base_url + "/snapshot-diff/")
    assert status == 200 and "逐行查看两份数据库的变化" in page.decode("utf-8"), "已安装网页没有提供快照对比入口"

    files = {"before": before, "after": after}
    status, inspected = post_multipart(base_url + "/snapshot-diff/api/inspect", {}, files)
    table = next(item for item in inspected["tables"] if item["name"] == "orders")
    assert status == 200 and table["before_count"] == 4 and table["after_count"] == 5, "网页没有读取两份订单快照"
    status, result = post_multipart(
        base_url + "/snapshot-diff/api/compare",
        {"table": "orders", "mode": "primary", "keys": ""},
        files,
    )
    assert status == 200 and result["counts"] == {"新增": 2, "删除": 1, "修改": 2}, "网页差异摘要不正确"
    assert {item["status"] for item in result["column_changes"]} == {"新增字段", "删除字段"}, "网页没有单独展示结构字段变化"
    changed = next(record for record in result["records"] if record["status"] == "修改")
    assert any(
        item["column"] == "status" and item["before"] == "待付款" and item["after"] == "已付款"
        for item in changed["changes"]
    ), "网页差异没有提供字段前后值"

    duplicate = scratch / "duplicate-before.db"
    shutil.copyfile(before, duplicate)
    with sqlite3.connect(duplicate) as connection:
        connection.execute(
            "INSERT INTO orders (order_id, customer, status, total_cents) VALUES (?, ?, ?, ?)",
            (1007, "林晓", "待发货", 1000),
        )
    status, payload = post_multipart(
        base_url + "/snapshot-diff/api/compare",
        {"table": "orders", "mode": "custom", "keys": "customer"},
        {"before": duplicate, "after": after},
    )
    assert status == 400 and "林晓" in payload["error"] and "重复值" in payload["error"], "网页未指出不唯一字段的具体重复值"
    assert [hashlib.sha256(path.read_bytes()).digest() for path in (before, after)] == original_hashes, "网页差异比较修改了源数据库"


def main() -> int:
    # 临时目录留在仓库工作区内，虚拟环境使用 TMPDIR/venv。
    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    scratch = Path(tempfile.mkdtemp(prefix=".sqlite-scout-smoke-", dir=ROOT))
    temp_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    environment = os.environ.copy()
    environment["TMPDIR"] = str(scratch)
    environment["PIP_CACHE_DIR"] = str(scratch / "pip-cache")
    venv = temporary_root / "venv"
    python = venv / "bin" / "python"
    scout = venv / "bin" / "sqlite-scout"
    database = scratch / "shop.sqlite"
    csv_path = scratch / "customers.csv"
    log_path = scratch / "server.log"
    server = None
    log_file = None

    try:
        subprocess.run([sys.executable, "-m", "venv", "--clear", str(venv)], cwd=ROOT, env=environment, check=True)
        subprocess.run([str(python), "-m", "pip", "install", "."], cwd=ROOT, env=environment, check=True)
        verify_cli_help(scout, environment)

        port = free_port()
        log_file = log_path.open("w", encoding="utf-8")
        server = subprocess.Popen(
            [str(scout), "demo", "--database", str(database), "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
            cwd=ROOT,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        base_url = f"http://127.0.0.1:{port}"
        wait_for_server(server, base_url + "/", log_path)
        original_hash = hashlib.sha256(database.read_bytes()).digest()

        status, _, page = request(base_url + "/")
        html = page.decode("utf-8")
        assert status == 200 and "只读模式" in html, "网页没有显示只读状态"
        assert all(text in html for text in ("lang=\"zh-CN\"", "按条件筛选", "添加条件", "搜索 / 应用筛选")), (
            "网页简体中文文案或语言标记不正确"
        )

        status, _, tables_response = request(base_url + "/api/tables")
        tables = json.loads(tables_response.decode("utf-8"))["tables"]
        assert status == 200 and any(table["name"] == "customers" for table in tables), "没有读取到示例表"

        _, _, first_page_response = request(base_url + "/api/table/customers?page=1&page_size=2")
        first_page = json.loads(first_page_response.decode("utf-8"))
        _, _, second_page_response = request(base_url + "/api/table/customers?page=2&page_size=2")
        second_page = json.loads(second_page_response.decode("utf-8"))
        assert first_page["fields"][0]["name"] == "id", "没有读取到表字段"
        assert len(first_page["rows"]) == 2 and len(second_page["rows"]) == 2, "分页预览没有返回预期行数"
        assert first_page["rows"] != second_page["rows"], "翻页没有改变预览数据"

        status, _, query_response = request(base_url + "/api/query", method="POST", payload={"sql": QUERY})
        query = json.loads(query_response.decode("utf-8"))
        assert status == 200 and [row[0] for row in query["rows"]] == EXPECTED_NAMES, "网页只读查询结果不正确"

        status, headers, download = request(base_url + "/query.csv", method="POST", payload={"sql": QUERY})
        downloaded_rows = list(csv.reader(io.StringIO(download.decode("utf-8-sig"))))
        assert status == 200 and "text/csv" in headers.get("Content-Type", ""), "网页没有返回 CSV 下载"
        assert downloaded_rows == [["name"]] + [[name] for name in EXPECTED_NAMES], "网页 CSV 内容不正确"

        subprocess.run([str(scout), "query", str(database), QUERY, "--csv", str(csv_path)], cwd=ROOT, env=environment, check=True)
        with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
            cli_rows = list(csv.reader(csv_file))
        assert cli_rows == downloaded_rows, "CLI CSV 与预期结果不一致"
        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "查询操作修改了源数据库"

        verify_row_filter(scout, scratch, environment)
        verify_related_rows(scout, scratch, environment)
        verify_snapshot_diff(scout, scratch, environment)
        verify_snapshot_diff_web(base_url, scratch)

        print("通过：干净虚拟环境安装、网页查询与快照对比、关联浏览、CSV/HTML 导出及源库只读检查。")
        return 0
    finally:
        if server is not None and server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
        if log_file is not None:
            log_file.close()
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
