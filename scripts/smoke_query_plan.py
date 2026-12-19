#!/usr/bin/env python3
"""用真实 SQLite 数据库检查独立 CLI 的查询计划及只读行为。"""

from __future__ import annotations

import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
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


def direct_plan(
    database: Path,
    sql: str = SQL,
    parameters: dict | None = None,
) -> list[tuple[int, int, int, str]]:
    bound_parameters = PARAMETERS if parameters is None else parameters
    with sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True) as connection:
        return [
            (int(row[0]), int(row[1]), int(row[2]), str(row[3]))
            for row in connection.execute(
                f"EXPLAIN QUERY PLAN {sql}", bound_parameters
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
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        ]
        data = []
        for table in sorted(tables):
            quoted_table = table.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted_table}"')
            data.append((table, tuple(sorted((tuple(row) for row in rows), key=repr))))
    return schema, tuple(data)


def assert_database_unchanged(database: Path, label: str, action: Callable[[], Result]) -> Result:
    before = database_snapshot(database)
    result = action()
    after = database_snapshot(database)
    assert after == before, f"{label}前后数据库表结构或业务数据发生变化"
    return result


def write_sql_file(path: Path, statement: str) -> None:
    path.write_text(statement.rstrip() + ";\n", encoding="utf-8")


def run_plan(
    environment: dict[str, str],
    database: Path,
    sql_file: Path,
) -> subprocess.CompletedProcess[str]:
    command = [
        "sqlite-scout",
        "query-plan",
        str(database),
        str(sql_file),
        "--param",
        "customer_id=37",
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, (
        f"独立查询计划 CLI 失败（退出状态 {completed.returncode}）\n"
        f"stdout：{completed.stdout}\nstderr：{completed.stderr}"
    )
    raw_section = completed.stdout.partition("SQLite 原始查询计划：")[2].partition(
        "\n\n中文解读："
    )[0]
    raw_rows = [
        line
        for line in raw_section.splitlines()
        if line.strip() and not line.startswith("id\t")
    ]
    assert raw_rows, f"CLI 没有返回原始查询计划：{completed.stdout}"
    details = [row.split("\t", 3)[-1] for row in raw_rows]
    print(f"$ {shlex.join(command)}")
    print(f"结果：{'；'.join(details)}")
    return completed


def main() -> int:
    environment = os.environ.copy()

    with tempfile.TemporaryDirectory(
        prefix="smoke-query-plan-", dir=os.environ.get("TMPDIR") or None
    ) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "orders.sqlite"
        scan_sql = scratch / "without_index.sql"
        indexed_sql = scratch / "with_index.sql"

        subprocess.run(
            [sys.executable, str(DEMO), "--output", str(database)],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        write_sql_file(scan_sql, SQL)
        write_sql_file(indexed_sql, SQL)

        scan = assert_database_unchanged(
            database,
            "CLI 读取无索引计划",
            lambda: run_plan(environment, database, scan_sql),
        )
        assert "SCAN orders" in scan.stdout, scan.stdout
        assert "SEARCH orders" not in scan.stdout, scan.stdout

        before_index = database_snapshot(database)
        subprocess.run(
            [sys.executable, str(CREATE_INDEX), "--database", str(database)],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        after_index = database_snapshot(database)
        assert after_index[1] == before_index[1], (
            "显式创建对比索引时业务数据发生变化"
        )
        added_schema = set(after_index[0]) - set(before_index[0])
        removed_schema = set(before_index[0]) - set(after_index[0])
        assert not removed_schema and len(added_schema) == 1, (
            f"建索引操作的结构变化不符合预期：新增 {added_schema!r}，移除 {removed_schema!r}"
        )
        added_index = next(iter(added_schema))
        assert added_index[:3] == ("index", "idx_orders_customer_id", "orders"), added_index
        print("索引对比：显式创建 idx_orders_customer_id，业务数据保持不变。")

        indexed = assert_database_unchanged(
            database,
            "CLI 读取有索引计划",
            lambda: run_plan(environment, database, indexed_sql),
        )
        assert "SEARCH orders USING INDEX idx_orders_customer_id" in indexed.stdout, indexed.stdout
        assert "SCAN orders" not in indexed.stdout, indexed.stdout

    print("通过：独立 query-plan CLI 展示了无索引扫描与有索引查找。")
    print("只读证据：每次计划分析前后，表结构与全部业务行快照一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
