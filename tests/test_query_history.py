"""查询历史的参数持久化、旧数据库迁移与重放测试。"""

import contextlib
import io
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlite_scout.cli import main
from sqlite_scout.query_runner import QueryHistoryStore
from sqlite_scout.web import create_app


class QueryHistoryTests(unittest.TestCase):
    def test_migrates_existing_history_and_persists_parameters(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "orders.sqlite3"
            history_path = root / "query-history.sqlite3"
            with sqlite3.connect(database):
                pass
            with sqlite3.connect(history_path) as connection:
                connection.execute(
                    "CREATE TABLE query_history ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "database_path TEXT NOT NULL, sql TEXT NOT NULL, created_at TEXT NOT NULL)"
                )
                connection.execute(
                    "INSERT INTO query_history (database_path, sql, created_at) "
                    "VALUES (?, ?, ?)",
                    (str(database.resolve()), "SELECT 1", "2025-01-01T00:00:00+00:00"),
                )

            history = QueryHistoryStore(history_path)
            existing = history.list(database)
            self.assertEqual(existing[0]["sql"], "SELECT 1")
            self.assertEqual(existing[0]["parameters"], {})

            parameters = {"customer_id": 102, "start_date": "2025-03-01"}
            recorded = history.record(
                "SELECT :customer_id, :start_date", database, parameters
            )
            self.assertEqual(recorded["parameters"], parameters)
            self.assertEqual(history.list(database)[0]["parameters"], parameters)

    def test_web_history_api_returns_parameters_for_replay(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "orders.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE orders (order_id INTEGER, customer_id INTEGER)")
                connection.executemany(
                    "INSERT INTO orders VALUES (?, ?)", [(5004, 102), (5005, 102), (5006, 102)]
                )

            with patch.dict(os.environ, {"SQLITE_SCOUT_DATA_DIR": str(root / "app-data")}):
                client = create_app(database).test_client()
                sql = "SELECT order_id FROM orders WHERE customer_id = :customer_id"
                parameters = {"customer_id": 102}
                response = client.post(
                    "/api/query", json={"sql": sql, "parameters": parameters}
                )
                self.assertEqual(response.status_code, 200, response.get_json())

                history_response = client.get("/api/query/history")
                self.assertEqual(history_response.status_code, 200)
                history_item = history_response.get_json()["queries"][0]
                self.assertEqual(history_item["sql"], sql)
                self.assertEqual(history_item["parameters"], parameters)

                replay = client.post(
                    "/api/query",
                    json={"sql": history_item["sql"], "parameters": history_item["parameters"]},
                )
                self.assertEqual(replay.status_code, 200, replay.get_json())
                self.assertEqual(replay.get_json()["rows"], [[5004], [5005], [5006]])

    def test_cli_open_reuses_history_parameters_and_allows_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "orders.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE orders (order_id INTEGER, customer_id INTEGER)")
                connection.executemany(
                    "INSERT INTO orders VALUES (?, ?)", [(5004, 102), (6001, 101)]
                )

            output = io.StringIO()
            with patch.dict(os.environ, {"SQLITE_SCOUT_DATA_DIR": str(root / "app-data")}):
                with contextlib.redirect_stdout(output):
                    self.assertEqual(
                        main([
                            "query", str(database),
                            "SELECT order_id FROM orders WHERE customer_id = :customer_id",
                            "--param", "customer_id=102",
                        ]),
                        0,
                    )
                    history = QueryHistoryStore().list(database)
                    query_id = str(history[0]["id"])

                    output.seek(0)
                    output.truncate(0)
                    self.assertEqual(main(["query", str(database), "--open", query_id]), 0)
                    self.assertIn("5004", output.getvalue())
                    self.assertNotIn("6001", output.getvalue())

                    output.seek(0)
                    output.truncate(0)
                    self.assertEqual(
                        main([
                            "query", str(database), "--open", query_id,
                            "--param", "customer_id=101",
                        ]),
                        0,
                    )
                    self.assertIn("6001", output.getvalue())
                    self.assertNotIn("5004", output.getvalue())


if __name__ == "__main__":
    unittest.main()
