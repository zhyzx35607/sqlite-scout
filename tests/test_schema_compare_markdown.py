"""Markdown reports and CLI path protection using real SQLite files."""

import contextlib
import io
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.cli import main
from sqlite_scout.schema_compare import compare_databases
from sqlite_scout.schema_compare.markdown import render_markdown, write_markdown


class SchemaCompareMarkdownTests(unittest.TestCase):
    def test_schema_text_is_escaped_without_losing_unicode_or_line_breaks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            before = root / "before.sqlite"
            after = root / "after.sqlite"
            table_name = "<b>**订单**</b> #[label](url)"
            column_name = "列\\|_`[]~\r\n名"
            index_name = "idx_<script>*name*</script>"
            default_value = "<img src=x>&amp;**默认**"
            with sqlite3.connect(before) as connection:
                connection.execute("PRAGMA user_version = 1")
            with sqlite3.connect(after) as connection:
                connection.execute(
                    f'CREATE TABLE "{table_name}" ("{column_name}" TEXT DEFAULT \'{default_value}\')'
                )
                connection.execute(
                    f'CREATE INDEX "{index_name}" ON "{table_name}" ("{column_name}") '
                    f'WHERE "{column_name}" IS NOT NULL'
                )

            result = compare_databases(before, after)
            report_path = write_markdown(result, root / "中文目录" / "结构报告.md")
            report = report_path.read_bytes().decode("utf-8")

            self.assertEqual(report_path, (root / "中文目录" / "结构报告.md").resolve())
            self.assertEqual(report, render_markdown(result))
            self.assertIn(r"## 新增表：&lt;b&gt;\*\*订单\*\*&lt;/b&gt; \#\[label\](url)", report)
            self.assertIn(r"列\\\|\_\`\[\]\~<br>名", report)
            self.assertIn(r"idx\_&lt;script&gt;\*name\*&lt;/script&gt;", report)
            self.assertIn(r"默认 '&lt;img src=x&gt;&amp;amp;\*\*默认\*\*'", report)
            self.assertIn("定义 SQL：CREATE INDEX", report)
            for unescaped in ("<b>", "<script>", "<img src=x>", "**默认**", "[label](url)"):
                self.assertNotIn(unescaped, report)

    def test_paths_with_backticks_use_longer_padded_code_delimiters(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            before = root / "before``.sqlite"
            after = root / "after.sqlite`"
            for database in (before, after):
                with sqlite3.connect(database) as connection:
                    connection.execute("CREATE TABLE records (id INTEGER)")

            report = render_markdown(compare_databases(before, after))

            self.assertIn(f"- 对比前：```{before.resolve()}```\n", report)
            self.assertIn(f"- 对比后：`` {after.resolve()} ``\n", report)
            self.assertNotIn("\\`", report)
            self.assertIn("两个数据库的表结构一致。", report)

    def test_cli_rejects_hardlinked_report_paths_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "database.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE records (id INTEGER)")
            original_database = database.read_bytes()
            for first_option, second_option in (
                ("--csv", "--markdown"),
                ("--html", "--md"),
                ("--csv", "--html"),
            ):
                with self.subTest(first=first_option, second=second_option):
                    first_report = root / f"first{first_option}{second_option}.txt"
                    second_report = root / f"second{first_option}{second_option}.txt"
                    original_report = "已有中文报告".encode("utf-8")
                    first_report.write_bytes(original_report)
                    os.link(first_report, second_report)
                    output, error = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                        code = main([
                            "schema-compare", str(database), str(database),
                            first_option, str(first_report), second_option, str(second_report),
                        ])

                    self.assertEqual(code, 2)
                    self.assertIn("各格式报告必须使用不同的导出路径", error.getvalue())
                    self.assertEqual(output.getvalue(), "")
                    self.assertEqual(first_report.read_bytes(), original_report)
                    self.assertEqual(second_report.read_bytes(), original_report)
                    self.assertEqual(database.read_bytes(), original_database)

    def test_cli_rejects_symlinked_report_paths_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "database.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE records (id INTEGER)")
            csv_report = root / "report.csv"
            markdown_report = root / "report.md"
            csv_report.write_text("已有报告", encoding="utf-8")
            markdown_report.symlink_to(csv_report)
            output, error = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = main([
                    "schema-compare", str(database), str(database),
                    "--csv", str(csv_report), "--markdown", str(markdown_report),
                ])

            self.assertEqual(code, 2)
            self.assertIn("各格式报告必须使用不同的导出路径", error.getvalue())
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(csv_report.read_text(encoding="utf-8"), "已有报告")

    def test_cli_protects_database_symlinks_and_hardlinks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "database.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE records (id INTEGER)")
            original_database = database.read_bytes()
            symbolic_alias = root / "symbolic.md"
            hard_alias = root / "hard.md"
            symbolic_alias.symlink_to(database)
            os.link(database, hard_alias)
            for destination in (database, symbolic_alias, hard_alias):
                with self.subTest(destination=destination.name):
                    output, error = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                        code = main([
                            "schema-compare", str(database), str(database),
                            "--md", str(destination),
                        ])

                    self.assertEqual(code, 2)
                    self.assertIn("不能覆盖", error.getvalue())
                    self.assertEqual(database.read_bytes(), original_database)

    def test_cli_overwrites_an_existing_report_but_not_identical_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "中文数据库.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute('CREATE TABLE "订单" ("编号" INTEGER)')
            original_database = database.read_bytes()
            destination = root / "已有报告.md"
            destination.write_text("旧报告", encoding="utf-8")
            output, error = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = main([
                    "schema-compare", str(database), str(database), "--md", str(destination),
                ])

            self.assertEqual(code, 0, error.getvalue())
            self.assertIn("已导出 Markdown 结构对比报告", output.getvalue())
            self.assertIn("两个数据库的表结构一致。", destination.read_text(encoding="utf-8"))
            self.assertEqual(database.read_bytes(), original_database)


if __name__ == "__main__":
    unittest.main()
