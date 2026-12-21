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
SAMPLES = ROOT / "examples" / "table_diff"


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


def run_diff_data(before: Path, after: Path, *options: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + environment.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "sqlite_scout", "diff-data", str(before), str(after), *options],
        cwd=ROOT, env=environment, capture_output=True, encoding="utf-8", timeout=30,
    )


class TableDataDiffTests(unittest.TestCase):
    def test_sample_diffs_include_null_changes_and_composite_keys(self) -> None:
        before, after = SAMPLES / "before.db", SAMPLES / "after.db"
        result = compare_tables(
            before, after, "订单", "订单", ["门店", "单号"],
            columns=["客户姓名", "状态", "备注", "库存"],
        )

        self.assertEqual(result["counts"], {"新增": 1, "删除": 1, "修改": 2})
        self.assertEqual(result["compare_columns"], ["客户姓名", "状态", "备注", "库存"])
        changed = [record for record in result["records"] if record["status"] == "修改"]
        null_change = next(record for record in changed if record["before"]["单号"] == 101)
        self.assertEqual(
            null_change["changes"],
            [
                {"column": "备注", "before": None, "after": "已补录发票"},
                {"column": "库存", "before": 0, "after": 1},
            ],
        )
        self.assertTrue(any(change["column"] == "状态" for record in changed for change in record["changes"]))
        deleted = next(record for record in result["records"] if record["status"] == "删除")
        empty_note_change = next(
            change for change in deleted["changes"] if change["column"] == "备注"
        )
        self.assertEqual(empty_note_change, {"column": "备注", "before": "", "after": None})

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
                    "--column", "备注", "--column", "库存", "--csv", str(output),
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
            self.assertTrue(
                any(
                    row["字段"] == "库存" and row["变化前"] == "0" and row["变化后"] == "1"
                    for row in rows
                )
            )
            self.assertTrue(
                any(
                    row["差异类型"] == "删除"
                    and row["字段"] == "备注"
                    and row["变化前"] == ""
                    and row["变化后"] == "（该行不存在）"
                    for row in rows
                )
            )

        self.assertEqual(file_digest(before), before_hash)
        self.assertEqual(file_digest(after), after_hash)

    def test_cli_diff_data_selects_primary_key_and_limits_exported_records(self) -> None:
        before, after = SAMPLES / "before.db", SAMPLES / "after.db"
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "差异.csv"
            completed = run_diff_data(before, after, "--table", "订单", "--limit", "2", "--csv", str(output))

            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("比较键：门店, 单号", completed.stdout)
            self.assertIn("记录总数：变化前 4，变化后 4", completed.stdout)
            self.assertIn("差异总数：新增 1，删除 1，修改 2", completed.stdout)
            self.assertIn("明细已截断，仅显示前 2 条", completed.stdout)
            shown_keys = [
                line.split("比较键 ", 1)[1]
                for line in completed.stdout.splitlines()
                if line.startswith("【")
            ]
            self.assertEqual(len(shown_keys), 2)

            with output.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual({row["比较键"] for row in rows}, set(shown_keys))
            self.assertGreater(len(rows), len(shown_keys))

    def test_cli_diff_data_zero_limit_preserves_summary(self) -> None:
        completed = run_diff_data(
            SAMPLES / "before.db", SAMPLES / "after.db", "--table", "订单", "--limit", "0",
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("差异总数：新增 1，删除 1，修改 2", completed.stdout)
        self.assertIn("明细已截断，仅显示前 0 条", completed.stdout)
        self.assertNotIn("】比较键", completed.stdout)

    def test_cli_diff_data_negative_limit_is_rejected(self) -> None:
        completed = run_diff_data(
            SAMPLES / "before.db", SAMPLES / "after.db", "--table", "订单", "--limit", "-1",
        )

        self.assertEqual(completed.returncode, 2, completed.stdout + completed.stderr)
        self.assertIn("--limit", completed.stderr)
        self.assertIn("非负整数", completed.stderr)

    def test_cli_diff_data_rejects_missing_table_and_invalid_keys(self) -> None:
        definition = "CREATE TABLE records (store TEXT, number INTEGER, value TEXT)"
        cases = (
            ("missing", "CREATE TABLE other (id INTEGER PRIMARY KEY)", [], "变化后数据库中找不到表「records」"),
            ("duplicate", definition, [("甲", 1, "第一行"), ("甲", 1, "第二行")],
             "变化后表「records」存在重复的比较键值（store='甲'、number=1）"),
            ("null", definition, [("甲", None, "空键")],
             "变化后表「records」的比较键存在 NULL 值（store='甲'、number=NULL）"),
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            before = directory / "before.db"
            create_database(before, definition, [("甲", 1, "旧值")])
            for name, after_definition, rows, message in cases:
                with self.subTest(case=name):
                    after = directory / f"{name}.db"
                    create_database(after, after_definition, rows)
                    completed = run_diff_data(
                        before, after, "--table", "records", "--key", "store,number",
                    )

                    self.assertEqual(completed.returncode, 2, completed.stdout + completed.stderr)
                    self.assertIn(message, completed.stderr)

    def test_duplicate_composite_key_is_rejected(self) -> None:
        for duplicate_side in ("变化前", "变化后"):
            with self.subTest(side=duplicate_side), tempfile.TemporaryDirectory() as temporary_directory:
                before = Path(temporary_directory) / "before.db"
                after = Path(temporary_directory) / "after.db"
                for side, path in (("变化前", before), ("变化后", after)):
                    rows = [("甲", 1)] * (2 if side == duplicate_side else 1)
                    with sqlite3.connect(path) as database:
                        database.execute("CREATE TABLE 订单 (门店 TEXT, 单号 INTEGER, 状态 TEXT)")
                        database.executemany("INSERT INTO 订单 VALUES (?, ?, '待处理')", rows)
                original_hashes = (file_digest(before), file_digest(after))

                with self.assertRaises(TableDataDiffError) as raised:
                    compare_tables(before, after, "订单", "订单", ["门店", "单号"])

                message = str(raised.exception)
                self.assertIn(f"{duplicate_side}表「订单」", message)
                self.assertIn("重复的比较键值", message)
                self.assertIn("门店='甲'", message)
                self.assertIn("单号=1", message)
                self.assertEqual((file_digest(before), file_digest(after)), original_hashes)

    def test_integer_and_real_keys_are_not_paired(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = "CREATE TABLE records (key BLOB, value TEXT)"
            create_database(before, definition, [(1, "before")])
            create_database(after, definition, [(1.0, "after")])

            result = compare_tables(before, after, "records", "records", keys=["key"])

        self.assertEqual(result["counts"], {"新增": 1, "删除": 1, "修改": 0})
        self.assertEqual(
            {(record["status"], type(record["key"]["key"])) for record in result["records"]},
            {("新增", float), ("删除", int)},
        )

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
        self.assertEqual(result["counts"], {"新增": 1, "删除": 1, "修改": 1})

    def test_counts_keep_both_side_row_totals_when_sizes_differ(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = "CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)"
            create_database(before, definition, [(1, "保持"), (2, "修改前"), (3, "删除"), (4, "保持")])
            create_database(after, definition, [(1, "保持"), (2, "修改后"), (4, "保持"), (5, "新增"), (6, "新增")])

            result = compare_tables(before, after, "records", "records")

        self.assertEqual(result["before_count"], 4)
        self.assertEqual(result["after_count"], 5)
        self.assertEqual(result["counts"], {"新增": 2, "删除": 1, "修改": 1})
        self.assertEqual(len(result["records"]), 4)

    def test_reordered_rows_do_not_create_differences(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = "CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)"
            rows = [(1, "甲"), (2, "乙"), (3, "丙")]
            create_database(before, definition, rows)
            create_database(after, definition, list(reversed(rows)))

            result = compare_tables(before, after, "records", "records")

        self.assertEqual(result["counts"], {"新增": 0, "删除": 0, "修改": 0})
        self.assertEqual(result["records"], [])
        self.assertEqual(result["before_count"], 3)
        self.assertEqual(result["after_count"], 3)

    def test_explicit_composite_key_can_reorder_declared_primary_key(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = (
                "CREATE TABLE records (store TEXT, number INTEGER, value TEXT, "
                "PRIMARY KEY (store, number))"
            )
            create_database(before, definition, [("甲店", 1, "旧值")])
            create_database(after, definition, [("甲店", 1, "新值")])

            result = compare_tables(before, after, "records", "records", ["number", "store"])

        self.assertEqual(result["key_columns"], ["number", "store"])
        self.assertEqual(result["records"][0]["key"], {"number": 1, "store": "甲店"})
        self.assertEqual(result["counts"], {"新增": 0, "删除": 0, "修改": 1})

    def test_explicit_single_key_does_not_require_matching_declared_primary_keys(self) -> None:
        definitions = (
            "CREATE TABLE records (code TEXT, value TEXT)",
            "CREATE TABLE records (code TEXT PRIMARY KEY, value TEXT)",
            "CREATE TABLE records (code TEXT, value TEXT PRIMARY KEY)",
        )
        for before_definition in definitions:
            for after_definition in definitions:
                with self.subTest(before=before_definition, after=after_definition):
                    with tempfile.TemporaryDirectory() as temporary_directory:
                        before = Path(temporary_directory) / "before.db"
                        after = Path(temporary_directory) / "after.db"
                        create_database(before, before_definition, [("甲", "旧值"), ("乙", "删除")])
                        create_database(after, after_definition, [("甲", "新值"), ("丙", "新增")])
                        original_hashes = (file_digest(before), file_digest(after))

                        result = compare_tables(before, after, "records", "records", "code")

                        self.assertEqual(result["key_columns"], ["code"])
                        self.assertEqual(result["compare_columns"], ["value"])
                        self.assertEqual(result["counts"], {"新增": 1, "删除": 1, "修改": 1})
                        self.assertEqual(result["before_count"], 2)
                        self.assertEqual(result["after_count"], 2)
                        self.assertEqual((file_digest(before), file_digest(after)), original_hashes)

    def test_explicit_non_primary_key_compares_changes_to_primary_key_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = "CREATE TABLE records (id INTEGER PRIMARY KEY, code TEXT, value TEXT)"
            create_database(before, definition, [(1, "甲", "旧值")])
            create_database(after, definition, [(2, "甲", "新值")])

            result = compare_tables(before, after, "records", "records", ["code"])

        self.assertEqual(result["compare_columns"], ["id", "value"])
        self.assertEqual(result["counts"], {"新增": 0, "删除": 0, "修改": 1})
        self.assertEqual(
            result["records"][0]["changes"],
            [
                {"column": "id", "before": 1, "after": 2},
                {"column": "value", "before": "旧值", "after": "新值"},
            ],
        )

    def test_explicit_composite_key_works_without_declared_primary_key(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = "CREATE TABLE records (store TEXT, number INTEGER, value TEXT)"
            create_database(before, definition, [("甲", 1, "旧值"), ("甲", 2, "删除"), ("乙", 1, None)])
            create_database(after, definition, [("乙", 1, None), ("甲", 1, "新值"), ("乙", 2, "新增")])

            result = compare_tables(before, after, "records", "records", ["store", "number"])

        self.assertEqual(result["key_columns"], ["store", "number"])
        self.assertEqual(result["counts"], {"新增": 1, "删除": 1, "修改": 1})

    def test_explicit_key_can_use_unique_subset_of_composite_primary_key(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            before = Path(temporary_directory) / "before.db"
            after = Path(temporary_directory) / "after.db"
            definition = (
                "CREATE TABLE records (store TEXT, number INTEGER, value TEXT, "
                "PRIMARY KEY (store, number))"
            )
            create_database(before, definition, [("甲", 1, "值")])
            create_database(after, definition, [("甲", 2, "值")])

            result = compare_tables(before, after, "records", "records", ["store"])

        self.assertEqual(result["key_columns"], ["store"])
        self.assertEqual(result["records"][0]["changes"], [{"column": "number", "before": 1, "after": 2}])

    def test_missing_explicit_key_columns_identify_side_and_table(self) -> None:
        for missing_side in ("变化前", "变化后", "两侧"):
            with self.subTest(side=missing_side), tempfile.TemporaryDirectory() as temporary_directory:
                before = Path(temporary_directory) / "before.db"
                after = Path(temporary_directory) / "after.db"
                for side, path in (("变化前", before), ("变化后", after)):
                    column = "other" if missing_side in (side, "两侧") else "code"
                    create_database(path, f"CREATE TABLE records ({column} TEXT, value TEXT)")

                with self.assertRaises(TableDataDiffError) as raised:
                    compare_tables(before, after, "records", "records", ["code"])

                message = str(raised.exception)
                for side in ("变化前", "变化后"):
                    expected = f"{side}表「records」缺少比较键字段：code"
                    if missing_side in (side, "两侧"):
                        self.assertIn(expected, message)
                    else:
                        self.assertNotIn(expected, message)
                self.assertIn("--key", message)

    def test_null_keys_identify_side_field_and_value(self) -> None:
        for null_side in ("变化前", "变化后"):
            for keys in (None, ["store", "number"]):
                with self.subTest(side=null_side, keys=keys):
                    with tempfile.TemporaryDirectory() as temporary_directory:
                        before = Path(temporary_directory) / "before.db"
                        after = Path(temporary_directory) / "after.db"
                        definition = (
                            "CREATE TABLE records (store TEXT, number INTEGER, value TEXT, "
                            "PRIMARY KEY (store, number))"
                        )
                        for side, path in (("变化前", before), ("变化后", after)):
                            number = None if side == null_side else 1
                            create_database(path, definition, [("甲店", number, "值")])

                        with self.assertRaises(TableDataDiffError) as raised:
                            compare_tables(before, after, "records", "records", keys)

                        message = str(raised.exception)
                        self.assertIn(f"{null_side}表「records」", message)
                        self.assertIn("NULL", message)
                        self.assertIn("store='甲店'", message)
                        self.assertIn("number=NULL", message)

    def test_empty_string_key_is_allowed(self) -> None:
        for keys in (None, ["code"]):
            with self.subTest(keys=keys), tempfile.TemporaryDirectory() as temporary_directory:
                before = Path(temporary_directory) / "before.db"
                after = Path(temporary_directory) / "after.db"
                definition = "CREATE TABLE records (code TEXT PRIMARY KEY, value TEXT)"
                create_database(before, definition, [("", "旧值")])
                create_database(after, definition, [("", "新值")])

                result = compare_tables(before, after, "records", "records", keys)

                self.assertEqual(result["records"][0]["key"], {"code": ""})
                self.assertEqual(result["counts"], {"新增": 0, "删除": 0, "修改": 1})

    def test_empty_or_repeated_explicit_key_columns_are_rejected(self) -> None:
        for keys, expected in (([], "不能为空"), (" ", "不能为空"), (["code", "code"], "重复")):
            with self.subTest(keys=keys), tempfile.TemporaryDirectory() as temporary_directory:
                before = Path(temporary_directory) / "before.db"
                after = Path(temporary_directory) / "after.db"
                definition = "CREATE TABLE records (code TEXT, value TEXT)"
                create_database(before, definition)
                create_database(after, definition)

                with self.assertRaisesRegex(TableDataDiffError, expected):
                    compare_tables(before, after, "records", "records", keys)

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

        self.assertEqual(result["counts"], {"新增": 0, "删除": 0, "修改": 4})
        self.assertEqual(changes[1], {"column": "amount", "before": 0, "after": None})
        self.assertEqual(changes[2], {"column": "amount", "before": None, "after": 0})
        self.assertEqual(changes[3], {"column": "note", "before": None, "after": ""})
        self.assertEqual(changes[4], {"column": "note", "before": "", "after": None})
        self.assertIn("新增 0，删除 0，修改 4", completed.stdout)
        self.assertIn("note：（SQL NULL） → （空字符串）", completed.stdout)
        self.assertIn("note：（空字符串） → （SQL NULL）", completed.stdout)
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

                with self.assertRaisesRegex(TableDataDiffError, message) as raised:
                    compare_tables(before, after, "records", "records")
                if name in (
                    "missing primary key",
                    "different primary key columns",
                    "different composite primary key order",
                ):
                    self.assertIn("--key", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
