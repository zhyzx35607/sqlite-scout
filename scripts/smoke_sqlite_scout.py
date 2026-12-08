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
            assert orders_relation["count"] == 2, "复合外键的反向引用数量不正确"
            orders_query = urlencode(
                {"key": json.dumps(customer_key, ensure_ascii=False), "relation": orders_relation["id"]}
            )
            _, _, orders_bytes = request(f"{base_url}/api/related/customers?{orders_query}")
            orders = json.loads(orders_bytes)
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
            assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "关联浏览修改了源数据库"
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
    # 临时目录留在仓库工作区内，虚拟环境位于 TMPDIR/venv，并在退出时清理。
    scratch = Path(tempfile.mkdtemp(prefix=".sqlite-scout-smoke-", dir=ROOT))
    environment = os.environ.copy()
    environment["TMPDIR"] = str(scratch)
    environment["PIP_CACHE_DIR"] = str(scratch / "pip-cache")
    venv = scratch / "venv"
    python = venv / "bin" / "python"
    scout = venv / "bin" / "sqlite-scout"
    database = scratch / "shop.sqlite"
    csv_path = scratch / "customers.csv"
    log_path = scratch / "server.log"
    server = None
    log_file = None

    try:
        subprocess.run([sys.executable, "-m", "venv", str(venv)], cwd=ROOT, env=environment, check=True)
        subprocess.run([str(python), "-m", "pip", "install", "."], cwd=ROOT, env=environment, check=True)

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
        assert status == 200 and "只读模式" in page.decode("utf-8"), "网页没有显示只读状态"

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
