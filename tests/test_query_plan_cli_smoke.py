"""验证 CLI 使用真实 SQLite 计划并绑定参数。"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from examples.query_plan.create_demo import create_database
from examples.query_plan.create_index import create_index


ROOT = Path(__file__).resolve().parents[1]
SQL = "SELECT order_id, customer_name, total_amount FROM orders WHERE customer_id = :customer_id"


class QueryPlanCliSmokeTests(unittest.TestCase):
    def test_explain_only_displays_plan_without_query_results(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = create_database(Path(directory) / "orders.sqlite")
            environment = os.environ.copy()
            source_path = str(ROOT / "src")
            environment["PYTHONPATH"] = os.pathsep.join(
                part for part in (source_path, environment.get("PYTHONPATH", "")) if part
            )

            completed = subprocess.run(
                [
                    sys.executable, "-m", "sqlite_scout", "query", str(database), SQL,
                    "--param", "customer_id=37", "--explain-only",
                ],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=True,
            )

            self.assertIn("查询计划：", completed.stdout)
            self.assertIn("：SCAN orders", completed.stdout)
            self.assertNotIn("order_id | customer_name | total_amount", completed.stdout)
            self.assertNotIn("第 1 页", completed.stdout)

    def test_parameterized_plan_changes_after_explicit_index_creation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = create_database(Path(directory) / "orders.sqlite")
            environment = os.environ.copy()
            source_path = str(ROOT / "src")
            environment["PYTHONPATH"] = os.pathsep.join(
                part for part in (source_path, environment.get("PYTHONPATH", "")) if part
            )

            def run_cli() -> str:
                completed = subprocess.run(
                    [
                        sys.executable, "-m", "sqlite_scout", "query", str(database), SQL,
                        "--param", "customer_id=37", "--explain",
                    ],
                    cwd=ROOT,
                    env=environment,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return completed.stdout

            def direct_plan() -> str:
                with sqlite3.connect(database) as connection:
                    return str(connection.execute(
                        f"EXPLAIN QUERY PLAN {SQL}", {"customer_id": 37}
                    ).fetchone()[3])

            def result_rows(output: str) -> list[str]:
                table_start = output.index("order_id | customer_name | total_amount\n")
                table_end = output.index("\n第 1 页", table_start)
                return sorted(output[table_start:table_end].splitlines()[2:])

            before = run_cli()
            before_detail = direct_plan()
            self.assertEqual(before_detail, "SCAN orders")
            self.assertIn(f"：{before_detail}", before)
            self.assertIn("客户037", before)
            before_rows = result_rows(before)
            self.assertEqual(len(before_rows), 50)

            create_index(database)
            after = run_cli()
            after_detail = direct_plan()
            self.assertIn("SEARCH orders USING INDEX idx_orders_customer_id", after_detail)
            self.assertIn(f"：{after_detail}", after)
            self.assertIn("客户037", after)
            self.assertEqual(result_rows(after), before_rows)


if __name__ == "__main__":
    unittest.main()
