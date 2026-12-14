#!/usr/bin/env python3
"""通过独立 CLI 进程验证具名 SQL 收藏的持久化、编辑与执行。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def run_cli(environment: dict[str, str], *arguments: str) -> str:
    completed = subprocess.run(
        [sys.executable, "-m", "sqlite_scout", *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"CLI 命令失败（退出码 {completed.returncode}）：{arguments!r}\n"
            f"{completed.stdout}{completed.stderr}"
        )
    return completed.stdout


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-saved-queries-") as temporary:
        scratch = Path(temporary)
        database = scratch / "customers.sqlite3"
        with sqlite3.connect(database) as connection:
            connection.execute(
                "CREATE TABLE customers (customer_id INTEGER, customer_name TEXT)"
            )
            connection.executemany(
                "INSERT INTO customers VALUES (?, ?)",
                [(101, "林晓"), (102, "周宁")],
            )

        original_database_hash = hashlib.sha256(database.read_bytes()).digest()
        environment = os.environ.copy()
        source_path = str(ROOT / "src")
        environment["PYTHONPATH"] = os.pathsep.join(
            part for part in (source_path, environment.get("PYTHONPATH", "")) if part
        )
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "sqlite-scout-data")
        sql = "SELECT customer_id, customer_name FROM customers ORDER BY customer_id"

        saved = run_cli(
            environment,
            "query",
            str(database),
            sql,
            "--save-as",
            "常看客户",
            "--note",
            "核对客户信息",
        )
        assert "已收藏查询：常看客户" in saved, "CLI 未保存具名查询"
        assert "林晓" in saved and "周宁" in saved, "保存时未返回真实查询结果"

        reopened_list = run_cli(environment, "query-bookmark", "list")
        assert "常看客户" in reopened_list and "核对客户信息" in reopened_list, (
            "新 CLI 进程未加载已保存查询"
        )
        bookmark_line = next(
            line for line in reopened_list.splitlines() if line.startswith("常看客户\t")
        )
        bookmark_id = bookmark_line.split("\t", 2)[1]

        edited = run_cli(
            environment,
            "query-bookmark",
            "edit",
            bookmark_id,
            "--name",
            "客户列表",
            "--sql",
            "SELECT customer_id, customer_name FROM customers "
            "WHERE customer_id >= 102 ORDER BY customer_id",
            "--note",
            "只看编号较大的客户",
        )
        assert "已更新收藏查询：客户列表" in edited, "CLI 未更新具名查询"

        rerun = run_cli(environment, "query", str(database), "--bookmark", bookmark_id)
        assert "周宁" in rerun and "林晓" not in rerun, "CLI 未运行更新后的已保存 SQL"

        deleted = run_cli(environment, "query-bookmark", "delete", "客户列表")
        assert "已删除收藏查询：客户列表" in deleted, "CLI 未删除具名查询"
        remaining = run_cli(environment, "query-bookmark", "list")
        assert "还没有收藏查询。" in remaining, "删除后查询仍出现在列表中"
        assert hashlib.sha256(database.read_bytes()).digest() == original_database_hash, (
            "只读查询流程修改了源数据库"
        )

        print("具名查询保存、重启加载、编辑、执行和删除均通过。")
        print("执行结果仅包含：周宁；临时源数据库保持不变。")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
