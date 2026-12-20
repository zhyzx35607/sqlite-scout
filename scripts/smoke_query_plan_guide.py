#!/usr/bin/env python3
"""用临时 SQLite 数据库验证 query-plan CLI 的可读计划和只读行为。"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def create_database(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE products "
            "(id INTEGER PRIMARY KEY, code TEXT NOT NULL, category INTEGER NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO products (id, code, category) VALUES (?, ?, ?)",
            (
                (row_id, f"product-{row_id:04d}", row_id % 100)
                for row_id in range(1, 2001)
            ),
        )
        connection.execute(
            "CREATE INDEX idx_products_category ON products(category)"
        )


def database_snapshot(database: Path) -> tuple[object, ...]:
    database_uri = f"{database.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(database_uri, uri=True) as connection:
        schema = tuple(
            tuple(row)
            for row in connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
            )
        )
        rows = tuple(
            connection.execute(
                "SELECT id, code, category FROM products ORDER BY id"
            ).fetchall()
        )
    return schema, rows


def run_plan(environment: dict[str, str], database: Path, sql_file: Path) -> str:
    command = [
        sys.executable,
        "-m",
        "sqlite_scout",
        "query-plan",
        str(database),
        str(sql_file),
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert completed.returncode == 0, (
        f"query-plan CLI 失败（退出码 {completed.returncode}）\n"
        f"stdout：{completed.stdout}\nstderr：{completed.stderr}"
    )
    return completed.stdout


def check_unchanged(database: Path, before: tuple[object, ...], label: str) -> None:
    after = database_snapshot(database)
    assert after == before, f"{label} 前后数据库结构或业务数据发生变化"


def main() -> int:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )

    with tempfile.TemporaryDirectory(
        prefix="sqlite-scout-query-plan-guide-", dir=os.environ.get("TMPDIR") or None
    ) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "products.sqlite"
        create_database(database)
        before = database_snapshot(database)
        assert {item[1] for item in before[0]} >= {"products", "idx_products_category"}

        scan_sql = scratch / "scan.sql"
        scan_sql.write_text(
            "SELECT id FROM products WHERE code = 'product-0042';\n", encoding="utf-8"
        )
        scan_output = run_plan(environment, database, scan_sql)
        assert "SCAN products" in scan_output, scan_output
        assert "全表扫描" in scan_output, scan_output
        assert "AUTOMATIC INDEX" not in scan_output.upper(), scan_output
        check_unchanged(database, before, "扫描计划分析")

        indexed_sql = scratch / "indexed.sql"
        indexed_sql.write_text(
            "SELECT id FROM products WHERE category = 42;\n", encoding="utf-8"
        )
        indexed_output = run_plan(environment, database, indexed_sql)
        assert "SEARCH products USING " in indexed_output, indexed_output
        assert "idx_products_category" in indexed_output, indexed_output
        assert "索引查找 products" in indexed_output, indexed_output
        check_unchanged(database, before, "索引计划分析")

        print("查询计划线索：无索引条件为全表扫描，已有分类索引为索引查找。")
        print("只读检查通过：两次 CLI 分析后数据库结构及全部业务数据保持不变。")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
