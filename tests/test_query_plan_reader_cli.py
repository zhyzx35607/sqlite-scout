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

    def test_reports_scan_index_search_and_temporary_sort(self) -> None:
        scan_sql = "SELECT * FROM records WHERE score = :score"
        scan_file = self.write_sql("scan.sql", scan_sql)
        scan = self.run_cli(
            "query-plan", str(self.database), str(scan_file), "--param", "score=20"
        )

        self.assertEqual(scan.returncode, 0, scan.stderr)
        self.assertIn("SCAN records", scan.stdout)
        self.assertIn("全表扫描", scan.stdout)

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

        sort_sql = "SELECT category, score FROM records ORDER BY score DESC"
        sort_file = self.write_sql("sort.sql", sort_sql)
        sort = self.run_cli("query-plan", str(self.database), str(sort_file))

        self.assertEqual(sort.returncode, 0, sort.stderr)
        self.assertIn("USE TEMP B-TREE FOR ORDER BY", sort.stdout)
        self.assertIn("使用临时 B 树排序结果", sort.stdout)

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


if __name__ == "__main__":
    unittest.main()
