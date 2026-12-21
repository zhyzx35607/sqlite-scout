"""Offline HTML report coverage for table data comparisons."""

import contextlib
import io
import json
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.cli import main
from sqlite_scout.table_data_diff import compare_tables
from sqlite_scout.table_data_diff.offline import write_html


def create_database(path: Path, rows: list[tuple[int, str | None]]) -> None:
    with sqlite3.connect(path) as database:
        database.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, note TEXT)")
        database.executemany("INSERT INTO records VALUES (?, ?)", rows)


class TableDataDiffHtmlTests(unittest.TestCase):
    def test_cli_exports_escaped_offline_report_with_value_distinctions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            before = root / "before.sqlite"
            after = root / "after.sqlite"
            report_path = root / "reports" / "差异.html"
            payload = "</td><script>alert(1)</script>&"
            create_database(
                before,
                [(1, None), (2, ""), (3, payload), (4, "deleted"), (6, "unchanged")],
            )
            create_database(
                after,
                [(1, ""), (2, None), (3, "updated"), (5, "added"), (6, "unchanged")],
            )
            original_databases = before.read_bytes(), after.read_bytes()
            output, error = io.StringIO(), io.StringIO()

            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = main([
                    "table-data-diff", str(before), str(after),
                    "--table", "records", "--type", "修改", "--html", str(report_path),
                ])

            self.assertEqual(code, 0, error.getvalue())
            report = report_path.read_text(encoding="utf-8")
            self.assertIn("新增", report)
            self.assertIn("删除", report)
            self.assertIn("修改", report)
            self.assertIn("（SQL NULL）", report)
            self.assertIn("（空字符串）", report)
            self.assertIn("updated", report)
            self.assertIn("deleted", report)
            self.assertIn("added", report)
            report_data = re.search(
                r'<script id="report-data" type="application/json">(.*?)</script>',
                report,
            )
            self.assertIsNotNone(report_data)
            payload_data = json.loads(report_data.group(1))
            self.assertEqual(payload_data["before_count"], 5)
            self.assertEqual(payload_data["after_count"], 5)
            self.assertIn("比较键：", report)
            self.assertEqual(payload_data["change_type"], "修改")
            self.assertEqual(
                {record["status"] for record in payload_data["records"]},
                {"新增", "删除", "修改"},
            )
            self.assertIn("&lt;/td&gt;&lt;script&gt;alert(1)&lt;/script&gt;&amp;", report)
            self.assertNotIn(payload, report)
            self.assertNotRegex(report, r"(?:src|href)=[\"']https?://")
            self.assertEqual(
                (before.read_bytes(), after.read_bytes()),
                original_databases,
            )

    def test_cli_html_limit_preserves_summary_and_initial_type_filter(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            before = root / "before.sqlite"
            after = root / "after.sqlite"
            report_path = root / "limited.html"
            create_database(before, [(1, "before"), (2, "deleted")])
            create_database(after, [(1, "after"), (3, "added")])
            result = compare_tables(before, after, "records", "records")
            output, error = io.StringIO(), io.StringIO()

            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = main([
                    "diff-data", str(before), str(after), "--table", "records",
                    "--type", "修改", "--limit", "2", "--html", str(report_path),
                ])

            self.assertEqual(code, 0, error.getvalue())
            report = report_path.read_text(encoding="utf-8")
            report_data = re.search(
                r'<script id="report-data" type="application/json">(.*?)</script>',
                report,
            )
            self.assertIsNotNone(report_data)
            payload_data = json.loads(report_data.group(1))
            self.assertEqual(payload_data["before_count"], 2)
            self.assertEqual(payload_data["after_count"], 2)
            self.assertEqual(payload_data["counts"], {"新增": 1, "删除": 1, "修改": 1})
            self.assertEqual(payload_data["change_type"], "修改")
            self.assertEqual(payload_data["truncation_limit"], 2)
            self.assertEqual(
                [record["status"] for record in payload_data["records"]],
                [record["status"] for record in result["records"][:2]],
            )
            self.assertIn("明细已截断", report)

    def test_cli_zero_limit_markdown_and_html_keep_summary_without_no_match_message(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            before = root / "before.sqlite"
            after = root / "after.sqlite"
            markdown_path = root / "summary.md"
            html_path = root / "summary.html"
            create_database(before, [(1, "before")])
            create_database(after, [(1, "after")])
            output, error = io.StringIO(), io.StringIO()

            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = main([
                    "diff-data", str(before), str(after), "--table", "records",
                    "--limit", "0", "--markdown", str(markdown_path),
                    "--html", str(html_path),
                ])

            self.assertEqual(code, 0, error.getvalue())
            markdown = markdown_path.read_text(encoding="utf-8")
            self.assertIn("差异总数：新增 0，删除 0，修改 1", markdown)
            self.assertIn("仅显示前 0 条", markdown)
            self.assertNotIn("没有符合条件", markdown)
            self.assertNotIn("数据一致", markdown)
            self.assertNotIn("| 差异类型 |", markdown)
            report = html_path.read_text(encoding="utf-8")
            report_data = re.search(
                r'<script id="report-data" type="application/json">(.*?)</script>',
                report,
            )
            self.assertIsNotNone(report_data)
            payload_data = json.loads(report_data.group(1))
            self.assertEqual(payload_data["counts"], {"新增": 0, "删除": 0, "修改": 1})
            self.assertEqual(payload_data["truncation_limit"], 0)
            self.assertEqual(payload_data["records"], [])

    def test_cli_rejects_html_path_that_aliases_an_input_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            before = root / "before.sqlite"
            after = root / "after.sqlite"
            report_alias = root / "before-alias.html"
            create_database(before, [(1, "before")])
            create_database(after, [(1, "after")])
            original_before = before.read_bytes()
            report_alias.symlink_to(before)
            output, error = io.StringIO(), io.StringIO()

            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = main([
                    "table-data-diff", str(before), str(after),
                    "--table", "records", "--html", str(report_alias),
                ])

            self.assertEqual(code, 2)
            self.assertIn("报告路径", error.getvalue())
            self.assertEqual(before.read_bytes(), original_before)

    def test_cli_rejects_duplicate_export_paths_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            before = root / "before.sqlite"
            after = root / "after.sqlite"
            report = root / "same-output"
            create_database(before, [(1, "before")])
            create_database(after, [(1, "after")])
            original_report = "existing report".encode("utf-8")
            report.write_bytes(original_report)
            output, error = io.StringIO(), io.StringIO()

            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                code = main([
                    "table-data-diff", str(before), str(after),
                    "--table", "records", "--csv", str(report), "--html", str(report),
                ])

            self.assertEqual(code, 2)
            self.assertIn("不同", error.getvalue())
            self.assertEqual(report.read_bytes(), original_report)

    def test_write_html_rejects_destination_that_aliases_an_input_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            before = root / "before.sqlite"
            after = root / "after.sqlite"
            create_database(before, [(1, "before")])
            create_database(after, [(1, "after")])
            result = compare_tables(before, after, "records", "records")
            original_before = before.read_bytes()

            with self.assertRaisesRegex(ValueError, "不能覆盖"):
                write_html(result, result["records"], before)

            self.assertEqual(before.read_bytes(), original_before)


if __name__ == "__main__":
    unittest.main()
