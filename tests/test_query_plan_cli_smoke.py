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

            before = run_cli()
            before_detail = direct_plan()
            self.assertEqual(before_detail, "SCAN orders")
            self.assertIn(f"：{before_detail}", before)
            self.assertIn("客户037", before)

            create_index(database)
            after = run_cli()
            after_detail = direct_plan()
            self.assertIn("SEARCH orders USING INDEX idx_orders_customer_id", after_detail)
            self.assertIn(f"：{after_detail}", after)
            self.assertIn("客户037", after)


if __name__ == "__main__":
    unittest.main()
