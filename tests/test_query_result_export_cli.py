"""验证查询结果导出 CLI 的参数绑定、文件路径和空结果行为。"""

from __future__ import annotations

import csv
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


class QueryResultExportCliTests(unittest.TestCase):
    def test_parameterized_query_exports_rows_and_empty_results_with_headers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "同事.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute('CREATE TABLE "同事" ("编号" INTEGER, "姓名" TEXT, "城市" TEXT)')
                connection.executemany(
                    'INSERT INTO "同事" VALUES (?, ?, ?)',
                    [(1, "林小雨", "杭州"), (2, "周宁", "上海")],
                )
            original_database = database.read_bytes()
            statement = (
                'SELECT "姓名" AS "中文姓名", "编号" FROM "同事" '
                'WHERE "城市" = :城市 ORDER BY "编号"'
            )
            environment = {
                **os.environ,
                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                "SQLITE_SCOUT_DATA_DIR": str(root / "sqlite-scout-data"),
            }

            for city, output_name, expected_rows in (
                ("杭州", "匹配结果.csv", [["林小雨", "1"]]),
                ("不存在", "空结果.csv", []),
            ):
                with self.subTest(city=city):
                    output = root / output_name
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "sqlite_scout",
                            "query",
                            str(database),
                            statement,
                            "--param",
                            f"城市={city}",
                            "--export",
                            str(output),
                            "--format",
                            "csv",
                        ],
                        env=environment,
                        capture_output=True,
                        text=True,
                    )

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(output.is_file())
                    self.assertIn(f"保存位置：{output.resolve()}", result.stdout)
                    self.assertIn(f"共 {len(expected_rows)} 行", result.stdout)
                    with output.open(encoding="utf-8-sig", newline="") as handle:
                        self.assertEqual(
                            list(csv.reader(handle)),
                            [["中文姓名", "编号"], *expected_rows],
                        )

            self.assertEqual(database.read_bytes(), original_database)

    def test_query_export_help_uses_simplified_chinese(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "sqlite_scout", "query", "--help"],
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            capture_output=True,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("用法：", result.stdout)
        self.assertIn("将完整查询结果导出到文件", result.stdout)
        self.assertIn("填写 SQL 命名参数", result.stdout)


if __name__ == "__main__":
    unittest.main()
