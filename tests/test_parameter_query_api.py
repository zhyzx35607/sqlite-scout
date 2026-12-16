"""主 SQL 编辑器的命名参数查询与结果导出集成验证。"""

import csv
import io
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from sqlite_scout.web import create_app


class ParameterQueryApiTests(unittest.TestCase):
    def test_missing_named_parameter_returns_its_name(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "orders.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE orders (order_id INTEGER, customer_id INTEGER)")

            response = create_app(database).test_client().post(
                "/api/query",
                json={
                    "sql": "SELECT order_id FROM orders WHERE customer_id = :customer_id",
                    "parameters": {},
                },
            )

            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.get_json(), {"error": "请填写查询参数：customer_id"})

    def test_named_parameters_bind_for_pages_and_both_exports(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "orders.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute(
                    "CREATE TABLE orders "
                    "(order_id INTEGER, customer_id INTEGER, order_date TEXT, total REAL)"
                )
                connection.executemany(
                    "INSERT INTO orders VALUES (?, ?, ?, ?)",
                    [
                        (101, 7, "2025-01-03", 12.5),
                        (102, 7, "2025-02-04", 28.0),
                        (103, 7, "2025-03-12", 31.0),
                        (201, 9, "2025-02-10", 45.0),
                    ],
                )

            client = create_app(database).test_client()
            sql = (
                "SELECT order_id, customer_id, order_date, total FROM orders "
                "WHERE customer_id = :customer_id "
                "AND order_date >= :start_date AND order_date <= :end_date "
                "ORDER BY order_id"
            )
            parameters = {
                "customer_id": 7,
                "start_date": "2025-01-01",
                "end_date": "2025-02-28",
            }

            first_page = client.post(
                "/api/query",
                json={"sql": sql, "parameters": parameters, "page": 1, "page_size": 1},
            )
            self.assertEqual(first_page.status_code, 200, first_page.get_json())
            self.assertEqual(first_page.get_json()["rows"], [[101, 7, "2025-01-03", 12.5]])
            self.assertTrue(first_page.get_json()["has_more"])

            second_page = client.post(
                "/api/query",
                json={"sql": sql, "parameters": parameters, "page": 2, "page_size": 1},
            )
            self.assertEqual(second_page.status_code, 200, second_page.get_json())
            self.assertEqual(second_page.get_json()["rows"], [[102, 7, "2025-02-04", 28.0]])

            other_parameters = {**parameters, "customer_id": 9}
            csv_response = client.post(
                "/query.csv", json={"sql": sql, "parameters": other_parameters}
            )
            self.assertEqual(csv_response.status_code, 200, csv_response.get_json())
            csv_rows = list(
                csv.reader(io.StringIO(csv_response.get_data(as_text=True).lstrip("\ufeff")))
            )
            self.assertEqual(
                csv_rows,
                [
                    ["order_id", "customer_id", "order_date", "total"],
                    ["201", "9", "2025-02-10", "45.0"],
                ],
            )

            json_response = client.post(
                "/query.json", json={"sql": sql, "parameters": other_parameters}
            )
            self.assertEqual(json_response.status_code, 200, json_response.get_json())
            json_document = json.loads(json_response.get_data(as_text=True))
            self.assertEqual(
                json_document["columns"],
                ["order_id", "customer_id", "order_date", "total"],
            )
            self.assertEqual(json_document["rows"], [[201, 9, "2025-02-10", 45.0]])
            self.assertEqual(json_document["metadata"]["row_count"], 1)
            generated_at = datetime.fromisoformat(json_document["metadata"]["generated_at"])
            self.assertIsNotNone(generated_at.tzinfo)
            self.assertIsNotNone(generated_at.utcoffset())


if __name__ == "__main__":
    unittest.main()
