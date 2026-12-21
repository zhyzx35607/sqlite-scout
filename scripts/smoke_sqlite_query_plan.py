#!/usr/bin/env python3
"""通过正式 CLI 核验 SQLite 查询计划和只读行为。"""

from __future__ import annotations

import hashlib
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/query_plan/create_demo.py"
CREATE_INDEX = ROOT / "examples/query_plan/create_index.py"
SQL = (
    "SELECT order_id, customer_name, total_amount FROM orders "
    "WHERE customer_id = :customer_id"
)
PARAMETERS = {"customer_id": 37}


def database_state(database: Path) -> tuple[str, tuple, tuple, tuple[str, ...]]:
    digest = hashlib.sha256(database.read_bytes()).hexdigest()
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        schema = tuple(
            tuple(row)
            for row in connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
            )
        )
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        ]
        tables = []
        for table_name in sorted(table_names):
            quoted_name = table_name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted_name}"')
            tables.append(
                (table_name, tuple(sorted((tuple(row) for row in rows), key=repr)))
            )
    sidecars = tuple(
        sorted(
            path.name
            for suffix in ("-journal", "-wal", "-shm")
            if (path := Path(str(database) + suffix)).exists()
        )
    )
    return digest, schema, tuple(tables), sidecars


def direct_plan(database: Path) -> list[tuple[int, int, int, str]]:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        return [
            (int(row[0]), int(row[1]), int(row[2]), str(row[3]))
            for row in connection.execute(
                f"EXPLAIN QUERY PLAN {SQL}", PARAMETERS
            ).fetchall()
        ]


def write_sql(path: Path) -> None:
    path.write_text(SQL + ";\n", encoding="utf-8")


def run_and_report(
    command: list[str], environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
    )
    print(f"$ {shlex.join(command)}")
    print(f"退出码：{completed.returncode}")
    print("标准输出：")
    print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    print("标准错误：")
    print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n")
    return completed


def raw_plan_rows(output: str) -> list[tuple[int, int, int, str]]:
    section = output.partition("SQLite 原始查询计划：")[2].partition("\n\n中文解读：")[0]
    rows = []
    for line in section.splitlines():
        if not line.strip() or line.startswith("id\t"):
            continue
        identifier, parent, notused, detail = line.split("\t", 3)
        rows.append((int(identifier), int(parent), int(notused), detail))
    return rows


def run_plan(
    environment: dict[str, str], database: Path, sql_file: Path
) -> tuple[subprocess.CompletedProcess[str], list[tuple[int, int, int, str]]]:
    before = database_state(database)
    command = [
        "sqlite-scout",
        "query-plan",
        str(database),
        str(sql_file),
        "--param",
        "customer_id=37",
    ]
    completed = run_and_report(command, environment)
    if completed.returncode != 0:
        raise AssertionError(f"正式 query-plan 命令失败：退出码 {completed.returncode}")
    actual = raw_plan_rows(completed.stdout)
    expected = direct_plan(database)
    if actual != expected:
        raise AssertionError(
            f"CLI 原始计划与 sqlite3 EXPLAIN QUERY PLAN 不一致：\n"
            f"CLI：{actual!r}\nsqlite3：{expected!r}"
        )
    after = database_state(database)
    if before != after:
        raise AssertionError(
            f"计划分析前后数据库状态变化：\n前：{before!r}\n后：{after!r}"
        )
    print(f"计划核对通过：{actual!r}")
    print(
        f"只读核对通过：SHA-256 {before[0]} → {after[0]}；"
        "schema、表数据和 SQLite sidecar 均未变化。"
    )
    return completed, actual


def main() -> int:
    environment = os.environ.copy()
    temporary_root = os.environ.get("TMPDIR")
    if temporary_root:
        Path(temporary_root).mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        prefix="smoke-sqlite-query-plan-", dir=temporary_root or None
    ) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "orders.sqlite"
        scan_sql = scratch / "without_index.sql"
        indexed_sql = scratch / "with_index.sql"
        invalid_sql = scratch / "invalid.sql"

        created = run_and_report(
            [sys.executable, str(DEMO), "--output", str(database)], environment
        )
        if created.returncode != 0:
            raise AssertionError("示例数据库生成失败")
        write_sql(scan_sql)
        write_sql(indexed_sql)

        scan, scan_rows = run_plan(environment, database, scan_sql)
        if not any("SCAN orders" in row[3] for row in scan_rows):
            raise AssertionError(f"无索引场景未返回 orders 扫描：{scan.stdout}")
        if any("SEARCH orders" in row[3] for row in scan_rows):
            raise AssertionError(f"无索引场景意外返回索引查找：{scan.stdout}")

        before_index = database_state(database)
        indexed_creation = run_and_report(
            [sys.executable, str(CREATE_INDEX), "--database", str(database)],
            environment,
        )
        if indexed_creation.returncode != 0:
            raise AssertionError("显式创建示例索引失败")
        after_index = database_state(database)
        if before_index[2] != after_index[2] or before_index[3] != after_index[3]:
            raise AssertionError("显式创建对照索引时表数据或 sidecar 状态变化")
        added_schema = set(after_index[1]) - set(before_index[1])
        if len(added_schema) != 1 or next(iter(added_schema))[1] != "idx_orders_customer_id":
            raise AssertionError(f"显式索引步骤产生非预期 schema 变化：{added_schema!r}")

        indexed, indexed_rows = run_plan(environment, database, indexed_sql)
        if not any(
            "SEARCH orders USING INDEX idx_orders_customer_id" in row[3]
            for row in indexed_rows
        ):
            raise AssertionError(f"有索引场景未返回索引查找：{indexed.stdout}")
        if any("SCAN orders" in row[3] for row in indexed_rows):
            raise AssertionError(f"有索引场景意外返回表扫描：{indexed.stdout}")

        invalid_sql.write_text(
            "SELECT FROM orders WHERE customer_id = :customer_id;\n",
            encoding="utf-8",
        )
        before_error = database_state(database)
        failed = run_and_report(
            [
                "sqlite-scout",
                "query-plan",
                str(database),
                str(invalid_sql),
                "--param",
                "customer_id=37",
            ],
            environment,
        )
        error_output = failed.stdout + failed.stderr
        if failed.returncode == 0 or "读取查询计划失败" not in error_output:
            raise AssertionError(f"SQL 错误未由正式入口清晰报告：{error_output}")
        if database_state(database) != before_error:
            raise AssertionError("SQL 错误处理前后数据库状态变化")
        after_error = database_state(database)
        print(
            f"SQL 错误只读核对通过：SHA-256 {before_error[0]} → {after_error[0]}；"
            "schema、表数据和 SQLite sidecar 均未变化。"
        )

    print("通过：正式 CLI 与 sqlite3 返回的扫描、索引计划一致；SQL 错误清晰提示，输入库保持只读。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
