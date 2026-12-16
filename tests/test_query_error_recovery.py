"""主 SQL 查询 API 错误反馈与修正后恢复的真实 SQLite 集成验证。"""

import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.web import create_app


class QueryErrorRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "orders.sqlite3"
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "CREATE TABLE orders (order_id INTEGER PRIMARY KEY, label TEXT NOT NULL)"
            )
            connection.executemany(
                "INSERT INTO orders VALUES (?, ?)", [(1, "first"), (2, "second")]
            )
        self.client = create_app(self.database).test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _database_digest(self) -> str:
        return hashlib.sha256(self.database.read_bytes()).hexdigest()

    def _post_query(self, sql: str, parameters: dict[str, object] | None = None):
        return self.client.post(
            "/api/query", json={"sql": sql, "parameters": parameters or {}}
        )

    def _sqlite_error_offset(self, sql: str) -> int | None:
        with sqlite3.connect(self.database) as connection:
            try:
                connection.execute(sql)
            except sqlite3.Error as error:
                offset = getattr(error, "sqlite_error_offset", None)
                return offset if isinstance(offset, int) and offset >= 0 else None
        self.fail("The malformed SQL unexpectedly succeeded in SQLite")

    def _assert_query_error(self, response, expected_text: str) -> dict[str, object]:
        self.assertEqual(response.status_code, 400, response.get_json())
        payload = response.get_json()
        self.assertIsInstance(payload, dict)
        self.assertIsInstance(payload.get("error"), str)
        self.assertTrue(payload["error"].strip())
        self.assertIn(expected_text, payload["error"].casefold())
        return payload

    def test_syntax_error_preserves_database_and_corrected_query_succeeds(self) -> None:
        sql = "SELECT order_id,\nFROM orders"
        offset = self._sqlite_error_offset(sql)
        original_digest = self._database_digest()

        failure = self._post_query(sql)

        payload = self._assert_query_error(failure, "syntax")
        self.assertEqual(self._database_digest(), original_digest)
        if offset is not None:
            prefix = sql.encode("utf-8")[:offset].decode("utf-8", errors="ignore")
            expected_location = {
                "line": prefix.count("\n") + 1,
                "column": len(prefix.rsplit("\n", 1)[-1]) + 1,
            }
            self.assertEqual(payload.get("location"), expected_location)

        corrected = self._post_query("SELECT order_id FROM orders ORDER BY order_id")

        self.assertEqual(corrected.status_code, 200, corrected.get_json())
        self.assertEqual(corrected.get_json()["rows"], [[1], [2]])

    def test_missing_table_preserves_database_and_succeeds_after_table_is_added(self) -> None:
        sql = "SELECT order_id FROM recovered_orders ORDER BY order_id"
        original_digest = self._database_digest()

        failure = self._post_query(sql)

        self._assert_query_error(failure, "no such table")
        self.assertEqual(self._database_digest(), original_digest)

        with sqlite3.connect(self.database) as connection:
            connection.execute("CREATE TABLE recovered_orders (order_id INTEGER)")
            connection.executemany(
                "INSERT INTO recovered_orders VALUES (?)", [(7,), (8,)]
            )

        corrected = self._post_query(sql)

        self.assertEqual(corrected.status_code, 200, corrected.get_json())
        self.assertEqual(corrected.get_json()["rows"], [[7], [8]])

    def test_missing_named_parameter_is_explained_and_query_succeeds_when_supplied(self) -> None:
        sql = "SELECT order_id, label FROM orders WHERE order_id = :order_id"
        original_digest = self._database_digest()

        failure = self._post_query(sql)

        payload = self._assert_query_error(failure, "请填写查询参数：order_id")
        self.assertEqual(payload["error"], "请填写查询参数：order_id")
        self.assertEqual(self._database_digest(), original_digest)

        corrected = self._post_query(sql, {"order_id": 2})

        self.assertEqual(corrected.status_code, 200, corrected.get_json())
        self.assertEqual(corrected.get_json()["rows"], [[2, "second"]])


if __name__ == "__main__":
    unittest.main()
