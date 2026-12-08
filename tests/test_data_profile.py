"""数据概览的 SQLite 功能测试。"""

import sqlite3
import unittest

from sqlite_scout.data_profile import profile_table


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


class DataProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")

    def tearDown(self) -> None:
        self.connection.close()

    def test_profiles_mixed_columns_with_nulls_and_duplicates(self) -> None:
        table = 'fixture "data'
        weird_column = 'odd "field'
        self.connection.execute(
            f"CREATE TABLE {quote_identifier(table)} "
            f"(id INTEGER, label TEXT, amount REAL, {quote_identifier(weird_column)} TEXT)"
        )
        self.connection.executemany(
            f"INSERT INTO {quote_identifier(table)} VALUES (?, ?, ?, ?)",
            [
                (1, "A", 1.25, "x"),
                (2, "A", None, "x"),
                (2, "B", 3.5, None),
                (None, "A", 3.5, "y"),
            ],
        )

        result = profile_table(self.connection, table)

        self.assertEqual(result["row_count"], 4)
        columns = {column["name"]: column for column in result["columns"]}
        self.assertEqual(columns["id"]["declared_type"], "INTEGER")
        self.assertEqual(columns["id"]["affinity"], "INTEGER")
        self.assertEqual(columns["id"]["observed_types"], ["integer"])
        self.assertEqual(columns["id"]["null_count"], 1)
        self.assertEqual(columns["id"]["null_ratio"], 0.25)
        self.assertEqual(columns["id"]["unique_count"], 2)
        self.assertEqual((columns["id"]["min_value"], columns["id"]["max_value"]), (1, 2))
        self.assertEqual(columns["label"]["observed_types"], ["text"])
        self.assertEqual(columns["label"]["common_values"][0], {"value": "A", "count": 3})
        self.assertEqual(columns["amount"]["null_count"], 1)
        self.assertEqual(columns["amount"]["observed_types"], ["real"])
        self.assertEqual((columns["amount"]["min_value"], columns["amount"]["max_value"]), (1.25, 3.5))
        self.assertEqual(columns[weird_column]["unique_count"], 2)
        self.assertEqual(
            self.connection.execute(f"SELECT COUNT(*) FROM {quote_identifier(table)}").fetchone()[0],
            4,
        )

    def test_empty_table_returns_zero_counts_and_no_ranges(self) -> None:
        self.connection.execute('CREATE TABLE "empty" (count INTEGER, title TEXT)')

        result = profile_table(self.connection, "empty")

        self.assertEqual(result["row_count"], 0)
        columns = {column["name"]: column for column in result["columns"]}
        self.assertEqual(columns["count"]["null_count"], 0)
        self.assertEqual(columns["count"]["unique_count"], 0)
        self.assertIsNone(columns["count"]["min_value"])
        self.assertIsNone(columns["count"]["max_value"])
        self.assertEqual(columns["title"]["common_values"], [])

    def test_table_lookup_is_case_insensitive_and_allows_sqlite_prefix(self) -> None:
        self.connection.execute('CREATE TABLE "sqliteXfoo" (value TEXT)')
        self.connection.execute('INSERT INTO "sqliteXfoo" VALUES (\'可用\')')

        result = profile_table(self.connection, "SQLITEXFOO")

        self.assertEqual(result["row_count"], 1)
        self.assertEqual(result["columns"][0]["common_values"], [{"value": "可用", "count": 1}])

    def test_text_values_remain_distinct_when_column_uses_nocase_collation(self) -> None:
        self.connection.execute('CREATE TABLE "labels" (value TEXT COLLATE NOCASE)')
        self.connection.executemany('INSERT INTO "labels" VALUES (?)', [("A",), ("a",), ("A",)])

        result = profile_table(self.connection, "labels")

        column = result["columns"][0]
        self.assertEqual(column["unique_count"], 2)
        self.assertEqual(column["common_values"], [{"value": "A", "count": 2}, {"value": "a", "count": 1}])

    def test_dynamic_storage_types_keep_numeric_range_and_text_frequencies_separate(self) -> None:
        self.connection.execute('CREATE TABLE "mixed" (value)')
        self.connection.executemany(
            'INSERT INTO "mixed" VALUES (?)',
            [(1,), (1.5,), ("2",), ("2",), (b"x",), (None,)],
        )

        column = profile_table(self.connection, "mixed")["columns"][0]

        self.assertEqual(column["observed_types"], ["integer", "real", "text", "blob"])
        self.assertEqual(column["null_count"], 1)
        self.assertEqual(column["unique_count"], 4)
        self.assertEqual((column["min_value"], column["max_value"]), (1, 1.5))
        self.assertEqual(column["common_values"], [{"value": "2", "count": 2}])


if __name__ == "__main__":
    unittest.main()
