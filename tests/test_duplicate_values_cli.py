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
            connection.execute(
                'CREATE TABLE "record rows" '
                '(id INTEGER PRIMARY KEY, category TEXT COLLATE NOCASE, region TEXT, payload TEXT)'
            )
            connection.executemany(
                'INSERT INTO "record rows" VALUES (?, ?, ?, ?)',
                [
                    (1, "A", None, "complete " * 80),
                    (2, "A", None, "second complete row"),
                    (3, "a", None, "case-distinct row"),
                    (4, None, "west", "null key one"),
                    (5, None, "west", "null key two"),
                ],
            )
            connection.execute('CREATE TABLE "records without key" (category TEXT, payload TEXT)')
            connection.executemany(
                'INSERT INTO "records without key" VALUES (?, ?)',
                [("same", "first"), ("same", "second")],
            )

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

    def test_duplicate_records_accepts_mixed_field_aliases_and_exports_complete_rows_read_only(self) -> None:
        csv_path = self.root / "records.csv"
        original_database = self.database.read_bytes()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main([
                "duplicate-records", str(self.database), "--table", "record rows",
                "--field", "category", "--column", "region", "--csv", str(csv_path),
            ])

        self.assertEqual(status, 0)
        self.assertIn("共发现 2 个重复组，涉及 4 条原始记录。", output.getvalue())
        self.assertIn("分组字段：category、region", output.getvalue())
        self.assertIn("非空声明主键字段 id", output.getvalue())
        self.assertIn("已导出重复记录 CSV", output.getvalue())
        self.assertIn("组内第 1 条", output.getvalue())
        self.assertIn('原始行：{"id": 1, "category": "A", "region": null, "payload": "complete ', output.getvalue())
        self.assertIn("complete " * 80, output.getvalue())
        self.assertEqual(self.database.read_bytes(), original_database)
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([row["出现次数"] for row in rows], ["2", "2"])
        null_group = next(row for row in rows if json.loads(row["重复键"])["category"] is None)
        self.assertEqual(json.loads(null_group["重复键"]), {"category": None, "region": "west"})
        records = json.loads(null_group["完整组内原始行"])
        self.assertEqual([record["主键"] for record in records], [{"id": 4}, {"id": 5}])
        first_group = next(row for row in rows if json.loads(row["重复键"])["category"] == "A")
        self.assertEqual(len(json.loads(first_group["完整组内原始行"])[0]["原始行"]["payload"]), len("complete " * 80))

    def test_duplicate_records_alias_explains_missing_primary_key_and_handles_null(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main([
                "duplicate-record", str(self.database), "--table", "records without key",
                "--column", "category",
            ])

        self.assertEqual(status, 0)
        self.assertIn("未声明可靠显式主键", output.getvalue())
        self.assertIn("无法保证唯一定位", output.getvalue())
        self.assertIn("定位说明", output.getvalue())
        self.assertIn("不会生成替代 ID", output.getvalue())

    def test_duplicate_records_csv_cannot_overwrite_source_database(self) -> None:
        original_database = self.database.read_bytes()
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            status = main([
                "duplicate-records", str(self.database), "--table", "record rows",
                "--field", "category", "--output", str(self.database),
            ])

        self.assertEqual(status, 2)
        self.assertIn("不能覆盖源数据库", error.getvalue())
        self.assertEqual(self.database.read_bytes(), original_database)


if __name__ == "__main__":
    unittest.main()
