"""验证独立查询计划 CLI 的计划输出、只读限制和 Markdown 导出。"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class QueryPlanReaderCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name)
        self.database = self.root / "records.sqlite"
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "CREATE TABLE records (id INTEGER PRIMARY KEY, category TEXT, score INTEGER)"
            )
            connection.executemany(
                "INSERT INTO records (category, score) VALUES (?, ?)",
                [("blue", 30), ("red", 10), ("blue", 20)],
            )
            connection.execute(
                "CREATE INDEX idx_records_category ON records(category)"
            )

        self.environment = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join(
                part
                for part in (str(ROOT / "src"), os.environ.get("PYTHONPATH", ""))
                if part
            ),
            "SQLITE_SCOUT_DATA_DIR": str(self.root / "sqlite-scout-data"),
        }

    def write_sql(self, name: str, sql: str) -> Path:
        sql_file = self.root / name
        sql_file.write_text(sql, encoding="utf-8")
        return sql_file

    def run_cli(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "sqlite_scout", *arguments],
            cwd=ROOT,
            env=self.environment,
            capture_output=True,
            text=True,
        )

    def test_help_includes_copyable_query_plan_example(self) -> None:
        result = self.run_cli("query-plan", "--help")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("只读取 SQL 文件并生成 SQLite 查询计划", result.stdout)
        self.assertIn("examples/query_plan/without_index.sql", result.stdout)
        self.assertIn("--param customer_id=37", result.stdout)

    def test_reports_scan_index_search_and_temporary_sort(self) -> None:
        original_database = self.database.read_bytes()
        scan_sql = "SELECT * FROM records WHERE score = :score"
        scan_file = self.write_sql("scan.sql", scan_sql)
        scan = self.run_cli(
            "query-plan", str(self.database), str(scan_file), "--param", "score=20"
        )

        self.assertEqual(scan.returncode, 0, scan.stderr)
        self.assertIn("SCAN records", scan.stdout)
        self.assertIn("全表扫描", scan.stdout)
        self.assertIn(
            "- SCAN 全表扫描 records，是否合适取决于查询和数据规模",
            scan.stdout,
        )

        indexed_sql = "SELECT * FROM records WHERE category = :category"
        indexed_file = self.write_sql("indexed.sql", indexed_sql)
        indexed = self.run_cli(
            "query-plan",
            str(self.database),
            str(indexed_file),
            "--param",
            "category=blue",
        )

        self.assertEqual(indexed.returncode, 0, indexed.stderr)
        self.assertIn("SEARCH records USING INDEX idx_records_category", indexed.stdout)
        self.assertIn("使用索引", indexed.stdout)
        self.assertIn(
            "- SEARCH 索引查找 records，使用索引 idx_records_category",
            indexed.stdout,
        )

        sort_sql = "SELECT category, score FROM records ORDER BY score DESC"
        sort_file = self.write_sql("sort.sql", sort_sql)
        sort = self.run_cli("query-plan", str(self.database), str(sort_file))

        self.assertEqual(sort.returncode, 0, sort.stderr)
        self.assertIn("USE TEMP B-TREE FOR ORDER BY", sort.stdout)
        self.assertIn("使用临时 B 树排序结果", sort.stdout)
        self.assertEqual(self.database.read_bytes(), original_database)

    def test_markdown_contains_sql_raw_plan_and_chinese_notes(self) -> None:
        sql = "SELECT * FROM records WHERE score = :score"
        sql_file = self.write_sql("markdown-query.sql", sql)
        markdown = self.root / "query-plan.md"

        result = self.run_cli(
            "query-plan",
            str(self.database),
            str(sql_file),
            "--param",
            "score=20",
            "--markdown",
            str(markdown),
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        report = markdown.read_text(encoding="utf-8")
        self.assertIn(sql, report)
        self.assertIn("SCAN records", report)
        self.assertIn("全表扫描", report)

    def test_rejects_write_statement_without_changing_database_contents(self) -> None:
        sql_file = self.write_sql(
            "delete.sql", "DELETE FROM records WHERE id = 1"
        )
        with sqlite3.connect(self.database) as connection:
            original_rows = connection.execute(
                "SELECT id, category, score FROM records ORDER BY id"
            ).fetchall()

        result = self.run_cli("query-plan", str(self.database), str(sql_file))

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertRegex(result.stdout + result.stderr, "只读|写入")
        with sqlite3.connect(self.database) as connection:
            rows_after_attempt = connection.execute(
                "SELECT id, category, score FROM records ORDER BY id"
            ).fetchall()
        self.assertEqual(rows_after_attempt, original_rows)

    def test_rejects_pragma_statement(self) -> None:
        sql_file = self.write_sql("pragma.sql", "PRAGMA optimize")

        result = self.run_cli("query-plan", str(self.database), str(sql_file))

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("PRAGMA", result.stderr)

    def test_does_not_execute_select_expression(self) -> None:
        sql_file = self.write_sql(
            "unexecuted.sql",
            "SELECT load_extension('/tmp/sqlite-scout-plan-probe.so')",
        )

        result = self.run_cli("query-plan", str(self.database), str(sql_file))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SCAN CONSTANT ROW", result.stdout)
        self.assertNotIn("not authorized", result.stderr.lower())

    def test_view_index_navigation_preserves_database_and_sql_file(self) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "CREATE VIEW record_view AS SELECT category, score FROM records"
            )
        sql_file = self.write_sql(
            "view.sql", "SELECT score FROM record_view WHERE category = 'blue'"
        )
        markdown = self.root / "reports" / "view-plan.md"
        original_database = self.database.read_bytes()
        original_sql = sql_file.read_bytes()

        result = self.run_cli(
            "query-plan", str(self.database), str(sql_file), "--markdown", str(markdown)
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        for output in (result.stdout, markdown.read_text(encoding="utf-8")):
            self.assertIn("相关索引", output)
            self.assertIn("idx_records_category", output)
        self.assertEqual(self.database.read_bytes(), original_database)
        self.assertEqual(sql_file.read_bytes(), original_sql)

    def test_table_without_indexes_does_not_show_unrelated_index(self) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.execute("CREATE TABLE notes (content TEXT)")
        sql_file = self.write_sql("no-index.sql", "SELECT content FROM notes")

        result = self.run_cli("query-plan", str(self.database), str(sql_file))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SCAN notes", result.stdout)
        self.assertNotIn("idx_records_category", result.stdout)

    def test_related_index_preserves_column_order_direction_and_collation(self) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "CREATE INDEX idx_records_score_category "
                "ON records(score DESC, category COLLATE NOCASE ASC)"
            )
        sql_file = self.write_sql("index-order.sql", "SELECT * FROM records")
        markdown = self.root / "index-order.md"

        result = self.run_cli(
            "query-plan", str(self.database), str(sql_file), "--markdown", str(markdown)
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        for output in (result.stdout, markdown.read_text(encoding="utf-8")):
            self.assertIn("idx_records_score_category", output)
            self.assertRegex(output, r"score[^\n]*category")
            self.assertIn("DESC", output.upper())
            self.assertIn("NOCASE", output.upper())

    def test_related_indexes_include_automatic_primary_key_index(self) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.execute("CREATE TABLE codes (code TEXT PRIMARY KEY, label TEXT)")
        sql_file = self.write_sql("primary-key.sql", "SELECT label FROM codes")
        original_database = self.database.read_bytes()

        result = self.run_cli("query-plan", str(self.database), str(sql_file))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("相关索引", result.stdout)
        self.assertIn("sqlite_autoindex_codes_1", result.stdout)
        self.assertIn("code", result.stdout)
        self.assertIn("唯一", result.stdout)
        self.assertEqual(self.database.read_bytes(), original_database)

    def test_markdown_cannot_overwrite_database_or_sql_file_through_aliases(self) -> None:
        sql_file = self.write_sql("protected.sql", "SELECT * FROM records")
        original_database = self.database.read_bytes()
        original_sql = sql_file.read_bytes()

        for source in (self.database, sql_file):
            symbolic_link = self.root / f"{source.name}.symlink"
            symbolic_link.symlink_to(source)
            hard_link = self.root / f"{source.name}.hardlink"
            hard_link.hardlink_to(source)
            for destination in (source, symbolic_link, hard_link):
                with self.subTest(source=source.name, destination=destination.name):
                    result = self.run_cli(
                        "query-plan",
                        str(self.database),
                        str(sql_file),
                        "--markdown",
                        str(destination),
                    )

                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("不能覆盖", result.stderr)
                    self.assertEqual(self.database.read_bytes(), original_database)
                    self.assertEqual(sql_file.read_bytes(), original_sql)

    def test_rejects_missing_and_non_utf8_sql_files(self) -> None:
        invalid_sql = self.root / "invalid.sql"
        invalid_sql.write_bytes(b"SELECT '\xff'")
        original_database = self.database.read_bytes()

        for sql_file in (self.root / "missing.sql", invalid_sql):
            with self.subTest(sql_file=sql_file.name):
                result = self.run_cli("query-plan", str(self.database), str(sql_file))

                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("SQL 文件", result.stderr)
                self.assertEqual(self.database.read_bytes(), original_database)


if __name__ == "__main__":
    unittest.main()
