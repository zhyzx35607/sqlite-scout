#!/usr/bin/env python3
"""用真实 SQLite 文件验证 Mermaid 结构图命令。"""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENTITY = re.compile(r'(?m)^[ \t]*(-table_[0-9]+)\["([^"\n]+)"\][ \t]*\{$')
RELATION = re.compile(r"(?m)^[ \t]*(-table_[0-9]+) u--u(-table_[0-9]+) : fk_[0-9]+$")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def create_database(path: Path, schema: str) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(schema)


def export_mermaid(database: Path, *arguments: str) -> str:
    original = database.read_bytes()
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    environment["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [
            sys.executable, "-B", "-m", "sqlite_scout", "schema-map",
            str(database), "--format", "mermaid", *arguments,
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=20,
    )
    require(database.read_bytes() == original, f"导出修改了源数据库 {database.name}")
    require(completed.returncode == 0, f"导出 {database.name} 失败：{completed.stderr.strip()}")
    return completed.stdout


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-schema-mermaid-") as directory:
        scratch = Path(directory)
        database = scratch / "shop.sqlite"
        create_database(
            database,
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE customers (
                id INTEGER PRIMARY KEY,
                email TEXT NOT NULL,
                "备注" "说明"
            );
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL UNIQUE REFERENCES customers(id)
            );
            INSERT INTO customers (id, email) VALUES (1, 'sample@example.test');
            INSERT INTO orders VALUES (101, 1);
            """,
        )

        mermaid = export_mermaid(database)
        output = scratch / "schema.mmd"
        confirmation = export_mermaid(database, "--output", str(output))
        require(output.is_file(), "CLI 未生成 .mmd 文件")
        require(str(output.resolve()) in confirmation, "CLI 未报告导出文件路径")
        require(output.read_text(encoding="utf-8") == mermaid, ".mmd 文件与标准输出不一致")
        require(mermaid.startswith("erDiagram\n") and "```" not in mermaid, "输出不是独立 Mermaid ER 图")
        entities = {name: identifier for identifier, name in ENTITY.findall(mermaid)}
        require(entities.keys() == {"customers", "orders"}, "Mermaid 图的表定义不完整")
        lines = {line.strip() for line in mermaid.splitlines()}
        for field in (
            "INTEGER id PK",
            "TEXT email",
            'text field_0003 "备注（说明）"',
            "INTEGER order_id PK",
            "INTEGER customer_id FK, UK",
        ):
            require(field in lines, f"Mermaid 图缺少字段或键标记 {field}")
        require(
            RELATION.findall(mermaid) == [(entities["customers"], entities["orders"])],
            "Mermaid 图缺少 customers 与 orders 之间的外键连线",
        )
        require("sample@example.test" not in mermaid, "Mermaid 图包含数据库记录")

        independent = scratch / "independent.sqlite"
        create_database(
            independent,
            "CREATE TABLE customers (id INTEGER PRIMARY KEY); CREATE TABLE notes (customer_id INTEGER);",
        )
        report = export_mermaid(independent)
        require(
            report.startswith("erDiagram\n")
            and {name for _, name in ENTITY.findall(report)} == {"customers", "notes"}
            and "%% no foreign keys" in report
            and not RELATION.search(report),
            "无外键数据库应保留各表并提示没有外键",
        )

        empty = scratch / "empty.sqlite"
        create_database(empty, "VACUUM")
        report = export_mermaid(empty)
        require(
            report.startswith("erDiagram\n") and "%% no tables" in report and not ENTITY.search(report),
            "空数据库的 Mermaid 输出应提示没有用户表",
        )

    print("通过：Mermaid 标准输出和文件一致，已核验表、字段、外键、无外键、空库及源数据库完整性。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
