#!/usr/bin/env python3
"""用真实 SQLite 文件验证结构图 CLI。"""

from __future__ import annotations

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


def cli_command(*arguments: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    return subprocess.run(
        [sys.executable, "-m", "sqlite_scout", *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )


def main() -> int:
    temporary_parent = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    require(temporary_parent.is_dir(), f"临时目录不存在：{temporary_parent}")
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-schema-map-", dir=temporary_parent) as temporary:
        scratch = Path(temporary)
        database = scratch / "shop.sqlite"
        with sqlite3.connect(database) as connection:
            connection.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE customers (
                    customer_id INTEGER PRIMARY KEY,
                    email TEXT NOT NULL
                );
                CREATE TABLE orders (
                    order_id INTEGER PRIMARY KEY,
                    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
                    total NUMERIC NOT NULL DEFAULT 0
                );
                """
            )

        markdown = cli_command("schema-map", str(database))
        require(markdown.returncode == 0, f"CLI 结构报告失败：{markdown.stderr.strip()}")
        for expected in (
            "## 表：customers",
            "## 表：orders",
            "customer_id",
            "email",
            "orders.customer_id",
            "customers.customer_id",
            "```mermaid",
            "erDiagram",
        ):
            require(expected in markdown.stdout, f"结构报告缺少内容：{expected}")

        mermaid_path = scratch / "schema-map.mmd"
        mermaid_export = cli_command(
            "schema-map", str(database), "--format", "mermaid", "--output", str(mermaid_path)
        )
        require(mermaid_export.returncode == 0, f"Mermaid 导出失败：{mermaid_export.stderr.strip()}")
        require(mermaid_path.is_file(), "CLI 未生成 Mermaid 文件")
        mermaid = mermaid_path.read_text(encoding="utf-8")
        require(mermaid.startswith("erDiagram"), "Mermaid 文件缺少 ER 图声明")
        require("customers" in mermaid and "orders" in mermaid, "Mermaid 图缺少相关表")
        require("customer_id" in mermaid, "Mermaid 图缺少外键字段")

        empty_database = scratch / "empty.sqlite"
        sqlite3.connect(empty_database).close()
        empty_report = cli_command("schema-map", str(empty_database))
        require(empty_report.returncode == 0, f"空数据库报告失败：{empty_report.stderr.strip()}")
        require("无用户表" in empty_report.stdout, "空数据库没有清楚提示无用户表")

        corrupt_database = scratch / "corrupt.sqlite"
        corrupt_database.write_text("not a SQLite database", encoding="utf-8")
        corrupt_report = cli_command("schema-map", str(corrupt_database))
        require(corrupt_report.returncode != 0, "无法读取的数据库没有返回错误")
        require("错误：" in corrupt_report.stderr, "无法读取的数据库没有清楚的中文错误提示")

        print("通过：真实 CLI 展示表字段和外键，导出 Mermaid，并提示空库及损坏文件。")
        print("命令：python -m sqlite_scout schema-map DATABASE [--format mermaid --output PATH]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
