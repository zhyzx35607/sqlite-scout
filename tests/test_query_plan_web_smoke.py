"""验证 Web 查询计划 API 分析当前 SQL，但不运行原查询。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlite_scout.web import create_app


SQL = "SELECT order_id FROM orders WHERE customer_id = :customer_id"


class QueryPlanWebSmokeTests(unittest.TestCase):
    def test_parameterized_plan_uses_current_schema_without_running_query(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "orders.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute(
                    "CREATE TABLE orders (order_id INTEGER, customer_id INTEGER)"
                )
                connection.executemany(
                    "INSERT INTO orders VALUES (?, ?)",
                    [(order_id, order_id % 100) for order_id in range(1, 1001)],
                )

            client = create_app(database).test_client()

            def read_plan() -> tuple[dict, str]:
                with sqlite3.connect(database) as connection:
                    detail = str(
                        connection.execute(
                            f"EXPLAIN QUERY PLAN {SQL}", {"customer_id": 37}
                        ).fetchone()[3]
                    )
                with patch(
                    "sqlite_scout.web.QueryRunner.run",
                    side_effect=AssertionError("plan API must not run the original query"),
                ):
                    response = client.post(
                        "/api/query-plan",
                        json={"sql": SQL, "parameters": {"customer_id": 37}},
                    )
                self.assertEqual(response.status_code, 200, response.get_json())
                payload = response.get_json()
                self.assertEqual(payload["sql"], SQL)
                self.assertEqual(payload["steps"][0]["detail"], detail)
                return payload, detail

            before, before_detail = read_plan()
            self.assertEqual(before_detail, "SCAN orders")

            with sqlite3.connect(database) as connection:
                connection.execute(
                    "CREATE INDEX idx_orders_customer_id ON orders(customer_id)"
                )

            after, after_detail = read_plan()
            self.assertIn("SEARCH orders USING INDEX idx_orders_customer_id", after_detail)
            self.assertNotEqual(before["steps"][0]["detail"], after["steps"][0]["detail"])

            with sqlite3.connect(database) as connection:
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
                    1000,
                )


if __name__ == "__main__":
    unittest.main()
