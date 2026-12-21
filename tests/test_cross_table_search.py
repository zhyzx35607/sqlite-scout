"""跨表文本搜索 CLI 的输出、筛选和只读行为测试。"""

import contextlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.cli import main


class CrossTableSearchCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.database = self.root / "跨表搜索.sqlite"
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                'CREATE TABLE "客户 数据" ("编号" INTEGER PRIMARY KEY, "备注" TEXT)'
            )
            connection.executemany(
                'INSERT INTO "客户 数据" VALUES (?, ?)',
                [(1, "订单已送达，客户林小雨"), (2, "订单待确认")],
            )
            connection.execute(
                'CREATE TABLE "复合 键" '
                '("区域" TEXT, "编号" INTEGER, "内容" TEXT, PRIMARY KEY ("区域", "编号"))'
            )
            connection.execute(
                'INSERT INTO "复合 键" VALUES (?, ?, ?)',
                ("华东", 27, "订单商品：雨伞"),
            )
            connection.execute('CREATE TABLE "无主键 表" ("内容" TEXT)')
            connection.executemany(
                'INSERT INTO "无主键 表" VALUES (?)',
                [("needle 第一条",), ("needle 第二条",)],
            )
            connection.execute(
                'CREATE TABLE "无可用 rowid 表" '
                '("rowid" INTEGER, "_rowid_" INTEGER, "oid" INTEGER, "内容" TEXT)'
            )
            connection.execute(
                'INSERT INTO "无可用 rowid 表" VALUES (?, ?, ?, ?)',
                (1, 2, 3, "needle 无法定位"),
            )
            connection.execute(
                'CREATE TABLE "可空复合键" '
                '("区域" TEXT, "编号" INTEGER, "内容" TEXT, PRIMARY KEY ("区域", "编号"))'
            )
            connection.executemany(
                'INSERT INTO "可空复合键" VALUES (?, ?, ?)',
                [(None, 1, "nullable needle first"), (None, 1, "nullable needle second")],
            )
            connection.execute(
                'CREATE TABLE "无 rowid 复合键" '
                '("区域" TEXT, "编号" INTEGER, "内容" TEXT, '
                'PRIMARY KEY ("区域", "编号")) WITHOUT ROWID'
            )
            connection.execute(
                'INSERT INTO "无 rowid 复合键" VALUES (?, ?, ?)',
                ("华南", 81, "needle without rowid"),
            )
            connection.execute(
                'CREATE TABLE "special table %_ quote" ("value \' %_ column" TEXT)'
            )
            connection.executemany(
                'INSERT INTO "special table %_ quote" VALUES (?)',
                [
                    ("literal quote ' %_ text with spaces",),
                    ("literal quote ' XY text with spaces",),
                ],
            )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def run_search(self, *arguments: str) -> tuple[int, str, str]:
        output = io.StringIO()
        error = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            status = main(["search-data", str(self.database), *arguments])
        return status, output.getvalue(), error.getvalue()

    def test_searches_chinese_text_across_tables_and_reports_composite_primary_key(self) -> None:
        original_database = self.database.read_bytes()

        status, output, error = self.run_search("订单")

        self.assertEqual(status, 0, error)
        self.assertIn("客户 数据", output)
        self.assertIn("复合 键", output)
        self.assertIn('唯一定位：{"区域": "华东", "编号": 27}', output)
        self.assertEqual(self.database.read_bytes(), original_database)

    def test_reports_temporary_rowid_for_table_without_primary_key(self) -> None:
        status, output, error = self.run_search("needle", "--table", "无主键 表")

        self.assertEqual(status, 0, error)
        self.assertIn("SQLite rowid，非稳定业务标识", output)
        self.assertIn('{"__rowid__": 1}', output)

    def test_reports_no_locator_when_all_rowid_aliases_are_shadowed(self) -> None:
        status, output, error = self.run_search(
            "needle", "--table", "无可用 rowid 表"
        )

        self.assertEqual(status, 0, error)
        self.assertIn("无唯一定位条件", output)

    def test_uses_rowid_when_nullable_composite_primary_key_is_null(self) -> None:
        status, output, error = self.run_search("nullable needle", "--table", "可空复合键")

        self.assertEqual(status, 0, error)
        self.assertEqual(output.count("SQLite rowid，非稳定业务标识"), 2)
        self.assertIn('{"__rowid__": 1}', output)
        self.assertIn('{"__rowid__": 2}', output)

    def test_searches_without_rowid_table_using_its_composite_primary_key(self) -> None:
        status, output, error = self.run_search("without rowid", "--table", "无 rowid 复合键")

        self.assertEqual(status, 0, error)
        self.assertIn('唯一定位：{"区域": "华南", "编号": 81}', output)

    def test_no_match_is_reported_in_chinese(self) -> None:
        status, output, error = self.run_search("完全不存在")

        self.assertEqual(status, 0, error)
        self.assertIn("没有找到匹配内容", output)

    def test_literal_quote_percent_underscore_and_names_with_spaces(self) -> None:
        status, output, error = self.run_search(
            "quote ' %_ text", "--table", "special table %_ quote"
        )

        self.assertEqual(status, 0, error)
        self.assertIn("special table %_ quote", output)
        self.assertIn("value ' %_ column", output)
        self.assertIn("literal quote ' %_ text with spaces", output)
        self.assertNotIn("literal quote ' XY text with spaces", output)

    def test_table_restriction_and_limit_warning(self) -> None:
        status, output, error = self.run_search(
            "needle", "--table", "无主键 表", "--limit", "1"
        )

        self.assertEqual(status, 0, error)
        self.assertIn("无主键 表", output)
        self.assertNotIn("客户 数据", output)
        self.assertIn("结果可能不完整", output)

    def test_missing_table_and_database_return_clean_errors(self) -> None:
        status, _, error = self.run_search("订单", "--table", "不存在的表")

        self.assertEqual(status, 2)
        self.assertIn("不存在的表", error)

        output = io.StringIO()
        error = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            status = main(["search-data", str(self.root / "missing.sqlite"), "订单"])

        self.assertEqual(status, 2)
        self.assertIn("找不到数据库文件", error.getvalue())


if __name__ == "__main__":
    unittest.main()
