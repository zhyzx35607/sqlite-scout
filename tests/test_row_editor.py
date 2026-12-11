import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.row_editor import parse_field_value, update_record


class RowEditorTests(unittest.TestCase):
    def test_parse_common_field_values(self):
        self.assertEqual(parse_field_value("TEXT:NULL", None), "NULL")
        self.assertIsNone(parse_field_value("NULL", "old"))
        self.assertEqual(parse_field_value("12", None, "INTEGER"), 12)
        self.assertEqual(parse_field_value("3.25", None, "REAL"), 3.25)
        self.assertIs(parse_field_value("BOOLEAN:false", 1, "INTEGER"), False)
        self.assertIs(parse_field_value("true", 0, "BOOLEAN"), True)
        self.assertIs(parse_field_value("0", 1, "BOOLEAN"), False)
        self.assertEqual(parse_field_value("BLOB:YQ==", b""), b"a")
        with self.assertRaisesRegex(ValueError, "布尔值"):
            parse_field_value("BOOLEAN:maybe", 1)


    def test_update_record_writes_one_real_row_and_returns_new_record(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "records.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute(
                    'CREATE TABLE "odd table" (id INTEGER PRIMARY KEY, name TEXT, count INTEGER, enabled INTEGER)'
                )
                connection.execute(
                    'INSERT INTO "odd table" VALUES (1, ?, 2, 1)', ("before",)
                )

            connection = sqlite3.connect(database)
            connection.row_factory = sqlite3.Row
            try:
                result = update_record(
                    connection,
                    "odd table",
                    {"id": 1},
                    {"name": "after", "count": 7, "enabled": False},
                )
                self.assertEqual(result.affected_rows, 1)
                self.assertEqual(result.record_key, {"id": 1})
                self.assertEqual(
                    dict(result.values),
                    {"id": 1, "name": "after", "count": 7, "enabled": 0},
                )
                connection.commit()
            finally:
                connection.close()

            with sqlite3.connect(database) as verifier:
                self.assertEqual(
                    verifier.execute(
                        'SELECT name, count, enabled FROM "odd table" WHERE id = 1'
                    ).fetchone(),
                    ("after", 7, 0),
                )


    def test_update_record_rejects_ambiguous_nullable_composite_primary_key(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE records (left_key TEXT, right_key TEXT, value TEXT, PRIMARY KEY (left_key, right_key))")
        connection.executemany(
            "INSERT INTO records VALUES (?, ?, ?)",
            [(None, "same", "first"), (None, "same", "second")],
        )
        with self.assertRaisesRegex(ValueError, "不能唯一"):
            update_record(
                connection,
                "records",
                {"left_key": None, "right_key": "same"},
                {"value": "changed"},
            )
        self.assertEqual(
            connection.execute("SELECT value FROM records ORDER BY rowid").fetchall(),
            [("first",), ("second",)],
        )
        connection.close()


if __name__ == "__main__":
    unittest.main()
