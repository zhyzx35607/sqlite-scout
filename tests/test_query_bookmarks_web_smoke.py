"""通过 Flask 网页入口验证 SQL 收藏和只读执行。"""

import hashlib
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlite_scout.web import create_app


class QueryBookmarkWebSmokeTests(unittest.TestCase):
    def test_bookmark_survives_app_restart_and_runs_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "customers.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE customers (id INTEGER, name TEXT)")
                connection.executemany(
                    "INSERT INTO customers VALUES (?, ?)", [(101, "林晓"), (102, "周宁")]
                )
            original_database = hashlib.sha256(database.read_bytes()).digest()
            sql = "SELECT id, name FROM customers ORDER BY id"

            with patch.dict(os.environ, {"SQLITE_SCOUT_DATA_DIR": str(root / "app-data")}):
                first_client = create_app(database).test_client()
                created = first_client.post(
                    "/api/query-bookmarks",
                    json={"name": "常看客户", "sql": sql, "note": "核对客户信息"},
                )
                self.assertEqual(created.status_code, 201)

                reopened_client = create_app(database).test_client()
                queries = reopened_client.get("/api/query-bookmarks").json["queries"]
                self.assertEqual(len(queries), 1)
                self.assertEqual(queries[0]["name"], "常看客户")
                saved = reopened_client.get(
                    f"/api/query-bookmarks/{queries[0]['id']}"
                ).json["query"]
                result = reopened_client.post("/api/query", json={"sql": saved["sql"]})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json["rows"], [[101, "林晓"], [102, "周宁"]])

                rejected_write = reopened_client.post(
                    "/api/query", json={"sql": "DELETE FROM customers"}
                )
                self.assertEqual(rejected_write.status_code, 400)

            self.assertEqual(hashlib.sha256(database.read_bytes()).digest(), original_database)


if __name__ == "__main__":
    unittest.main()
