"""验证整表 JSON 导出 CLI 的数据和错误处理。"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


class TableJsonExportCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.database = self.root / "同事.sqlite"
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                'CREATE TABLE "同事" '
                '("编号" INTEGER, "姓名" TEXT, "余额" REAL, "备注" TEXT)'
            )
            connection.executemany(
                'INSERT INTO "同事" VALUES (?, ?, ?, ?)',
                [(1, "林小雨", 12.5, None), (2, "周宁", 0.0, "已确认")],
            )
            connection.execute('CREATE TABLE "空表" ("编号" INTEGER, "姓名" TEXT)')

        self.environment = {
            **os.environ,
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
            "SQLITE_SCOUT_DATA_DIR": str(self.root / "sqlite-scout-data"),
        }

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def run_export(self, table: str, output: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "sqlite_scout",
                "export-table-json",
                str(self.database),
                table,
                str(output),
            ],
            env=self.environment,
            capture_output=True,
            text=True,
        )

    def test_exports_column_names_and_sqlite_value_types(self) -> None:
        output = self.root / "同事.json"

        result = self.run_export("同事", output)

        self.assertEqual(result.returncode, 0, result.stderr)
        records = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(
            records,
            [
                {"编号": 1, "姓名": "林小雨", "余额": 12.5, "备注": None},
                {"编号": 2, "姓名": "周宁", "余额": 0.0, "备注": "已确认"},
            ],
        )
        self.assertIs(type(records[0]["编号"]), int)
        self.assertIs(type(records[0]["姓名"]), str)
        self.assertIs(type(records[0]["余额"]), float)
        self.assertIsNone(records[0]["备注"])

    def test_exports_blob_envelopes_and_preserves_empty_blob_and_null(self) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.execute('CREATE TABLE "二进制" ("编号" INTEGER, "内容" BLOB)')
            connection.executemany(
                'INSERT INTO "二进制" VALUES (?, ?)',
                [(1, b"\x00\xff"), (2, b""), (3, None)],
            )
        output = self.root / "二进制.json"

        result = self.run_export("二进制", output)

        self.assertEqual(result.returncode, 0, result.stderr)
        records = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(
            records,
            [
                {"编号": 1, "内容": {"$type": "blob", "base64": "AP8="}},
                {"编号": 2, "内容": {"$type": "blob", "base64": ""}},
                {"编号": 3, "内容": None},
            ],
        )
        self.assertEqual(
            [
                base64.b64decode(record["内容"]["base64"], validate=True)
                for record in records[:2]
            ],
            [b"\x00\xff", b""],
        )

    def test_exports_table_and_column_names_containing_double_quotes(self) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.execute('CREATE TABLE "同事 ""副本""" ("备注 ""内容""" TEXT)')
            connection.execute(
                'INSERT INTO "同事 ""副本""" VALUES (?)', ("引号和中文",)
            )
        original_database = self.database.read_bytes()
        output = self.root / "特殊表名.json"

        result = self.run_export('同事 "副本"', output)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(output.read_text(encoding="utf-8")),
            [{'备注 "内容"': "引号和中文"}],
        )
        self.assertEqual(self.database.read_bytes(), original_database)

    def test_empty_table_exports_empty_array(self) -> None:
        output = self.root / "空表.json"

        result = self.run_export("空表", output)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("为空", result.stdout)
        self.assertEqual(json.loads(output.read_text(encoding="utf-8")), [])

    def test_missing_table_reports_chinese_error(self) -> None:
        output = self.root / "不存在.json"

        result = self.run_export("缺失表", output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("找不到", result.stderr)
        self.assertIn("缺失表", result.stderr)
        self.assertFalse(output.exists())

    def test_invalid_output_path_returns_failure(self) -> None:
        blocker = self.root / "普通文件"
        blocker.write_text("不可作为目录", encoding="utf-8")
        output = blocker / "同事.json"

        result = self.run_export("同事", output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("写入 JSON 文件失败", result.stderr)
        self.assertFalse(output.exists())

    def test_nonfinite_real_preserves_existing_output_and_removes_temporary_files(self) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.execute('CREATE TABLE "非有限数值" ("数值" REAL)')
            connection.execute('INSERT INTO "非有限数值" VALUES (?)', (float("inf"),))
        output_directory = self.root / "导出目录"
        output_directory.mkdir()
        output = output_directory / "已有结果.json"
        original_content = '[{"保留":"原有内容"}]\n'
        output.write_text(original_content, encoding="utf-8")

        result = self.run_export("非有限数值", output)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("写入 JSON 文件失败", result.stderr)
        self.assertEqual(output.read_text(encoding="utf-8"), original_content)
        self.assertEqual(set(output_directory.iterdir()), {output})

    def test_output_paths_cannot_overwrite_source_database_or_its_links(self) -> None:
        original_database = self.database.read_bytes()
        hardlink = self.root / "同事硬链接.json"
        hardlink.hardlink_to(self.database)
        symlink = self.root / "同事符号链接.json"
        symlink.symlink_to(self.database)

        for output in (self.database, hardlink, symlink):
            with self.subTest(output=output):
                result = self.run_export("同事", output)

                self.assertNotEqual(result.returncode, 0)
                self.assertIn("不能覆盖源数据库", result.stderr)
                self.assertEqual(self.database.read_bytes(), original_database)
                with sqlite3.connect(self.database) as connection:
                    self.assertEqual(
                        connection.execute("PRAGMA integrity_check").fetchone(),
                        ("ok",),
                    )
                    self.assertEqual(
                        connection.execute('SELECT COUNT(*) FROM "同事"').fetchone()[0],
                        2,
                    )


if __name__ == "__main__":
    unittest.main()
