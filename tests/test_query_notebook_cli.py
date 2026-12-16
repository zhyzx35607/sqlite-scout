"""查询笔记 CLI 的保存、重开、参数运行与 CSV 冒烟测试。"""

import contextlib
import csv
import io
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlite_scout.cli import main


class QueryNotebookCliTests(unittest.TestCase):
    def test_module_entrypoint_reopens_saved_parameter_query(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "orders.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE orders (order_id INTEGER, customer_id INTEGER)")
                connection.executemany(
                    "INSERT INTO orders VALUES (?, ?)", [(101, 7), (201, 9)]
                )

            environment = os.environ.copy()
            source_path = str(Path(__file__).resolve().parents[1] / "src")
            environment["PYTHONPATH"] = os.pathsep.join(
                part for part in (source_path, environment.get("PYTHONPATH", "")) if part
            )
            environment["SQLITE_SCOUT_DATA_DIR"] = str(root / "data")

            def run_cli(*arguments: str) -> str:
                completed = subprocess.run(
                    [sys.executable, "-m", "sqlite_scout", *arguments],
                    cwd=Path(__file__).resolve().parents[1],
                    env=environment,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return completed.stdout

            sql = "SELECT order_id, customer_id FROM orders WHERE customer_id = :customer_id"
            created = run_cli(
                "query-notebook", "create", "--name", "客户订单", "--sql", sql,
                "--description", "customer_id=客户编号",
            )
            self.assertIn("已创建查询：客户订单", created)
            self.assertIn("参数：:customer_id（客户编号）", run_cli("query-notebook", "list"))

            result = run_cli(
                "query-notebook", "run", str(database), "客户订单", "--param", "customer_id=9"
            )
            self.assertRegex(result, re.compile(r"201\s+\|\s+9"))
            self.assertNotIn("101", result)

            help_text = run_cli("query-notebook", "run", "--help")
            self.assertIn("用法：", help_text)
            self.assertIn("绑定到已保存 SQL 中的", help_text)
            self.assertIn("--param 名称=值", help_text)

    def test_saved_query_runs_with_new_parameters_and_exports_csv(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "orders.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE orders (order_id INTEGER, customer_id INTEGER)")
                connection.executemany(
                    "INSERT INTO orders VALUES (?, ?)", [(101, 7), (201, 9)]
                )

            sql = "SELECT order_id, customer_id FROM orders WHERE customer_id = :customer_id"
            output = io.StringIO()
            with patch.dict("os.environ", {"SQLITE_SCOUT_DATA_DIR": str(root / "data")}), \
                    contextlib.redirect_stdout(output):
                self.assertEqual(
                    main([
                        "query-notebook", "create", "--name", "客户订单", "--sql", sql,
                        "--description", "customer_id=客户编号",
                    ]),
                    0,
                )
                # 每次命令都重新进入 main，验证保存的数据可在重新打开后读取。
                self.assertEqual(main(["query-notebook", "list"]), 0)
                self.assertEqual(
                    main([
                        "query-notebook", "run", str(database), "客户订单",
                        "--param", "customer_id=7", "--csv", str(root / "customer-7.csv"),
                    ]),
                    0,
                )
                self.assertEqual(
                    main([
                        "query-notebook", "run", str(database), "客户订单",
                        "--param", "customer_id=9",
                    ]),
                    0,
                )

            self.assertIn("客户订单", output.getvalue())
            self.assertIn("参数：:customer_id（客户编号）", output.getvalue())
            self.assertRegex(output.getvalue(), re.compile(r"201\s+\|\s+9"))
            with (root / "customer-7.csv").open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual(list(csv.reader(handle)), [["order_id", "customer_id"], ["101", "7"]])


if __name__ == "__main__":
    unittest.main()
