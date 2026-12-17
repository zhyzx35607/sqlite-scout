#!/usr/bin/env python3
"""用真实 SQLite 数据库检查网页和 CLI 的查询计划。"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from typing import TypeVar


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/query_plan/create_demo.py"
CREATE_INDEX = ROOT / "examples/query_plan/create_index.py"
SQL = (
    "SELECT order_id, customer_name, total_amount FROM orders "
    "WHERE customer_id = :customer_id"
)
PARAMETERS = {"customer_id": 37}
JOIN_SQL = (
    "SELECT orders.order_id, customers.customer_name, orders.total_amount "
    "FROM orders LEFT JOIN customers ON customers.customer_id = orders.customer_id "
    "WHERE orders.customer_id >= :minimum_customer_id"
)
JOIN_PARAMETERS = {"minimum_customer_id": 37}
INVALID_SQL = "SELECT FROM orders WHERE customer_id = :customer_id"
Result = TypeVar("Result")


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(url: str, *, payload: dict | None = None) -> tuple[int, bytes]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    try:
        with urlopen(Request(url, data=data, headers=headers), timeout=5) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def wait_for_server(process: subprocess.Popen[bytes], url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页进程提前退出：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            status, _ = request(url)
            if status == 200:
                return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待网页启动超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def direct_plan(
    database: Path,
    sql: str = SQL,
    parameters: dict | None = None,
) -> list[tuple[int, int, int, str]]:
    with sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True) as connection:
        return [
            (int(row[0]), int(row[1]), int(row[2]), str(row[3]))
            for row in connection.execute(
                f"EXPLAIN QUERY PLAN {sql}", PARAMETERS if parameters is None else parameters
            ).fetchall()
        ]


def database_snapshot(
    database: Path,
) -> tuple[tuple[tuple[object, ...], ...], tuple[tuple[str, tuple[tuple[object, ...], ...]], ...]]:
    with sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True) as connection:
        schema = tuple(
            tuple(row)
            for row in connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
            )
        )
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        data = []
        for table in sorted(tables):
            quoted_table = table.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted_table}"')
            data.append((table, tuple(sorted((tuple(row) for row in rows), key=repr))))
    return schema, data


def assert_database_unchanged(database: Path, label: str, action: Callable[[], Result]) -> Result:
    before = database_snapshot(database)
    result = action()
    after = database_snapshot(database)
    assert after == before, f"{label}前后数据库表结构或业务数据发生变化"
    return result


def cli_query(
    database: Path,
    sql: str = SQL,
    *,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable, "-m", "sqlite_scout", "query", str(database), sql,
            "--param", "customer_id=37", "--explain",
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
    )


def assert_web_plan(
    base_url: str,
    expected: list[tuple[int, int, int, str]],
    sql: str = SQL,
    parameters: dict | None = None,
) -> dict:
    bound_parameters = PARAMETERS if parameters is None else parameters
    status, response = request(
        base_url + "/api/query-plan",
        payload={"sql": sql, "parameters": bound_parameters},
    )
    assert status == 200, f"网页计划分析失败：{response.decode('utf-8', errors='replace')}"
    payload = json.loads(response.decode("utf-8"))
    actual = [
        (step["id"], step["parent"], step["notused"], step["detail"])
        for step in payload["steps"]
    ]
    assert actual == expected, f"网页步骤与 SQLite 原始计划不一致：{actual!r} != {expected!r}"
    return payload


def main() -> int:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )

    with tempfile.TemporaryDirectory(
        prefix="smoke-query-plan-", dir=os.environ.get("TMPDIR") or None
    ) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "orders.sqlite"
        subprocess.run(
            [sys.executable, str(DEMO), "--output", str(database)],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        with sqlite3.connect(database) as connection:
            connection.executescript(
                "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, customer_name TEXT NOT NULL);"
                "INSERT INTO customers SELECT DISTINCT customer_id, customer_name FROM orders;"
            )

        app_data = scratch / "app-data"
        environment["SQLITE_SCOUT_DATA_DIR"] = str(app_data)
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        log_path = scratch / "server.log"
        with log_path.open("w", encoding="utf-8") as log_file:
            server = subprocess.Popen(
                [
                    sys.executable, "-m", "sqlite_scout", "open", str(database),
                    "--host", "127.0.0.1", "--port", str(port), "--no-browser",
                ],
                cwd=ROOT,
                env=environment,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            try:
                wait_for_server(server, base_url + "/", log_path)
                status, page = request(base_url + "/")
                assert status == 200 and 'id="show-query-plan"' in page.decode("utf-8"), "网页未提供查询计划入口"

                before_rows = assert_database_unchanged(
                    database, "读取无索引基准计划", lambda: direct_plan(database)
                )
                assert any(detail == "SCAN orders" for _, _, _, detail in before_rows), before_rows
                before = assert_database_unchanged(
                    database, "网页读取无索引计划", lambda: assert_web_plan(base_url, before_rows)
                )
                assert before["summary"]["full_scan"] is True
                assert "orders" in before["summary"]["scanned_tables"]

                cli_scan = assert_database_unchanged(
                    database,
                    "CLI 读取无索引计划",
                    lambda: cli_query(database, environment=environment),
                )
                assert cli_scan.returncode == 0, cli_scan.stderr
                assert "SCAN orders" in cli_scan.stdout and "全表扫描：orders" in cli_scan.stdout
                assert "客户037" in cli_scan.stdout

                join_rows = assert_database_unchanged(
                    database,
                    "读取命名参数连接计划",
                    lambda: direct_plan(database, JOIN_SQL, JOIN_PARAMETERS),
                )
                assert any(detail == "SCAN orders" for _, _, _, detail in join_rows), join_rows
                assert any(
                    detail == "SEARCH customers USING INTEGER PRIMARY KEY (rowid=?) LEFT-JOIN"
                    for _, _, _, detail in join_rows
                ), join_rows
                join_payload = assert_database_unchanged(
                    database,
                    "网页读取命名参数连接计划",
                    lambda: assert_web_plan(base_url, join_rows, JOIN_SQL, JOIN_PARAMETERS),
                )
                order_step = next(step for step in join_payload["steps"] if step.get("table") == "orders")
                customer_step = next(step for step in join_payload["steps"] if step.get("table") == "customers")
                assert order_step["full_scan"] is True and order_step["join_order"] == 1
                assert customer_step["index"] == "INTEGER PRIMARY KEY"
                assert customer_step["join_type"] == "LEFT JOIN" and customer_step["join_order"] == 2
                assert join_payload["summary"]["joins"][0]["tables"] == ["orders", "customers"]

                web_error = assert_database_unchanged(
                    database,
                    "网页报告语法错误",
                    lambda: request(
                        base_url + "/api/query-plan",
                        payload={"sql": INVALID_SQL, "parameters": PARAMETERS},
                    ),
                )
                assert web_error[0] == 400, web_error
                assert "syntax" in json.loads(web_error[1].decode("utf-8"))["error"].lower()

                cli_error = assert_database_unchanged(
                    database,
                    "CLI 报告语法错误",
                    lambda: cli_query(database, INVALID_SQL, environment=environment),
                )
                assert cli_error.returncode != 0, cli_error.stdout
                assert "syntax" in (cli_error.stdout + cli_error.stderr).lower()

                # 索引仅由此显式示例脚本创建；计划入口本身始终保持只读。
                data_before_index = database_snapshot(database)[1]
                subprocess.run(
                    [sys.executable, str(CREATE_INDEX), "--database", str(database)],
                    cwd=ROOT,
                    env=environment,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                assert database_snapshot(database)[1] == data_before_index, "显式创建索引意外修改了业务数据"

                after_rows = assert_database_unchanged(
                    database, "读取有索引基准计划", lambda: direct_plan(database)
                )
                indexed_detail = next(
                    (detail for _, _, _, detail in after_rows if "USING INDEX idx_orders_customer_id" in detail),
                    None,
                )
                assert indexed_detail and indexed_detail.startswith("SEARCH orders "), after_rows
                after = assert_database_unchanged(
                    database, "网页读取有索引计划", lambda: assert_web_plan(base_url, after_rows)
                )
                assert after["summary"]["uses_index"] is True
                assert "idx_orders_customer_id" in after["summary"]["indexes"]

                cli = assert_database_unchanged(
                    database,
                    "CLI 读取有索引计划",
                    lambda: cli_query(database, environment=environment),
                )
                assert cli.returncode == 0, cli.stderr
                assert "使用索引：idx_orders_customer_id" in cli.stdout
                assert "SEARCH orders USING INDEX idx_orders_customer_id" in cli.stdout
                assert "客户037" in cli.stdout
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait(timeout=5)

    print("通过：真实 CLI 与网页入口覆盖无索引、有索引、命名参数和语法错误计划。")
    print("只读证据：每次计划/错误分析调用前后，SQLite 表结构与业务数据快照完全一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
