#!/usr/bin/env python3
"""用真实临时 SQLite 数据库核验 Markdown 数据字典导出。"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE customers (
                customer_id INTEGER PRIMARY KEY,
                email TEXT NOT NULL,
                display_name TEXT
            );
            CREATE UNIQUE INDEX idx_customers_email ON customers(email);
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL
                    REFERENCES customers(customer_id)
                    ON UPDATE CASCADE ON DELETE RESTRICT,
                total NUMERIC NOT NULL DEFAULT 0,
                created_at TEXT
            );
            CREATE INDEX idx_orders_customer ON orders(customer_id);
            """
        )


def database_structure(path: Path) -> dict[str, object]:
    with sqlite3.connect(path) as connection:
        table_names = [
            str(row[0])
            for row in connection.execute(
                """SELECT name FROM sqlite_master
                   WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                   ORDER BY name"""
            )
        ]
        tables: dict[str, object] = {}
        for table_name in table_names:
            columns = connection.execute(f'PRAGMA table_info("{table_name}")').fetchall()
            indexes = connection.execute(f'PRAGMA index_list("{table_name}")').fetchall()
            foreign_keys = connection.execute(f'PRAGMA foreign_key_list("{table_name}")').fetchall()
            tables[table_name] = {
                "columns": columns,
                "indexes": indexes,
                "foreign_keys": foreign_keys,
            }
        return {"tables": tables}


def main() -> int:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )

    with tempfile.TemporaryDirectory(prefix="sqlite-scout-schema-reference-") as temporary_directory:
        scratch = Path(temporary_directory)
        database = scratch / "reference.sqlite"
        markdown_path = scratch / "schema-reference.md"
        create_database(database)
        database_digest = hashlib.sha256(database.read_bytes()).digest()
        structure = database_structure(database)

        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "sqlite_scout",
                "data-dictionary",
                str(database),
                "--markdown",
                str(markdown_path),
            ],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        require(completed.returncode == 0, f"CLI 导出失败：{completed.stderr.strip()}")
        require(markdown_path.is_file(), "CLI 未生成 Markdown 文件")
        require(
            f"已导出 SQLite 数据字典：{markdown_path.resolve()}" in completed.stdout,
            f"CLI 未明确打印输出路径：{completed.stdout.strip()}",
        )

        markdown = markdown_path.read_text(encoding="utf-8")
        require("# SQLite 数据库结构说明" in markdown, "导出文件缺少 Markdown 标题")
        tables = structure["tables"]
        assert isinstance(tables, dict)
        for table_name, table in tables.items():
            assert isinstance(table, dict)
            table_marker = f"## 表：{table_name}"
            require(table_marker in markdown, f"缺少表：{table_name}")
            table_section = markdown.split(table_marker, 1)[1]
            table_section = table_section.split("\n## ", 1)[0]
            for column in table["columns"]:
                name, declared_type, not_null, default_value, primary_key = column[1:6]
                column_type = declared_type or "无类型"
                require(
                    f"| {name} | {column_type} |" in table_section,
                    f"缺少字段或类型：{table_name}.{name}",
                )
                column_line = next(
                    line for line in table_section.splitlines() if line.startswith(f"| {name} | ")
                )
                if primary_key:
                    require("主键" in column_line, f"缺少主键标记：{table_name}.{name}")
                if not_null:
                    require("非空" in column_line, f"缺少非空标记：{table_name}.{name}")
                if default_value is not None:
                    require(str(default_value) in column_line, f"缺少默认值：{table_name}.{name}")
            for index in table["indexes"]:
                require(str(index[1]) in markdown, f"缺少索引：{index[1]}")
            for foreign_key in table["foreign_keys"]:
                source_column = foreign_key[3]
                target_table = foreign_key[2]
                target_column = foreign_key[4]
                require(
                    f"{table_name}.{source_column}" in markdown
                    and f"{target_table}.{target_column}" in markdown,
                    f"缺少外键关系：{table_name}.{source_column} -> {target_table}.{target_column}",
                )

        require(
            hashlib.sha256(database.read_bytes()).digest() == database_digest,
            "导出过程修改了源数据库",
        )
        print(f"通过：真实 SQLite 数据库已导出并核验 {markdown_path}")
        print("已核对：表、字段类型、主键、外键、索引、输出路径和源数据库只读完整性")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
