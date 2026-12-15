"""重复值分析测试。"""

import sqlite3
import unittest

from sqlite_scout.duplicate_values import find_duplicate_values


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


class DuplicateValuesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")

    def tearDown(self) -> None:
        self.connection.close()

    def test_groups_binary_values_and_samples_nulls(self) -> None:
        table = 'weird "table'
        column = 'odd "value'
        self.connection.execute(
            f"CREATE TABLE {quote_identifier(table)} "
            f"({quote_identifier(column)} TEXT COLLATE NOCASE, other INTEGER)"
        )
        self.connection.executemany(
            f"INSERT INTO {quote_identifier(table)} VALUES (?, ?)",
            [("A", 1), ("A", 2), ("a", 3), (None, 4), (None, 5), ("one", 6)],
        )

        result = find_duplicate_values(self.connection, table, column, sample_limit=1)

        self.assertEqual(result["table"], table)
        self.assertEqual(result["column"], column)
        self.assertEqual(result["columns"], [column, "other"])
        self.assertEqual(result["duplicate_count"], 2)
        self.assertEqual(result["duplicate_row_count"], 4)
        self.assertEqual(
            [(item["value"], item["count"]) for item in result["duplicates"]],
            [(None, 2), ("A", 2)],
        )
        self.assertEqual(result["duplicates"][0]["sample_rows"], [[None, 4]])
        self.assertEqual(result["duplicates"][1]["sample_rows"], [["A", 1]])
        self.assertIn("GROUP BY", result["sql"])

    def test_reports_empty_and_unique_tables(self) -> None:
        self.connection.execute('CREATE TABLE "empty" (value TEXT)')
        self.connection.execute('CREATE TABLE "unique_values" (value TEXT)')
        self.connection.executemany('INSERT INTO "unique_values" VALUES (?)', [("a",), ("b",)])

        empty = find_duplicate_values(self.connection, "empty", "value")
        unique = find_duplicate_values(self.connection, "unique_values", "value")

        self.assertEqual(empty["message"], "表为空，未发现重复值。")
        self.assertEqual(unique["message"], "未发现重复值。")
        self.assertEqual(empty["duplicates"], [])
        self.assertEqual(unique["duplicate_row_count"], 0)

    def test_supports_views_and_validates_inputs(self) -> None:
        self.connection.execute('CREATE TABLE "source" (value TEXT)')
        self.connection.executemany('INSERT INTO "source" VALUES (?)', [("x",), ("x",)])
        self.connection.execute('CREATE VIEW "source_view" AS SELECT value FROM source')

        result = find_duplicate_values(self.connection, "source_view", "VALUE")

        self.assertEqual(result["duplicates"][0]["value"], "x")
        with self.assertRaises(KeyError):
            find_duplicate_values(self.connection, "missing", "value")
        with self.assertRaises(KeyError):
            find_duplicate_values(self.connection, "source", "missing")
        with self.assertRaises(ValueError):
            find_duplicate_values(self.connection, "source", "value", sample_limit=0)


if __name__ == "__main__":
    unittest.main()
