#!/usr/bin/env python3
"""通过正式 CLI 验证查询计划读取、Markdown 导出和只读保护。"""

from __future__ import annotations

import os
import shlex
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
            "(id INTEGER PRIMARY KEY, code TEXT NOT NULL, category INTEGER NOT NULL, score INTEGER NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO products (id, code, category, score) VALUES (?, ?, ?, ?)",
            (
                (row_id, f"product-{row_id:04d}", row_id % 100, (row_id * 37) % 997)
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
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        ]
        tables = []
        for table_name in table_names:
            quoted_name = table_name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted_name}"').fetchall()
            tables.append((table_name, tuple(rows)))
    return schema, tuple(tables)


def write_sql_file(path: Path, statement: str) -> None:
    path.write_text(statement.rstrip() + "\n", encoding="utf-8")


def run_plan(
    environment: dict[str, str],
    database: Path,
    sql_file: Path,
    *options: str,
    success: bool = True,
) -> subprocess.CompletedProcess[str]:
    command = [
        sys.executable,
        "-m",
        "sqlite_scout",
        "query-plan",
        str(database),
        str(sql_file),
        *options,
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
    )

    print(f"$ {shlex.join(command)}")
    print(f"退出状态：{completed.returncode}")
    if completed.stdout:
        print(completed.stdout.rstrip())
    if completed.stderr:
        print(completed.stderr.rstrip(), file=sys.stderr)
    expected_success = completed.returncode == 0
    assert expected_success == success, (
        f"CLI 退出状态不符合预期：{completed.returncode}\n"
        f"stdout：{completed.stdout}\nstderr：{completed.stderr}"
    )
    return completed


def main() -> int:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )

    with tempfile.TemporaryDirectory(
        prefix="sqlite-scout-query-plan-reader-", dir=os.environ.get("TMPDIR") or None
    ) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "products.sqlite"
        scan_sql = scratch / "scan.sql"
        indexed_sql = scratch / "indexed.sql"
        sort_sql = scratch / "sort.sql"
        write_sql = scratch / "write.sql"
        markdown = scratch / "sort-plan.md"

        create_database(database)
        write_sql_file(
            scan_sql,
            "SELECT id, code FROM products WHERE code = 'product-0042';",
        )
        write_sql_file(
            indexed_sql,
            "SELECT id, code FROM products WHERE category = 42;",
        )
        write_sql_file(
            sort_sql,
            "SELECT code, score FROM products ORDER BY score DESC, code;",
        )
        write_sql_file(write_sql, "DELETE FROM products WHERE id = 1;")

        scan = run_plan(environment, database, scan_sql)
        assert "SCAN products" in scan.stdout, scan.stdout

        indexed = run_plan(environment, database, indexed_sql)
        assert "SEARCH products USING INDEX idx_products_category" in indexed.stdout, indexed.stdout

        sorted_plan = run_plan(environment, database, sort_sql, "--markdown", str(markdown))
        assert "USE TEMP B-TREE" in sorted_plan.stdout, sorted_plan.stdout
        assert markdown.is_file(), f"没有生成 Markdown 文件：{markdown}"
        markdown_text = markdown.read_text(encoding="utf-8")
        assert "USE TEMP B-TREE" in markdown_text, markdown_text
        print(f"Markdown 导出文件：{markdown}")
        print(markdown_text.rstrip())

        before_write = database_snapshot(database)
        print("待验证写入 SQL：DELETE FROM products WHERE id = 1;")
        write_attempt = run_plan(environment, database, write_sql, success=False)
        assert write_attempt.stderr or write_attempt.stdout, "拒绝写入时 CLI 没有输出错误信息"
        after_write = database_snapshot(database)
        assert after_write == before_write, "CLI 拒绝写入前后数据库结构或数据发生变化"
        print("数据库未修改：写入尝试前后的表结构和全部行数据一致。")

    print("查询计划 CLI 冒烟检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
