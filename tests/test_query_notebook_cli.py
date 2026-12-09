"""查询笔记 CLI 的保存、重开、参数运行与 CSV 冒烟测试。"""

import contextlib
import csv
import io
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlite_scout.cli import main


class QueryNotebookCliTests(unittest.TestCase):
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
