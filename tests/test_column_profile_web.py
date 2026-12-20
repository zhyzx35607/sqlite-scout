"""单字段分析 Web API 的真实 SQLite 集成与兼容性测试。"""

import csv
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlite_scout.web import create_app


class ColumnProfileWebTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / "profile.sqlite"
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                'CREATE TABLE "profile values" '
                '(value TEXT COLLATE NOCASE, amount REAL, payload BLOB)'
            )
            connection.executemany(
                'INSERT INTO "profile values" VALUES (?, ?, ?)',
                [
                    ("alpha", 10, b"first"),
                    ("alpha", 10, b"first"),
                    ("alpha", 20, b"first"),
                    ("Beta", 30, b"second"),
                    ("Beta", 30, None),
                    ("beta", 40, None),
                    ("", None, None),
                    (None, None, None),
                ],
            )
            connection.execute("CREATE TABLE many (value TEXT)")
            connection.executemany(
                "INSERT INTO many VALUES (?)",
                [(f"v{index:02d}",) for index in reversed(range(12))] + [("v05",), ("v05",)],
            )
            connection.execute("CREATE TABLE empty (value TEXT)")
            connection.execute("CREATE TABLE nulls (value TEXT)")
            connection.executemany("INSERT INTO nulls VALUES (?)", [(None,), (None,)])
            connection.execute('CREATE TABLE "odd\"\" table" ("field\"\" name" TEXT, "" INTEGER)')
            connection.execute('INSERT INTO "odd\"\" table" VALUES (?, ?)', ("quoted", 0))
            connection.execute('CREATE VIEW profile_view AS SELECT * FROM "profile values"')
        self.client = create_app(self.database).test_client()

    def test_selected_field_never_calls_legacy_full_table_profiler(self) -> None:
        with patch("sqlite_scout.web.profile_table", side_effect=AssertionError("full table scan")):
            response = self.client.get(
                "/api/profile", query_string={"table": "profile values", "column": "value"}
            )

        self.assertEqual(response.status_code, 200, response.get_json())
        payload = response.get_json()
        self.assertEqual(payload["row_count"], 8)
        self.assertEqual(len(payload["columns"]), 1)
        column = payload["columns"][0]
        self.assertEqual(column["name"], "value")
        self.assertEqual(column["null_count"], 1)
        self.assertEqual(column["null_ratio"], 0.125)
        self.assertEqual(column["non_null_count"], 7)
        self.assertEqual(column["unique_count"], 4)
        self.assertEqual(column["common_values"], [
            {"value": "alpha", "count": 3, "storage_type": "text"},
            {"value": "Beta", "count": 2, "storage_type": "text"},
            {"value": "", "count": 1, "storage_type": "text"},
            {"value": "beta", "count": 1, "storage_type": "text"},
        ])

    def test_default_top_ten_and_ties_are_deterministic(self) -> None:
        query = {"table": "many", "column": "value"}
        first = self.client.get("/api/profile", query_string=query)
        second = self.client.get("/api/profile", query_string=query)

        self.assertEqual(first.status_code, 200, first.get_json())
        self.assertEqual(first.get_json(), second.get_json())
        payload = first.get_json()
        self.assertEqual(payload["row_count"], 14)
        column = payload["columns"][0]
        self.assertEqual(column["unique_count"], 12)
        self.assertEqual(column["non_null_count"], 14)
        self.assertEqual([item["value"] for item in column["common_values"]], [
            "v05", "v00", "v01", "v02", "v03", "v04", "v06", "v07", "v08", "v09",
        ])
        self.assertEqual([item["count"] for item in column["common_values"]], [3] + [1] * 9)

    def test_path_alias_and_top_only_limit_common_values(self) -> None:
        full = self.client.get(
            "/api/profile/profile%20values", query_string={"column": "value"}
        ).get_json()
        response = self.client.get(
            "/api/profile/profile%20values", query_string={"column": "value", "top": "1"}
        )

        self.assertEqual(response.status_code, 200, response.get_json())
        limited = response.get_json()
        self.assertEqual(limited["row_count"], full["row_count"])
        self.assertEqual(limited["columns"][0]["common_values"], full["columns"][0]["common_values"][:1])
        for key in ("null_count", "null_ratio", "non_null_count", "unique_count"):
            self.assertEqual(limited["columns"][0][key], full["columns"][0][key])

    def test_empty_and_all_null_fields_return_complete_counts(self) -> None:
        for table, rows in (("empty", 0), ("nulls", 2)):
            with self.subTest(table=table):
                response = self.client.get(
                    "/api/profile", query_string={"table": table, "column": "value"}
                )
                self.assertEqual(response.status_code, 200, response.get_json())
                payload = response.get_json()
                self.assertEqual(payload["row_count"], rows)
                column = payload["columns"][0]
                self.assertEqual(column["null_count"], rows)
                self.assertEqual(column["null_ratio"], 1.0 if rows else 0.0)
                self.assertEqual(column["non_null_count"], 0)
                self.assertEqual(column["unique_count"], 0)
                self.assertEqual(column["common_values"], [])
                self.assertEqual(column["observed_types"], [])
                self.assertIsNone(column["min_value"])
                self.assertIsNone(column["max_value"])

    def test_blob_common_values_use_existing_json_encoding(self) -> None:
        response = self.client.get(
            "/api/profile", query_string={"table": "profile values", "column": "payload"}
        )

        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["columns"][0]["common_values"], [
            {"value": {"base64": "Zmlyc3Q="}, "count": 3, "storage_type": "blob"},
            {"value": {"base64": "c2Vjb25k"}, "count": 1, "storage_type": "blob"},
        ])

    def test_selected_numeric_field_preserves_type_and_range_information(self) -> None:
        response = self.client.get(
            "/api/profile", query_string={"table": "profile values", "column": "amount"}
        )

        self.assertEqual(response.status_code, 200, response.get_json())
        column = response.get_json()["columns"][0]
        self.assertEqual(column["type"], "REAL")
        self.assertEqual(column["declared_type"], "REAL")
        self.assertEqual(column["observed_types"], ["real"])
        self.assertEqual((column["min_value"], column["max_value"]), (10.0, 40.0))
        self.assertEqual(column["common_values"][0], {"value": 10.0, "count": 2, "storage_type": "real"})

    def test_quoted_and_empty_column_names_are_supported(self) -> None:
        for name, value in (('field" name', "quoted"), ("", 0)):
            with self.subTest(name=name):
                response = self.client.get(
                    "/api/profile", query_string={"table": 'odd" table', "column": name}
                )
                self.assertEqual(response.status_code, 200, response.get_json())
                column = response.get_json()["columns"][0]
                self.assertEqual(column["name"], name)
                self.assertEqual(column["common_values"][0]["value"], value)

    def test_invalid_tables_fields_and_top_return_client_errors(self) -> None:
        cases = [
            {"table": "missing", "column": "value"},
            {"table": "profile_view", "column": "value"},
            {"table": "profile values", "column": "missing"},
            *[
                {"table": "profile values", "column": "value", "top": top}
                for top in ("0", "-1", "1.5", "not-a-number", "", str(2**63))
            ],
        ]
        for query in cases:
            with self.subTest(query=query):
                response = self.client.get("/api/profile", query_string=query)
                self.assertEqual(response.status_code, 400)
                self.assertIsInstance(response.get_json()["error"], str)

    def test_legacy_api_and_csv_still_include_all_fields_and_ranges(self) -> None:
        with patch("sqlite_scout.web.profile_columns", side_effect=AssertionError("new profiler")):
            response = self.client.get("/api/profile", query_string={"table": "profile values"})
            exported = self.client.get("/profile.csv", query_string={"table": "profile values"})

        self.assertEqual(response.status_code, 200, response.get_json())
        columns = {column["name"]: column for column in response.get_json()["columns"]}
        self.assertEqual(set(columns), {"value", "amount", "payload"})
        self.assertEqual(columns["amount"]["observed_types"], ["real"])
        self.assertEqual((columns["amount"]["min_value"], columns["amount"]["max_value"]), (10.0, 40.0))
        self.assertEqual(columns["value"]["common_values"][0], {"value": "alpha", "count": 3})
        self.assertEqual(exported.status_code, 200)
        self.assertIn("text/csv", exported.content_type)
        csv_rows = list(csv.DictReader(io.StringIO(exported.data.decode("utf-8-sig"))))
        self.assertEqual({row["字段名"] for row in csv_rows}, set(columns))
        amount = next(row for row in csv_rows if row["字段名"] == "amount")
        self.assertEqual((amount["行数"], amount["空值数"], amount["最小值"], amount["最大值"]), ("8", "2", "10.0", "40.0"))


if __name__ == "__main__":
    unittest.main()
