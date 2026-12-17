#!/usr/bin/env python3
"""用真实 SQLite 文件验证结构比较 CLI 的差异、一致及错误结果。"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def create_database(path: Path, schema: str) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(schema)


def run_cli(
    executable: str,
    before: Path,
    after: Path,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [executable, "schema-compare", str(before), str(after)],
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
        actual_hash = hashlib.sha256(path.read_bytes()).digest()
        require(actual_hash == expected_hash, f"{context}修改了数据库文件：{path.name}")


def main() -> int:
    executable = shutil.which("sqlite-scout")
    require(executable is not None, "找不到 sqlite-scout 控制台命令，请先安装项目：python -m pip install .")
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-schema-diff-") as temporary_directory:
        scratch = Path(temporary_directory)
        environment = os.environ.copy()
        environment["TMPDIR"] = str(scratch)

        before, after = scratch / "before.sqlite", scratch / "after.sqlite"
        create_database(before, """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, legacy_code TEXT);
            CREATE TABLE retired_orders (id INTEGER PRIMARY KEY);
        """)
        create_database(after, """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name VARCHAR(80), email TEXT);
            CREATE TABLE new_orders (id INTEGER PRIMARY KEY);
        """)
        source_hashes = {
            path: hashlib.sha256(path.read_bytes()).digest()
            for path in (before, after)
        }

        difference = run_cli(executable, before, after, environment)
        require(difference.returncode == 0, f"结构比较 CLI 失败：{difference.stderr}")
        for expected in (
            "【新增表】new_orders",
            "【删除表】retired_orders",
            "新增字段：email：— → email，TEXT",
            "删除字段：legacy_code：legacy_code，TEXT → —",
            "字段属性变化：name：name，TEXT → name，VARCHAR(80)",
        ):
            require(expected in difference.stdout, f"CLI 输出缺少或错误的结构差异：{expected}")
        require("新增 1，删除 1，结构变化 1" in difference.stdout, "CLI 未正确汇总表结构变化")
        require_unchanged(source_hashes, "比较差异时")

        identical = scratch / "identical.sqlite"
        create_database(identical, """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, legacy_code TEXT);
            CREATE TABLE retired_orders (id INTEGER PRIMARY KEY);
        """)
        source_hashes[identical] = hashlib.sha256(identical.read_bytes()).digest()
        same = run_cli(executable, before, identical, environment)
        require(same.returncode == 0 and "两个数据库的表结构一致" in same.stdout,
                f"相同结构未得到清晰的中文结果：{same.stdout}{same.stderr}")
        require_unchanged(source_hashes, "比较相同结构时")

        unreadable = scratch / "unreadable.sqlite"
        unreadable.write_text("不是 SQLite 数据库", encoding="utf-8")
        source_hashes[unreadable] = hashlib.sha256(unreadable.read_bytes()).digest()
        invalid = run_cli(executable, before, unreadable, environment)
        require(invalid.returncode == 2 and "结构比较失败：无法以只读方式打开数据库" in invalid.stderr,
                f"无法读取的数据库未得到清晰的中文错误：{invalid.stdout}{invalid.stderr}")
        require_unchanged(source_hashes, "读取错误数据库时")

    print("通过：真实 CLI 正确显示新增、删除和变更结构；相同及不可读数据库提示清晰，源文件未改变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
