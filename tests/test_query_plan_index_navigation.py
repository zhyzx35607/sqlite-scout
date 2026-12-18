"""验证 query-plan CLI 的索引导航信息和扫描类型说明。"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
TABLE_NAME = "plan_items"
UNIQUE_INDEX = "ux_plan_items_tenant_category"
PARTIAL_INDEX = "idx_plan_items_active_score"
EXPRESSION_INDEX = "idx_plan_items_email_lower"


class QueryPlanIndexNavigationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.root = Path(self.temporary_directory.name)
        self.database = self.root / "plan-items.sqlite"

        with sqlite3.connect(self.database) as connection:
            connection.executescript(
                "CREATE TABLE plan_items ("
                "id INTEGER PRIMARY KEY, "
                "tenant_id TEXT NOT NULL, "
                "category TEXT NOT NULL, "
                "active INTEGER NOT NULL, "
                "score INTEGER NOT NULL, "
                "email TEXT NOT NULL, "
                "unindexed_value TEXT NOT NULL, "
                "payload TEXT NOT NULL"
                ");"
                f"CREATE UNIQUE INDEX {UNIQUE_INDEX} "
                f"ON {TABLE_NAME}(tenant_id, category);"
                f"CREATE INDEX {PARTIAL_INDEX} "
                f"ON {TABLE_NAME}(score, category) WHERE active = 1;"
                f"CREATE INDEX {EXPRESSION_INDEX} "
                f"ON {TABLE_NAME}(lower(email));"
            )
            connection.executemany(
                "INSERT INTO plan_items "
                "(tenant_id, category, active, score, email, unindexed_value, payload) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    (
                        f"tenant-{row_id % 16}",
                        f"category-{row_id // 16}",
                        row_id % 2,
                        row_id % 100,
                        f"user-{row_id}@example.test",
                        f"unindexed-{row_id % 13}",
                        f"payload-{row_id:04d}",
                    )
                    for row_id in range(512)
                ),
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

    def run_cli(
        self, sql: str, *, markdown: Path | None = None
    ) -> subprocess.CompletedProcess[str]:
        sql_file = self.write_sql("query.sql", sql)
        command = [
            sys.executable,
            "-m",
            "sqlite_scout",
            "query-plan",
            str(self.database),
            str(sql_file),
        ]
        if markdown is not None:
            command.extend(("--markdown", str(markdown)))
        return subprocess.run(
            command,
            cwd=ROOT,
            env=self.environment,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_related_indexes_are_shown_in_terminal_and_markdown(self) -> None:
        markdown = self.root / "query-plan.md"
        result = self.run_cli(
            "SELECT id FROM plan_items WHERE unindexed_value = 'unindexed-3'",
            markdown=markdown,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        report = markdown.read_text(encoding="utf-8")
        for output_name, output in (("terminal", result.stdout), ("markdown", report)):
            with self.subTest(output=output_name):
                self.assertIn("相关索引", output)
                self.assertIn(TABLE_NAME, output)
                self.assertIn(UNIQUE_INDEX, output)
                self.assertIn("tenant_id, category", output)
                self.assertIn("唯一", output)
                self.assertIn(PARTIAL_INDEX, output)
                self.assertIn("score, category", output)
                self.assertIn("部分", output)
                self.assertIn(EXPRESSION_INDEX, output)
                self.assertIn("表达式", output)

        with sqlite3.connect(self.database) as connection:
            definitions = connection.execute(
                "SELECT sql FROM sqlite_master "
                "WHERE type = 'index' AND name IN (?, ?)",
                (PARTIAL_INDEX, EXPRESSION_INDEX),
            ).fetchall()
        for (definition,) in definitions:
            self.assertIn(definition, result.stdout)
            self.assertIn(definition, report)
        self.assertNotRegex(result.stdout, r"字段\s*[:：]\s*email\b")
        self.assertNotRegex(report, r"字段\s*[:：]\s*email\b")

    def test_related_indexes_resolve_real_table_behind_alias(self) -> None:
        markdown = self.root / "aliased-plan.md"
        result = self.run_cli(
            "SELECT selected.id FROM plan_items AS selected "
            "WHERE selected.unindexed_value = 'unindexed-3'",
            markdown=markdown,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SCAN selected", result.stdout)
        for output in (result.stdout, markdown.read_text(encoding="utf-8")):
            self.assertIn("相关索引", output)
            self.assertIn(TABLE_NAME, output)
            self.assertIn(UNIQUE_INDEX, output)
            self.assertIn(PARTIAL_INDEX, output)
            self.assertIn(EXPRESSION_INDEX, output)

    def test_related_indexes_preserve_quoted_identifiers(self) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.executescript(
                'CREATE TABLE "order items" ('
                '"item id" INTEGER PRIMARY KEY, "item code" TEXT, "sort rank" INTEGER'
                ');'
                'CREATE INDEX "idx order items" '
                'ON "order items"("item code", "sort rank");'
                'INSERT INTO "order items" VALUES (1, \'sample\', 10);'
            )
        markdown = self.root / "quoted-plan.md"
        result = self.run_cli(
            'SELECT selected."item id" FROM "order items" AS selected '
            'WHERE selected."item code" = \'sample\'',
            markdown=markdown,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        for output in (result.stdout, markdown.read_text(encoding="utf-8")):
            self.assertIn("相关索引", output)
            self.assertIn("order items", output)
            self.assertIn("idx order items", output)
            self.assertIn("item code, sort rank", output)

    def test_explain_distinguishes_table_scan_index_scan_and_index_lookup(self) -> None:
        table_scan = self.run_cli(
            "SELECT id FROM plan_items WHERE unindexed_value = 'unindexed-3'"
        )
        self.assertEqual(table_scan.returncode, 0, table_scan.stderr)
        self.assertIn("SCAN plan_items", table_scan.stdout)
        self.assertIn("全表扫描", table_scan.stdout)

        index_scan = self.run_cli(
            f"SELECT payload FROM plan_items INDEXED BY {UNIQUE_INDEX}"
        )
        self.assertEqual(index_scan.returncode, 0, index_scan.stderr)
        self.assertIn(f"SCAN plan_items USING INDEX {UNIQUE_INDEX}", index_scan.stdout)
        self.assertIn("索引扫描", index_scan.stdout)
        self.assertNotIn("全表扫描", index_scan.stdout)

        index_lookup = self.run_cli(
            "SELECT tenant_id, category FROM plan_items "
            "WHERE tenant_id = 'tenant-3' AND category = 'category-11'"
        )
        self.assertEqual(index_lookup.returncode, 0, index_lookup.stderr)
        self.assertIn(
            f"SEARCH plan_items USING COVERING INDEX {UNIQUE_INDEX}",
            index_lookup.stdout,
        )
        self.assertIn("覆盖索引", index_lookup.stdout)
        self.assertIn("索引查找", index_lookup.stdout)


if __name__ == "__main__":
    unittest.main()
