"""重复值 Web API 的真实 SQLite 集成测试。"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.web import create_app


class DuplicateValuesWebTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / "duplicates.sqlite"
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                'CREATE TABLE "duplicate values" '
                '("value" TEXT COLLATE NOCASE, "id" INTEGER, "payload" BLOB)'
            )
            connection.executemany(
                'INSERT INTO "duplicate values" VALUES (?, ?, ?)',
                [
                    ("A", 1, b"first"),
                    ("A", 2, b"second"),
                    ("a", 3, b"lower"),
                    (None, 4, None),
                    (None, 5, None),
                    ("one", 6, b"unique"),
                ],
            )
        self.client = create_app(self.database).test_client()

    def test_reports_duplicate_groups_and_json_safe_samples(self) -> None:
        response = self.client.get(
            "/api/duplicate-values",
            query_string={
                "table": "duplicate values",
                "column": "value",
                "sample_limit": "1",
            },
        )

        self.assertEqual(response.status_code, 200, response.get_json())
        payload = response.get_json()
        self.assertEqual(payload["table"], "duplicate values")
        self.assertEqual(payload["column"], "value")
        self.assertEqual(payload["duplicate_count"], 2)
        self.assertEqual(payload["duplicate_row_count"], 4)
        self.assertEqual(
            [(item["value"], item["count"]) for item in payload["duplicates"]],
            [(None, 2), ("A", 2)],
        )
        self.assertEqual(payload["duplicates"][0]["sample_rows"], [[None, 4, None]])
        self.assertEqual(payload["duplicates"][1]["sample_rows"], [["A", 1, {"base64": "Zmlyc3Q="}]])

    def test_supports_path_alias_and_field_alias(self) -> None:
        response = self.client.get(
            "/api/duplicates/duplicate%20values",
            query_string={"field": "value", "max_samples": "2"},
        )

        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(
            [len(item["sample_rows"]) for item in response.get_json()["duplicates"]],
            [2, 2],
        )

    def test_rejects_missing_relations_columns_and_invalid_sample_limits(self) -> None:
        cases = [
            {"table": "missing", "column": "value"},
            {"table": "duplicate values", "column": "missing"},
            {"table": "duplicate values", "column": "value", "sample_limit": "0"},
            {"table": "duplicate values", "column": "value", "sample_limit": "not-a-number"},
        ]
        for query in cases:
            with self.subTest(query=query):
                response = self.client.get("/api/duplicate-values", query_string=query)
                self.assertEqual(response.status_code, 400)
                self.assertIsInstance(response.get_json()["error"], str)


if __name__ == "__main__":
    unittest.main()
