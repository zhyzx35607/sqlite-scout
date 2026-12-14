"""原生表单下载用实际生成文件的行数确认导出结果。"""

from contextlib import closing
import csv
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import sqlite_scout.web as web
from sqlite_scout.web import create_app


class QueryWebExportStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        data_dir = patch.dict(os.environ, SQLITE_SCOUT_DATA_DIR=str(root / "app-data"))
        data_dir.start()
        self.addCleanup(data_dir.stop)
        self.database = root / "records.sqlite"
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("CREATE TABLE records (id INTEGER, name TEXT)")
            connection.executemany("INSERT INTO records VALUES (?, ?)", [(1, "林小雨"), (2, "周宁")])
        self.client = create_app(self.database).test_client()
        self.sql = "SELECT id, name FROM records WHERE id <= :upper ORDER BY id"
        self.token = "a" * 32

    def test_receipt_uses_actual_export_count_instead_of_preview(self) -> None:
        preview = self.client.post("/api/query/export-preview", json={
            "sql": self.sql, "parameters": {"upper": 2}, "format": "csv",
        })
        self.assertEqual(preview.get_json()["row_count"], 2)
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("DELETE FROM records WHERE id = 2")
        for output_format in ("csv", "json"):
            for upper in (2, 0):
                with self.subTest(format=output_format, upper=upper):
                    with self.client.post(f"/query.{output_format}", data={
                        "sql": self.sql, "parameters": json.dumps({"upper": upper}),
                        "download_token": self.token,
                    }) as response:
                        self.assertEqual(response.status_code, 200)
                        expected_count = 1 if upper else 0
                        self.assertEqual(response.headers["X-SQLite-Scout-Row-Count"], str(expected_count))
                        cookie = self.client.get_cookie(f"sqlite_scout_query_export_{self.token}")
                        self.assertEqual(cookie.value, str(expected_count))
                        if output_format == "csv":
                            rows = list(csv.reader(io.StringIO(response.get_data().decode("utf-8-sig"))))[1:]
                        else:
                            rows = response.get_json()["rows"]
                        self.assertEqual(len(rows), expected_count)

    def test_invalid_download_tokens_do_not_generate_a_receipt(self) -> None:
        for token in ("", "a" * 31, "a" * 33, "A" * 32, "../other", 1, []):
            with self.subTest(token=token):
                with self.client.post("/query.csv", json={
                    "sql": self.sql, "parameters": {"upper": 2}, "download_token": token,
                }) as response:
                    self.assertEqual(response.status_code, 400)
                    self.assertNotIn("Set-Cookie", response.headers)

    def test_existing_downloads_without_a_token_are_unchanged(self) -> None:
        with self.client.post("/query.csv", json={
            "sql": self.sql, "parameters": {"upper": 2},
        }) as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["X-SQLite-Scout-Row-Count"], "2")
            self.assertNotIn("Set-Cookie", response.headers)

    def test_failed_export_after_successful_preview_sets_failure_receipt(self) -> None:
        preview = self.client.post("/api/query/export-preview", json={
            "sql": self.sql, "parameters": {"upper": 2}, "format": "csv",
        })
        self.assertEqual(preview.status_code, 200)
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("DROP TABLE records")

        with self.client.post("/query.csv", data={
            "sql": self.sql, "parameters": json.dumps({"upper": 2}),
            "download_token": self.token,
        }) as response:
            self.assertEqual(response.status_code, 400)
            self.assertEqual(self.client.get_cookie(
                f"sqlite_scout_query_export_{self.token}"
            ).value, "error")
            self.assertNotIn("X-SQLite-Scout-Row-Count", response.headers)
            self.assertNotIn("Content-Disposition", response.headers)

    def test_unexpected_export_failure_sets_failure_receipt_and_500(self) -> None:
        with patch.object(web, "_query_export_response", side_effect=RuntimeError("boom")):
            with self.client.post("/query.csv", json={
                "sql": self.sql, "parameters": {"upper": 2},
                "download_token": self.token,
            }) as response:
                self.assertEqual(response.status_code, 500)
                self.assertEqual(response.get_json(), {"error": "导出失败，请重试。"})
                self.assertEqual(self.client.get_cookie(
                    f"sqlite_scout_query_export_{self.token}"
                ).value, "error")
                self.assertNotIn("X-SQLite-Scout-Row-Count", response.headers)


if __name__ == "__main__":
    unittest.main()
