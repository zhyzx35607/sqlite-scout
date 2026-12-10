"""通过独立 CLI 进程验证 SQL 收藏持久化与重新执行。"""

import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class QueryBookmarkCliSmokeTests(unittest.TestCase):
    def test_saved_query_survives_cli_restart_and_returns_real_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "customers.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute(
                    "CREATE TABLE customers (customer_id INTEGER, customer_name TEXT)"
                )
                connection.executemany(
                    "INSERT INTO customers VALUES (?, ?)",
                    [(101, "林晓"), (102, "周宁")],
                )

            original_database = hashlib.sha256(database.read_bytes()).digest()
            environment = os.environ.copy()
            source_path = str(ROOT / "src")
            environment["PYTHONPATH"] = os.pathsep.join(
                part for part in (source_path, environment.get("PYTHONPATH", "")) if part
            )
            environment["SQLITE_SCOUT_DATA_DIR"] = str(root / "sqlite-scout-data")
            sql = "SELECT customer_id, customer_name FROM customers ORDER BY customer_id"

            def run_cli(*arguments: str) -> str:
                completed = subprocess.run(
                    [sys.executable, "-m", "sqlite_scout", *arguments],
                    cwd=ROOT,
                    env=environment,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return completed.stdout

            first_run = run_cli(
                "query",
                str(database),
                sql,
                "--save-as",
                "常看客户",
                "--note",
                "核对最近客户信息",
            )
            self.assertIn("已收藏查询：常看客户", first_run)
            self.assertIn("林晓", first_run)

            reopened_list = run_cli("query-bookmark", "list")
            self.assertIn("常看客户", reopened_list)
            self.assertIn("核对最近客户信息", reopened_list)
            bookmark_id = reopened_list.split("\t", 2)[1]

            edited = run_cli(
                "query-bookmark",
                "edit",
                bookmark_id,
                "--name",
                "客户列表",
                "--sql",
                "SELECT customer_id, customer_name FROM customers WHERE customer_id >= 102",
                "--note",
                "仅查看编号较大的客户",
            )
            self.assertIn("已更新收藏查询：客户列表", edited)

            edited_list = run_cli("query-bookmark", "list")
            self.assertIn("客户列表", edited_list)
            self.assertIn("仅查看编号较大的客户", edited_list)
            self.assertNotIn("常看客户", edited_list)

            rerun = run_cli("query", str(database), "--bookmark", bookmark_id)
            self.assertIn("周宁", rerun)
            self.assertNotIn("林晓", rerun)

            deleted = run_cli("query-bookmark", "delete", "客户列表")
            self.assertIn("已删除收藏查询：客户列表", deleted)
            self.assertIn("还没有收藏查询。", run_cli("query-bookmark", "list"))
            self.assertEqual(hashlib.sha256(database.read_bytes()).digest(), original_database)


if __name__ == "__main__":
    unittest.main()
