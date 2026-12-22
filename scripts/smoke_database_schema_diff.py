#!/usr/bin/env python3
"""用真实 SQLite 文件验证数据库结构差异 CLI 及 Markdown 报告。"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def create_database(path: Path, schema: str) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(schema)


def digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def run_cli(
    before: Path,
    after: Path,
    environment: dict[str, str],
    *arguments: str,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "sqlite_scout", "schema-compare", str(before), str(after), *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def require_unchanged(hashes: dict[Path, bytes], context: str) -> None:
    for path, expected_hash in hashes.items():
        require(digest(path) == expected_hash, f"{context}修改了数据库文件：{path.name}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-database-schema-diff-") as directory:
        scratch = Path(directory)
        environment = os.environ.copy()
        source_path = str(ROOT / "src")
        environment["PYTHONPATH"] = source_path + os.pathsep + environment.get("PYTHONPATH", "")

        before, after = scratch / "before.sqlite", scratch / "after.sqlite"
        create_database(before, """
            CREATE TABLE customers (
                id INTEGER PRIMARY KEY, name TEXT, legacy_code TEXT,
                status TEXT DEFAULT 'pending', code TEXT
            );
            CREATE INDEX idx_customers_name ON customers(name);
            CREATE INDEX idx_customers_code ON customers(code);
            INSERT INTO customers VALUES (1, '安宁', '旧编号', 'pending', 'C001');
            CREATE TABLE retired_orders (id INTEGER PRIMARY KEY);
            CREATE TABLE stable_records (id INTEGER PRIMARY KEY, label TEXT);
            INSERT INTO stable_records VALUES (1, '旧数据');
        """)
        create_database(after, """
            CREATE TABLE customers (
                id INTEGER, name VARCHAR(80), email TEXT,
                status TEXT DEFAULT 'active', code TEXT NOT NULL
            );
            CREATE UNIQUE INDEX idx_customers_email ON customers(email);
            CREATE UNIQUE INDEX idx_customers_code ON customers(code);
            INSERT INTO customers VALUES (1, '安宁', 'a@example.test', 'active', 'C001');
            CREATE TABLE new_orders (id INTEGER PRIMARY KEY);
            CREATE TABLE stable_records (id INTEGER PRIMARY KEY, label TEXT);
            INSERT INTO stable_records VALUES (1, '新数据');
        """)

        source_hashes = {path: digest(path) for path in (before, after)}
        markdown_path = scratch / "schema-diff.md"
        difference = run_cli(before, after, environment, "--markdown", str(markdown_path))
        require(difference.returncode == 0, f"结构比较 CLI 失败：{difference.stdout}{difference.stderr}")
        for expected in (
            "【新增表】new_orders",
            "【删除表】retired_orders",
        ):
            require(expected in difference.stdout, f"CLI 输出缺少结构差异：{expected}")
        require("stable_records" not in difference.stdout, "CLI 错误报告了仅数据不同的表")
        require(markdown_path.is_file(), "CLI 未生成 Markdown 差异报告")
        markdown = markdown_path.read_text(encoding="utf-8")
        for expected in (
            "# SQLite 表结构对比报告",
            "## 新增表：new_orders",
            "## 删除表：retired_orders",
        ):
            expected_markdown = expected.replace("_", r"\_")
            require(expected_markdown in markdown, f"Markdown 报告缺少结构差异：{expected_markdown}")
        expected_changes = (
            ("字段", "新增字段", "email", "—", "email，TEXT，未声明 NOT NULL"),
            ("字段", "删除字段", "legacy_code", "legacy_code，TEXT，未声明 NOT NULL", "—"),
            ("字段", "字段属性变化", "name", "name，TEXT，未声明 NOT NULL", "name，VARCHAR(80)，未声明 NOT NULL"),
            ("字段", "字段属性变化", "code", "code，TEXT，未声明 NOT NULL", "code，TEXT，非空"),
            ("字段", "字段属性变化", "status", "status，TEXT，未声明 NOT NULL，默认 'pending'", "status，TEXT，未声明 NOT NULL，默认 'active'"),
            ("字段", "字段属性变化", "id", "id，INTEGER，未声明 NOT NULL，主键(1)", "id，INTEGER，未声明 NOT NULL"),
            ("索引", "新增索引", "idx_customers_email", "—", "唯一，email COLLATE BINARY"),
            ("索引", "删除索引", "idx_customers_name", "普通，name COLLATE BINARY", "—"),
            (
                "索引", "索引定义变化", "idx_customers_code",
                "普通，code COLLATE BINARY", "唯一，code COLLATE BINARY",
            ),
        )
        for change in expected_changes:
            object_kind, status, name, before_definition, after_definition = change
            expected = f"{status}：{name}：{before_definition} → {after_definition}"
            require(expected in difference.stdout, f"CLI 输出缺少{object_kind}差异：{expected}")
            expected_markdown = "| " + " | ".join(change) + " |"
            expected_markdown = expected_markdown.replace("_", r"\_")
            require(expected_markdown in markdown, f"Markdown 报告缺少结构差异：{expected_markdown}")
        require("stable_records" not in markdown, "Markdown 错误报告了仅数据不同的表")
        require_unchanged(source_hashes, "比较并导出 Markdown 时")

        same_before, same_after = scratch / "same-before.sqlite", scratch / "same-after.sqlite"
        create_database(same_before, """
            CREATE TABLE orders (id INTEGER PRIMARY KEY, status TEXT);
            CREATE INDEX idx_orders_status ON orders(status);
            INSERT INTO orders VALUES (1, '待处理');
        """)
        create_database(same_after, """
            CREATE TABLE orders (id INTEGER PRIMARY KEY, status TEXT);
            CREATE INDEX idx_orders_status ON orders(status);
            INSERT INTO orders VALUES (1, '已完成');
            INSERT INTO orders VALUES (2, '待处理');
        """)
        source_hashes.update({path: digest(path) for path in (same_before, same_after)})
        same_markdown_path = scratch / "same-schema.md"
        same = run_cli(same_before, same_after, environment, "--markdown", str(same_markdown_path))
        require(
            same.returncode == 0,
            f"相同结构、不同数据的 CLI 失败：{same.stdout}{same.stderr}",
        )
        require(same_markdown_path.is_file(), "CLI 未生成结构一致的 Markdown 报告")
        same_markdown = same_markdown_path.read_text(encoding="utf-8")
        for output_kind, output in (("CLI", same.stdout), ("Markdown", same_markdown)):
            require("两个数据库的表结构一致" in output, f"{output_kind} 未报告相同结构、不同数据一致")
            for unexpected in ("新增表", "删除表", "新增字段", "删除字段", "字段属性变化", "新增索引", "删除索引", "索引定义变化"):
                require(unexpected not in output, f"{output_kind} 将相同结构、不同数据误报为 {unexpected}")
        require_unchanged(source_hashes, "比较结构一致但数据不同的数据库时")

    print("通过：真实 CLI 检出表、字段和索引差异，导出 Markdown，忽略纯数据差异并保持源文件不变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
