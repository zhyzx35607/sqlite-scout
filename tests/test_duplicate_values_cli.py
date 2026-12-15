"""重复值 CLI 输出和导出测试。"""

import contextlib
import csv
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.cli import main


class DuplicateValuesCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.database = self.root / "duplicates.sqlite"
        with sqlite3.connect(self.database) as connection:
            connection.execute('CREATE TABLE "数据 表" ("编号" INTEGER, "值 ""列" TEXT COLLATE NOCASE)')
            connection.executemany(
                'INSERT INTO "数据 表" VALUES (?, ?)',
                [(1, "A"), (2, "A"), (3, "a"), (4, None), (5, None)],
            )
            connection.execute('CREATE TABLE "unique_values" (value TEXT)')
            connection.executemany(
                'INSERT INTO "unique_values" VALUES (?)', [("one",), ("two",)]
            )
            connection.execute('CREATE TABLE "empty_values" (value TEXT)')

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_alias_and_field_option_handle_special_identifiers(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main([
                "duplicates", str(self.database), "--table", "数据 表",
                "--field", '值 "列', "--sample-limit", "1",
            ])

        self.assertEqual(status, 0)
        self.assertIn("表：数据 表，字段：值 \"列", output.getvalue())
        self.assertIn("出现次数", output.getvalue())
        self.assertIn("2", output.getvalue())

    def test_csv_contains_json_samples_and_database_remains_unchanged(self) -> None:
        csv_path = self.root / "duplicates.csv"
        original_database = self.database.read_bytes()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main([
                "duplicate-values", str(self.database), "--table", "数据 表",
                "--column", '值 "列', "--sample-limit", "1", "--csv", str(csv_path),
            ])

        self.assertEqual(status, 0)
        self.assertIn("已导出重复值 CSV", output.getvalue())
        self.assertEqual(self.database.read_bytes(), original_database)
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([row["出现次数"] for row in rows], ["2", "2"])
        self.assertEqual([row["重复值"] for row in rows], ["NULL", "A"])
        self.assertEqual(json.loads(rows[0]["记录样例"]), [{"编号": 4, '值 "列': None}])
        self.assertEqual(json.loads(rows[1]["记录样例"]), [{"编号": 1, '值 "列': "A"}])

    def test_empty_and_unique_tables_report_no_duplicates(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            empty_status = main([
                "duplicate_values", str(self.database), "--table", "empty_values", "--column", "value",
            ])
            unique_status = main([
                "duplicate", str(self.database), "--table", "unique_values", "--column", "value",
            ])

        self.assertEqual(empty_status, 0)
        self.assertEqual(unique_status, 0)
        self.assertIn("表为空，没有重复值。", output.getvalue())
        self.assertIn("没有重复值。", output.getvalue())

    def test_csv_cannot_overwrite_source_database(self) -> None:
        original_database = self.database.read_bytes()
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            status = main([
                "duplicate-values", str(self.database), "--table", "数据 表",
                "--column", '值 "列', "--csv", str(self.database),
            ])

        self.assertEqual(status, 2)
        self.assertIn("不能覆盖源数据库", error.getvalue())
        self.assertEqual(self.database.read_bytes(), original_database)


if __name__ == "__main__":
    unittest.main()
