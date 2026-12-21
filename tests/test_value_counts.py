"""Tests for exact SQLite column value counts."""

import sqlite3
import unittest

from sqlite_scout.data_profile import count_column_values


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


class ValueCountTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")

    def tearDown(self) -> None:
        self.connection.close()

    def test_counts_null_and_mixed_storage_types_with_deterministic_ranking(self) -> None:
        table = '活动 "记录'
        column = "值 字段"
        self.connection.execute(
            f"CREATE TABLE {quote_identifier(table)} ({quote_identifier(column)})"
        )
        values = [None] * 4 + [""] * 3 + [0] * 2 + [0.0] * 2 + ["same"] * 2 + [b"x"] * 2 + ["a", "A"]
        self.connection.executemany(
            f"INSERT INTO {quote_identifier(table)} VALUES (?)",
            [(value,) for value in values],
        )
        self.connection.commit()

        result = count_column_values(self.connection, table, column, top=4)

        self.assertEqual(result["table"], table)
        self.assertEqual(result["column"], column)
        self.assertEqual(result["total_rows"], 17)
        self.assertEqual(
            result["values"],
            [
                {"value": None, "count": 4, "storage_type": "null"},
                {"value": "", "count": 3, "storage_type": "text"},
                {"value": b"x", "count": 2, "storage_type": "blob"},
                {"value": 0, "count": 2, "storage_type": "integer"},
            ],
        )
        self.assertEqual(result["remaining_count"], 6)
        self.assertFalse(self.connection.in_transaction)

        all_values = count_column_values(self.connection, table, column, top=20)
        self.assertEqual(
            all_values["values"],
            [
                {"value": None, "count": 4, "storage_type": "null"},
                {"value": "", "count": 3, "storage_type": "text"},
                {"value": b"x", "count": 2, "storage_type": "blob"},
                {"value": 0, "count": 2, "storage_type": "integer"},
                {"value": 0.0, "count": 2, "storage_type": "real"},
                {"value": "same", "count": 2, "storage_type": "text"},
                {"value": "A", "count": 1, "storage_type": "text"},
                {"value": "a", "count": 1, "storage_type": "text"},
            ],
        )
        self.assertEqual(all_values["remaining_count"], 0)

    def test_case_insensitive_column_lookup_and_caller_transaction_ownership(self) -> None:
        self.connection.execute('CREATE TABLE "Pending Rows" ("Mixed Case" TEXT)')
        self.connection.execute("BEGIN")
        self.connection.execute('INSERT INTO "Pending Rows" VALUES (?)', ("uncommitted",))

        result = count_column_values(self.connection, "pending rows", "mixed case")

        self.assertEqual(result["column"], "Mixed Case")
        self.assertEqual(result["total_rows"], 1)
        self.assertEqual(
            result["values"],
            [{"value": "uncommitted", "count": 1, "storage_type": "text"}],
        )
        self.assertTrue(self.connection.in_transaction)

        with self.assertRaisesRegex(KeyError, "找不到字段：missing"):
            count_column_values(self.connection, "pending rows", "missing")
        self.assertTrue(self.connection.in_transaction)
        self.connection.rollback()

    def test_invalid_top_is_rejected_without_starting_transaction(self) -> None:
        self.connection.execute('CREATE TABLE "values_table" (value)')

        for top in (0, -1, True, False, 1.0, "1", None):
            with self.subTest(top=top):
                with self.assertRaisesRegex(ValueError, "top 必须是正整数"):
                    count_column_values(self.connection, "values_table", "value", top=top)
                self.assertFalse(self.connection.in_transaction)

    def test_empty_table_has_zero_rows_and_no_values(self) -> None:
        self.connection.execute('CREATE TABLE "empty" (value TEXT)')

        result = count_column_values(self.connection, "empty", "value")

        self.assertEqual(
            result,
            {
                "table": "empty",
                "column": "value",
                "total_rows": 0,
                "values": [],
                "remaining_count": 0,
            },
        )
        self.assertFalse(self.connection.in_transaction)


if __name__ == "__main__":
    unittest.main()
