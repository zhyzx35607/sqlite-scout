"""重复值分析测试。"""

import sqlite3
import unittest

from sqlite_scout.duplicate_values import find_duplicate_records, find_duplicate_values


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


class DuplicateRecordsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")

    def tearDown(self) -> None:
        self.connection.close()

    def test_groups_multiple_fields_with_binary_null_and_complete_rows(self) -> None:
        self.connection.execute(
            "CREATE TABLE records ("
            "tenant TEXT NOT NULL, sequence INTEGER NOT NULL, "
            "category TEXT COLLATE NOCASE, region TEXT, payload TEXT, "
            "PRIMARY KEY (tenant, sequence))"
        )
        long_payload = "complete payload " * 100
        self.connection.executemany(
            "INSERT INTO records VALUES (?, ?, ?, ?, ?)",
            [
                ("north", 1, "Alpha", None, long_payload),
                ("north", 2, "Alpha", None, "second full row"),
                ("south", 1, "alpha", None, "case-distinct row"),
                ("south", 2, None, "west", "null key one"),
                ("east", 1, None, "west", "null key two"),
                ("east", 2, "Alpha", "east", "unique row"),
            ],
        )

        result = find_duplicate_records(self.connection, "records", ["CATEGORY", "region"])

        self.assertEqual(result["fields"], ["category", "region"])
        self.assertEqual(result["primary_key_columns"], ["tenant", "sequence"])
        self.assertEqual(result["duplicate_count"], 2)
        self.assertEqual(result["duplicate_row_count"], 4)
        groups = {tuple(item["key"].values()): item for item in result["duplicates"]}
        self.assertEqual(groups[(None, "west")]["count"], 2)
        self.assertEqual(groups[(None, "west")]["records"][0]["primary_key"], {
            "tenant": "east", "sequence": 1,
        })
        alpha_records = groups[("Alpha", None)]["records"]
        self.assertEqual([record["primary_key"] for record in alpha_records], [
            {"tenant": "north", "sequence": 1},
            {"tenant": "north", "sequence": 2},
        ])
        self.assertEqual(alpha_records[0]["row"]["payload"], long_payload)
        self.assertEqual(alpha_records[1]["row"]["payload"], "second full row")
        self.assertEqual(result["columns"], ["tenant", "sequence", "category", "region", "payload"])

    def test_nullable_declared_primary_key_is_not_used_for_rows_with_null_keys(self) -> None:
        self.connection.execute(
            "CREATE TABLE nullable_pk (left_key TEXT, right_key TEXT, duplicate TEXT, "
            "PRIMARY KEY (left_key, right_key))"
        )
        self.connection.executemany(
            "INSERT INTO nullable_pk VALUES (?, ?, ?)",
            [(None, "shared", "duplicate"), (None, "shared", "duplicate")],
        )

        result = find_duplicate_records(self.connection, "nullable_pk", ["duplicate"])

        records = result["duplicates"][0]["records"]
        self.assertEqual(result["primary_key_columns"], ["left_key", "right_key"])
        self.assertEqual([record["primary_key"] for record in records], [None, None])
        self.assertTrue(all("包含 NULL" in record["identification_note"] for record in records))

    def test_without_declared_primary_key_explains_unreliable_identification(self) -> None:
        self.connection.execute("CREATE TABLE no_pk (value TEXT, payload TEXT)")
        self.connection.executemany(
            "INSERT INTO no_pk VALUES (?, ?)", [("duplicate", "first"), ("duplicate", "second")]
        )

        result = find_duplicate_records(self.connection, "no_pk", ["value"])

        self.assertEqual(result["primary_key_columns"], [])
        self.assertEqual(result["duplicate_count"], 1)
        self.assertEqual([record["row"]["payload"] for record in result["duplicates"][0]["records"]], [
            "first", "second",
        ])
        self.assertTrue(all(record["primary_key"] is None for record in result["duplicates"][0]["records"]))
        self.assertTrue(all("未声明可靠显式主键" in record["identification_note"] for record in result["duplicates"][0]["records"]))

    def test_reports_empty_and_unique_tables_and_rejects_resolved_duplicate_fields(self) -> None:
        self.connection.execute("CREATE TABLE empty (value TEXT)")
        self.connection.execute("CREATE TABLE unique_rows (value TEXT, category TEXT)")
        self.connection.executemany("INSERT INTO unique_rows VALUES (?, ?)", [("a", "x"), ("b", "y")])

        empty = find_duplicate_records(self.connection, "empty", ["value"])
        unique = find_duplicate_records(self.connection, "unique_rows", ["value"])

        self.assertEqual(empty["message"], "表为空，未发现重复记录。")
        self.assertEqual(unique["message"], "未发现重复记录。")
        self.assertEqual(empty["duplicates"], [])
        with self.assertRaises(ValueError):
            find_duplicate_records(self.connection, "unique_rows", ["value", "VALUE"])


if __name__ == "__main__":
    unittest.main()
