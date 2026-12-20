"""表数据差异的少量真实文件冒烟验证。"""

import csv
import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.table_data_diff import TableDataDiffError, compare_tables


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "examples" / "table_data_diff"


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def create_database(path: Path, definition: str, rows: list[tuple] = ()) -> None:
    with sqlite3.connect(path) as database:
        database.execute(definition)
        if rows:
            placeholders = ", ".join("?" for _ in rows[0])
            database.executemany(
                f"INSERT INTO records VALUES ({placeholders})",
                rows,
            )


class TableDataDiffTests(unittest.TestCase):
    def test_sample_diffs_include_null_changes_and_composite_keys(self) -> None:
        before, after = SAMPLES / "before.db", SAMPLES / "after.db"
        result = compare_tables(
            before, after, "订单", "订单", ["门店", "单号"],
            columns=["客户姓名", "状态", "备注"],
        )

        self.assertEqual(result["counts"], {"新增": 1, "删除": 1, "修改": 2, "未变化": 1})
        self.assertEqual(result["compare_columns"], ["客户姓名", "状态", "备注"])
        changed = [record for record in result["records"] if record["status"] == "修改"]
        null_change = next(record for record in changed if record["before"]["单号"] == 101)
        self.assertEqual(
            null_change["changes"],
            [{"column": "备注", "before": None, "after": "已补录发票"}],
        )
        self.assertTrue(any(change["column"] == "状态" for record in changed for change in record["changes"]))

    def test_cli_exports_sample_diffs_without_changing_databases(self) -> None:
        before, after = SAMPLES / "before.db", SAMPLES / "after.db"
        before_hash, after_hash = file_digest(before), file_digest(after)
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "差异.csv"
            environment = os.environ.copy()
            environment["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + environment.get("PYTHONPATH", "")
            completed = subprocess.run(
                [
                    sys.executable, "-m", "sqlite_scout", "table-data-diff",
                    str(before), str(after), "--before-table", "订单", "--after-table", "订单",
                    "--key", "门店,单号", "--column", "客户姓名", "--column", "状态",
                    "--column", "备注", "--csv", str(output),
                ],
                cwd=ROOT, env=environment, capture_output=True, text=True, check=True,
            )

            self.assertIn("新增 1", completed.stdout)
            self.assertIn("删除 1", completed.stdout)
            self.assertIn("修改 2", completed.stdout)
            with output.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertTrue(rows)
            self.assertEqual({row["差异类型"] for row in rows}, {"新增", "删除", "修改"})
            self.assertTrue(any(row["字段"] == "备注" and row["变化后"] == "已补录发票" for row in rows))

        self.assertEqual(file_digest(before), before_hash)
        self.assertEqual(file_digest(after), after_hash)

    def test_duplicate_composite_key_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before, after = Path(temporary_directory) / "before.db", Path(temporary_directory) / "after.db"
            for path, rows in ((before, [("甲", 1), ("甲", 1)]), (after, [("甲", 1)])):
                with sqlite3.connect(path) as database:
                    database.execute("CREATE TABLE 订单 (门店 TEXT, 单号 INTEGER, 状态 TEXT)")
                    database.executemany("INSERT INTO 订单 VALUES (?, ?, '待处理')", rows)

            with self.assertRaisesRegex(TableDataDiffError, "必须完整且按顺序"):
                compare_tables(before, after, "订单", "订单", ["门店", "单号"])

    def test_duplicate_explicit_key_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before, after = Path(temporary_directory) / "before.db", Path(temporary_directory) / "after.db"
            for path, rows in ((before, [("重复",), ("重复",)]), (after, [("唯一",)])):
                with sqlite3.connect(path) as database:
                    database.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, external_code TEXT)")
                    database.executemany("INSERT INTO records (external_code) VALUES (?)", rows)

            with self.assertRaisesRegex(TableDataDiffError, "重复的主键值|唯一对应|重新选择"):
                compare_tables(before, after, "records", "records", ["external_code"])

    def test_primary_key_is_selected_automatically_in_declared_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before, after = Path(temporary_directory) / "before.db", Path(temporary_directory) / "after.db"
            definition = (
                "CREATE TABLE records (store TEXT, number INTEGER, status TEXT, "
                "PRIMARY KEY (store, number))"
            )
            create_database(before, definition, [("甲店", 1, "待处理"), ("乙店", 2, "待处理")])
            create_database(after, definition, [("甲店", 1, "已完成"), ("丙店", 3, "待处理")])

            result = compare_tables(before, after, "records", "records")

        self.assertEqual(result["key_columns"], ["store", "number"])
        self.assertEqual(result["counts"], {"新增": 1, "删除": 1, "修改": 1, "未变化": 0})

    def test_explicit_non_primary_unique_key_reports_counts_and_sorted_records(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = (
                "CREATE TABLE records (id INTEGER PRIMARY KEY, external_code TEXT UNIQUE, value TEXT)"
            )
            create_database(
                before,
                definition,
                [(2, "b", "old"), (3, "a", "removed"), (4, "c", "same")],
            )
            create_database(
                after,
                definition,
                [(2, "b", "new"), (4, "c", "same"), (5, "d", "added")],
            )

            result = compare_tables(before, after, "records", "records", ["external_code"])

        self.assertEqual(result["key_columns"], ["external_code"])
        self.assertEqual(result["counts"], {"新增": 1, "删除": 1, "修改": 1, "未变化": 1})
        self.assertEqual(
            [(record["key"]["external_code"], record["status"]) for record in result["records"]],
            [("a", "删除"), ("b", "修改"), ("d", "新增")],
        )

    def test_reordered_rows_do_not_create_differences(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = "CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)"
            rows = [(1, "甲"), (2, "乙"), (3, "丙")]
            create_database(before, definition, rows)
            create_database(after, definition, list(reversed(rows)))

            result = compare_tables(before, after, "records", "records")

        self.assertEqual(result["counts"], {"新增": 0, "删除": 0, "修改": 0, "未变化": 3})
        self.assertEqual(result["records"], [])

    def test_explicit_composite_key_must_follow_declared_primary_key_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = (
                "CREATE TABLE records (store TEXT, number INTEGER, value TEXT, "
                "PRIMARY KEY (store, number))"
            )
            create_database(before, definition)
            create_database(after, definition)

            with self.assertRaisesRegex(TableDataDiffError, "必须完整且按顺序"):
                compare_tables(before, after, "records", "records", ["number", "store"])

    def test_blank_and_duplicate_explicit_keys_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = "CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)"
            create_database(before, definition)
            create_database(after, definition)

            for keys, message in (([""], "键不能为空"), (["id", "id"], "不能重复")):
                with self.subTest(keys=keys), self.assertRaisesRegex(TableDataDiffError, message):
                    compare_tables(before, after, "records", "records", keys)

    def test_null_value_in_explicit_unique_key_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = "CREATE TABLE records (id INTEGER PRIMARY KEY, external_code TEXT UNIQUE, value TEXT)"
            create_database(before, definition, [(1, None, "before")])
            create_database(after, definition, [(1, "code", "after")])

            with self.assertRaisesRegex(TableDataDiffError, "NULL 主键值|NULL.*键值"):
                compare_tables(before, after, "records", "records", ["external_code"])

    def test_blank_value_in_explicit_unique_key_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = "CREATE TABLE records (id INTEGER PRIMARY KEY, external_code TEXT UNIQUE, value TEXT)"
            create_database(before, definition, [(1, " ", "before")])
            create_database(after, definition, [(1, "code", "after")])

            with self.assertRaisesRegex(TableDataDiffError, "空或纯空白比较键值"):
                compare_tables(before, after, "records", "records", ["external_code"])

    def test_cli_csv_preserves_zero_null_and_empty_string_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            output = Path(temporary_directory) / "差异.csv"
            definition = "CREATE TABLE records (id INTEGER PRIMARY KEY, amount NUMERIC, note TEXT)"
            create_database(
                before,
                definition,
                [(1, 0, None), (2, None, ""), (3, None, None), (4, None, "")],
            )
            create_database(
                after,
                definition,
                [(1, None, None), (2, 0, ""), (3, None, ""), (4, None, None)],
            )
            result = compare_tables(before, after, "records", "records")
            changes = {
                record["key"]["id"]: record["changes"][0]
                for record in result["records"]
            }

            environment = os.environ.copy()
            environment["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + environment.get("PYTHONPATH", "")
            completed = subprocess.run(
                [
                    sys.executable, "-m", "sqlite_scout", "table-data-diff",
                    str(before), str(after), "--table", "records", "--csv", str(output),
                ],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=True,
            )

            with output.open(encoding="utf-8-sig", newline="") as handle:
                csv_rows = list(csv.DictReader(handle))

        self.assertEqual(result["counts"], {"新增": 0, "删除": 0, "修改": 4, "未变化": 0})
        self.assertEqual(changes[1], {"column": "amount", "before": 0, "after": None})
        self.assertEqual(changes[2], {"column": "amount", "before": None, "after": 0})
        self.assertEqual(changes[3], {"column": "note", "before": None, "after": ""})
        self.assertEqual(changes[4], {"column": "note", "before": "", "after": None})
        self.assertIn("新增 0，删除 0，修改 4", completed.stdout)
        self.assertEqual(
            {
                (row["字段"], row["变化前"], row["变化后"])
                for row in csv_rows
            },
            {
                ("amount", "0", "（SQL NULL）"),
                ("amount", "（SQL NULL）", "0"),
                ("note", "（SQL NULL）", ""),
                ("note", "", "（SQL NULL）"),
            },
        )

    def test_cli_markdown_shows_changes_null_empty_text_and_consistent_data(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            markdown = Path(temporary_directory) / "差异.md"
            same_markdown = Path(temporary_directory) / "一致.md"
            definition = "CREATE TABLE records (id INTEGER PRIMARY KEY, note TEXT)"
            create_database(
                before,
                definition,
                [(1, None), (2, ""), (3, "旧值"), (4, "已删除")],
            )
            create_database(
                after,
                definition,
                [(1, ""), (2, None), (3, "新值"), (5, "已新增")],
            )
            environment = os.environ.copy()
            environment["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + environment.get("PYTHONPATH", "")

            subprocess.run(
                [
                    sys.executable, "-m", "sqlite_scout", "table-data-diff",
                    str(before), str(after), "--before-table", "records", "--after-table", "records",
                    "--markdown", str(markdown),
                ],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=True,
            )
            report = markdown.read_text(encoding="utf-8")
            self.assertIn("新增", report)
            self.assertIn("删除", report)
            self.assertIn("修改", report)
            self.assertIn("（SQL NULL）", report)
            self.assertIn("（空字符串）", report)
            self.assertIn("旧值", report)
            self.assertIn("新值", report)

            subprocess.run(
                [
                    sys.executable, "-m", "sqlite_scout", "table-data-diff",
                    str(after), str(after), "--before-table", "records", "--after-table", "records",
                    "--markdown", str(same_markdown),
                ],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("数据一致", same_markdown.read_text(encoding="utf-8"))

    def test_comparison_rejects_missing_or_incompatible_primary_keys_and_columns(self) -> None:
        cases = [
            (
                "missing primary key",
                "CREATE TABLE records (id INTEGER, value TEXT)",
                "CREATE TABLE records (id INTEGER, value TEXT)",
                "未声明主键",
            ),
            (
                "different primary key columns",
                "CREATE TABLE records (id INTEGER PRIMARY KEY, code TEXT, value TEXT)",
                "CREATE TABLE records (id INTEGER, code TEXT PRIMARY KEY, value TEXT)",
                "主键字段",
            ),
            (
                "different composite primary key order",
                "CREATE TABLE records (store TEXT, number INTEGER, value TEXT, PRIMARY KEY (store, number))",
                "CREATE TABLE records (store TEXT, number INTEGER, value TEXT, PRIMARY KEY (number, store))",
                "顺序",
            ),
            (
                "incompatible primary key definition",
                "CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)",
                "CREATE TABLE records (id TEXT PRIMARY KEY, value TEXT)",
                "类型亲和性不兼容",
            ),
            (
                "different column sets",
                "CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)",
                "CREATE TABLE records (id INTEGER PRIMARY KEY, note TEXT)",
                "字段集合不一致",
            ),
            (
                "incompatible non-key column definition",
                "CREATE TABLE records (id INTEGER PRIMARY KEY, value INTEGER)",
                "CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)",
                "类型亲和性不兼容",
            ),
        ]

        for name, before_definition, after_definition, message in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as temporary_directory:
                before = Path(temporary_directory) / "before.db"
                after = Path(temporary_directory) / "after.db"
                create_database(before, before_definition)
                create_database(after, after_definition)

                with self.assertRaisesRegex(TableDataDiffError, message):
                    compare_tables(before, after, "records", "records")


if __name__ == "__main__":
    unittest.main()
