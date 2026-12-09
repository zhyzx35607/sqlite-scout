"""单表快照比较的关键口径测试。"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.table_compare import TableCompareError, compare_table


class TableCompareTests(unittest.TestCase):
    def test_reports_row_and_field_differences_with_shared_column_scope(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            before, after = Path(directory) / "before.sqlite", Path(directory) / "after.sqlite"
            with sqlite3.connect(before) as db:
                db.executescript(
                    "CREATE TABLE items (id INTEGER, value TEXT, note TEXT, retired TEXT);"
                    "INSERT INTO items VALUES (1, '旧值', NULL, 'legacy'), (2, '删除', NULL, NULL), (3, '相同', NULL, NULL);"
                )
            with sqlite3.connect(after) as db:
                db.executescript(
                    "CREATE TABLE items (id INTEGER, value TEXT, note TEXT, added TEXT);"
                    "INSERT INTO items VALUES (1, '新值', '中文', 'x'), (3, '相同', NULL, NULL), (4, '新增', NULL, NULL);"
                )

            result = compare_table(before, after, "items", "id")

            self.assertEqual(result["common_columns"], ["id", "value", "note"])
            self.assertEqual(result["before_only_columns"], ["retired"])
            self.assertEqual(result["after_only_columns"], ["added"])
            self.assertEqual(result["counts"], {"新增": 1, "删除": 1, "修改": 1})
            changed = next(row for row in result["records"] if row["status"] == "修改")
            self.assertEqual(
                changed["changes"],
                [
                    {"column": "value", "before": "旧值", "after": "新值"},
                    {"column": "note", "before": None, "after": "中文"},
                ],
            )
            self.assertIsNone(changed["before"]["note"])

    def test_rejects_duplicate_and_null_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            before, after = Path(directory) / "before.sqlite", Path(directory) / "after.sqlite"
            for path, values in ((before, [(1,), (1,)]), (after, [(1,), (2,)])):
                with sqlite3.connect(path) as db:
                    db.execute("CREATE TABLE items (id INTEGER)")
                    db.executemany("INSERT INTO items VALUES (?)", values)
            with self.assertRaisesRegex(TableCompareError, "重复值"):
                compare_table(before, after, "items", "id")

            with sqlite3.connect(before) as db:
                db.execute("DELETE FROM items")
                db.execute("INSERT INTO items VALUES (NULL)")
            with self.assertRaisesRegex(TableCompareError, "NULL 或空值"):
                compare_table(before, after, "items", "id")

            with sqlite3.connect(before) as db:
                db.execute("UPDATE items SET id = ''")
            with self.assertRaisesRegex(TableCompareError, "NULL 或空值"):
                compare_table(before, after, "items", "id")

    def test_compares_tables_with_different_names(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            before, after = Path(directory) / "before.sqlite", Path(directory) / "after.sqlite"
            with sqlite3.connect(before) as db:
                db.executescript("CREATE TABLE old_items (id INTEGER, value TEXT); INSERT INTO old_items VALUES (1, '旧值');")
            with sqlite3.connect(after) as db:
                db.executescript("CREATE TABLE new_items (id INTEGER, value TEXT); INSERT INTO new_items VALUES (1, '新值');")

            result = compare_table(before, after, "old_items", "id", after_table="new_items")

            self.assertEqual(result["table"], "old_items")
            self.assertEqual(result["after_table"], "new_items")
            self.assertEqual(result["counts"], {"新增": 0, "删除": 0, "修改": 1})


if __name__ == "__main__":
    unittest.main()
