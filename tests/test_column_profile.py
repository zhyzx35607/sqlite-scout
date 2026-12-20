"""字段分析公共 API 的 SQLite 边界测试。"""

import sqlite3
import unittest

from sqlite_scout.data_profile import profile_columns


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


class ColumnProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")

    def tearDown(self) -> None:
        self.connection.close()

    def test_mixed_storage_types_and_binary_values_have_stable_ties(self) -> None:
        self.connection.execute('CREATE TABLE "mixed" (value COLLATE NOCASE)')
        tied_values = ["a", "A", "0", "", 0.0, 0, b"0"]
        self.connection.executemany(
            'INSERT INTO "mixed" VALUES (?)',
            [(value,) for value in tied_values] * 2 + [("popular",)] * 3 + [(None,)],
        )
        self.connection.commit()

        result = profile_columns(self.connection, "mixed", top=20)

        self.assertEqual(result["row_count"], 18)
        column = result["columns"][0]
        self.assertEqual(column["null_count"], 1)
        self.assertEqual(column["non_null_count"], 17)
        self.assertEqual(column["unique_count"], 8)
        self.assertEqual(column["null_ratio"], 1 / 18)
        expected_values = [
            {"value": "popular", "count": 3, "storage_type": "text"},
            {"value": b"0", "count": 2, "storage_type": "blob"},
            {"value": 0, "count": 2, "storage_type": "integer"},
            {"value": 0.0, "count": 2, "storage_type": "real"},
            {"value": "", "count": 2, "storage_type": "text"},
            {"value": "0", "count": 2, "storage_type": "text"},
            {"value": "A", "count": 2, "storage_type": "text"},
            {"value": "a", "count": 2, "storage_type": "text"},
        ]
        self.assertEqual(column["common_values"], expected_values)
        limited = profile_columns(self.connection, "mixed", top=4)
        self.assertEqual(limited["columns"][0]["common_values"], expected_values[:4])
        self.assertFalse(self.connection.in_transaction)

    def test_default_top_ten_is_deterministic_and_reports_occurrence_counts(self) -> None:
        self.connection.execute('CREATE TABLE "ranked" (value TEXT)')
        values = [""] * 2 + [f"value-{index:02d}" for index in range(12) for _ in range(2)] + [None]
        self.connection.executemany('INSERT INTO "ranked" VALUES (?)', [(value,) for value in values])
        self.connection.commit()

        result = profile_columns(self.connection, "ranked")

        self.assertEqual(result["row_count"], 27)
        column = result["columns"][0]
        self.assertEqual(column["null_count"], 1)
        self.assertEqual(column["non_null_count"], 26)
        self.assertEqual(column["unique_count"], 13)
        self.assertEqual(
            column["common_values"],
            [{"value": value, "count": 2, "storage_type": "text"}
             for value in [""] + [f"value-{index:02d}" for index in range(9)]],
        )

    def test_empty_table_has_zero_counts_and_no_common_values(self) -> None:
        self.connection.execute('CREATE TABLE "empty" (value TEXT, other INTEGER)')

        result = profile_columns(self.connection, "empty")

        self.assertEqual(result["row_count"], 0)
        self.assertEqual(
            result["columns"],
            [
                {
                    "name": "value",
                    "null_count": 0,
                    "null_ratio": 0.0,
                    "non_null_count": 0,
                    "unique_count": 0,
                    "common_values": [],
                },
                {
                    "name": "other",
                    "null_count": 0,
                    "null_ratio": 0.0,
                    "non_null_count": 0,
                    "unique_count": 0,
                    "common_values": [],
                },
            ],
        )
        self.assertFalse(self.connection.in_transaction)

    def test_quoted_identifiers_and_case_insensitive_selection_preserve_order(self) -> None:
        table = 'order "lines'
        amount_column = 'Unit "Price'
        self.connection.execute(
            f"CREATE TABLE {quote_identifier(table)} "
            f"({quote_identifier(amount_column)} INTEGER, MixedCase TEXT)"
        )
        self.connection.execute(
            f"INSERT INTO {quote_identifier(table)} VALUES (?, ?)",
            (7, "note"),
        )
        self.connection.commit()

        result = profile_columns(
            self.connection, table.upper(), columns=("mixedcase", 'UNIT "PRICE')
        )

        self.assertEqual(result["row_count"], 1)
        self.assertEqual(
            [column["name"] for column in result["columns"]],
            ["MixedCase", amount_column],
        )
        self.assertEqual(
            [column["common_values"] for column in result["columns"]],
            [
                [{"value": "note", "count": 1, "storage_type": "text"}],
                [{"value": 7, "count": 1, "storage_type": "integer"}],
            ],
        )
        self.assertFalse(self.connection.in_transaction)

    def test_success_preserves_caller_transaction_and_uncommitted_rows(self) -> None:
        self.connection.execute('CREATE TABLE "pending" (value TEXT)')
        self.connection.execute("BEGIN")
        self.connection.execute('INSERT INTO "pending" VALUES (?)', ("uncommitted",))

        result = profile_columns(self.connection, "pending")

        self.assertTrue(self.connection.in_transaction)
        self.assertEqual(result["row_count"], 1)
        self.assertEqual(
            result["columns"][0]["common_values"],
            [{"value": "uncommitted", "count": 1, "storage_type": "text"}],
        )
        self.assertEqual(self.connection.execute('SELECT value FROM "pending"').fetchall(), [("uncommitted",)])
        self.connection.rollback()
        self.assertEqual(self.connection.execute('SELECT COUNT(*) FROM "pending"').fetchone()[0], 0)

    def test_autocommit_connections_close_profile_transactions_on_success_and_error(self) -> None:
        for columns in (None, ["missing"]):
            with self.subTest(columns=columns):
                connection = sqlite3.connect(":memory:", autocommit=True)
                self.addCleanup(connection.close)
                connection.execute('CREATE TABLE "values_table" (value TEXT)')
                connection.execute('INSERT INTO "values_table" VALUES (?)', ("kept",))
                self.assertFalse(connection.in_transaction)

                if columns is None:
                    result = profile_columns(connection, "values_table")
                    self.assertEqual(result["row_count"], 1)
                else:
                    with self.assertRaisesRegex(KeyError, "找不到字段：missing"):
                        profile_columns(connection, "values_table", columns=columns)

                self.assertFalse(connection.in_transaction)
                self.assertEqual(
                    connection.execute('SELECT value FROM "values_table"').fetchall(),
                    [("kept",)],
                )

    def test_main_table_takes_precedence_over_same_named_temp_table(self) -> None:
        self.connection.execute('CREATE TABLE main."shadowed" (value TEXT, main_only INTEGER)')
        self.connection.execute('CREATE TEMP TABLE "shadowed" (value TEXT, temp_only TEXT)')
        self.connection.executemany(
            'INSERT INTO main."shadowed" VALUES (?, ?)',
            [("main", 10), (None, 20)],
        )
        self.connection.executemany(
            'INSERT INTO temp."shadowed" VALUES (?, ?)',
            [("temp", "hidden")] * 3,
        )
        self.connection.commit()

        result = profile_columns(self.connection, "shadowed")

        self.assertEqual(
            result,
            {
                "table": "shadowed",
                "row_count": 2,
                "columns": [
                    {
                        "name": "value",
                        "null_count": 1,
                        "null_ratio": 0.5,
                        "non_null_count": 1,
                        "unique_count": 1,
                        "common_values": [
                            {"value": "main", "count": 1, "storage_type": "text"},
                        ],
                    },
                    {
                        "name": "main_only",
                        "null_count": 0,
                        "null_ratio": 0.0,
                        "non_null_count": 2,
                        "unique_count": 2,
                        "common_values": [
                            {"value": 10, "count": 1, "storage_type": "integer"},
                            {"value": 20, "count": 1, "storage_type": "integer"},
                        ],
                    },
                ],
            },
        )
        self.assertFalse(self.connection.in_transaction)

    def test_errors_preserve_caller_transaction_and_uncommitted_rows(self) -> None:
        self.connection.execute('CREATE TABLE "pending" (value TEXT)')
        self.connection.execute("BEGIN")
        self.connection.execute('INSERT INTO "pending" VALUES (?)', ("uncommitted",))

        with self.assertRaisesRegex(KeyError, "找不到字段：missing"):
            profile_columns(self.connection, "pending", columns=["missing"])

        self.assertTrue(self.connection.in_transaction)
        self.assertEqual(self.connection.execute('SELECT value FROM "pending"').fetchall(), [("uncommitted",)])

        def deny_value_reads(
            action: int,
            table_name: str | None,
            column_name: str | None,
            _database_name: str | None,
            _trigger_name: str | None,
        ) -> int:
            if action == sqlite3.SQLITE_READ and table_name == "pending" and column_name == "value":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.connection.set_authorizer(deny_value_reads)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                profile_columns(self.connection, "pending")
        finally:
            self.connection.set_authorizer(None)

        self.assertTrue(self.connection.in_transaction)
        self.assertEqual(self.connection.execute('SELECT value FROM "pending"').fetchall(), [("uncommitted",)])
        self.connection.rollback()
        self.assertEqual(self.connection.execute('SELECT COUNT(*) FROM "pending"').fetchone()[0], 0)

    def test_invalid_top_is_rejected_without_starting_transaction(self) -> None:
        self.connection.execute('CREATE TABLE "values_table" (value)')

        for top in (0, -1, True, False, 1.0, "1", None):
            with self.subTest(top=top):
                with self.assertRaisesRegex(ValueError, "top 必须是正整数"):
                    profile_columns(self.connection, "values_table", top=top)
                self.assertFalse(self.connection.in_transaction)

    def test_missing_fields_fail_without_leaving_transaction_open(self) -> None:
        self.connection.execute('CREATE TABLE "values_table" (value)')

        for columns in (["missing"], ["value", "missing"], [None], [1]):
            with self.subTest(columns=columns):
                with self.assertRaisesRegex(KeyError, "找不到字段"):
                    profile_columns(self.connection, "values_table", columns=columns)
                self.assertFalse(self.connection.in_transaction)
                self.assertEqual(
                    self.connection.execute('SELECT COUNT(*) FROM "values_table"').fetchone()[0],
                    0,
                )


if __name__ == "__main__":
    unittest.main()
