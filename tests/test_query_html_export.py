"""离线 HTML 查询结果的完整性、按列分享及 Web / CLI 一致性。"""

from contextlib import closing
import html
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from sqlite_scout.db import SQLiteReader
from sqlite_scout.query_runner import QueryRunner
from sqlite_scout.web import create_app


SQL = "SELECT * FROM 同事 WHERE 编号 <= :上限 ORDER BY 编号"
DUPLICATE_SQL = "SELECT 编号 AS 同名, 内部备注, 姓名 AS 同名 FROM 同事 ORDER BY 编号"
TITLE = "同事名单 <春季> & 统计"
NAME = '林小雨\n"上海" & </script><b>第二行</b>'


class QueryHtmlExportTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        data_dir = patch.dict(os.environ, SQLITE_SCOUT_DATA_DIR=str(root / "app-data"))
        data_dir.start()
        self.addCleanup(data_dir.stop)
        self.database = root / "同事.sqlite"
        self.destination = root / "结果.html"
        self.names = [NAME, None, "", *(f"同事{number}" for number in range(4, 504))]
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("CREATE TABLE 同事 (编号 INTEGER, 内部备注 TEXT, 姓名 TEXT)")
            connection.executemany(
                "INSERT INTO 同事 VALUES (?, '只限内部传阅', ?)", enumerate(self.names, 1)
            )
        self.original = self.database.read_bytes()

    def tearDown(self) -> None:
        self.assertEqual(self.database.read_bytes(), self.original)

    def result_data(self, document: str) -> dict:
        self.assertNotIn("只限内部传阅", document)
        self.assertNotIn("<b>第二行</b>", document)
        self.assertNotIn("<春季>", document)
        self.assertIn(TITLE, html.unescape(document))
        self.assertRegex(document, r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}")
        self.assertNotRegex(document, r"(?i)<(?:script\b[^>]*\bsrc|link\b[^>]*\bhref)\s*=")
        marker = '<script id="result-data" type="application/json">'
        self.assertIn(marker, document)
        return json.loads(document.partition(marker)[2].partition("</script>")[0])

    def test_indices_distinguish_duplicate_columns_across_batches_and_empty_results(self) -> None:
        with SQLiteReader(self.database) as reader:
            for count in (503, 0):
                with self.subTest(count=count):
                    exported = QueryRunner(reader).export(
                        DUPLICATE_SQL + " LIMIT :上限", self.destination, format="html",
                        parameters={"上限": count}, title=TITLE, selected_columns=[2, 0],
                    )
                    self.assertEqual(exported, count)
                    data = self.result_data(self.destination.read_text(encoding="utf-8"))
                    self.assertEqual(data["columns"], ["同名", "同名"])
                    expected = [[name, number] for number, name in enumerate(self.names[:count], 1)]
                    self.assertEqual(data["rows"], expected)

    def run_cli(self, sql: str, columns: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "sqlite_scout", "query", str(self.database), sql,
             "--export", str(self.destination), "--title", TITLE, "--export-columns", columns, *args],
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            capture_output=True, text=True,
        )

    def test_web_preview_form_download_and_cli_share_the_same_projection(self) -> None:
        client = create_app(self.database).test_client()
        parameters = {"上限": 2}
        preview = client.post("/api/query/export-preview", json={
            "sql": SQL, "parameters": parameters, "format": "html",
        })
        self.assertEqual(preview.status_code, 200, preview.get_json())
        info = preview.get_json()
        self.assertEqual(info["columns"], ["编号", "内部备注", "姓名"])
        self.assertEqual(info["row_count"], 2)
        self.assertEqual(info["filename"], "query.html")
        self.assertEqual(info["download_url"], "/query.html")
        with client.post(info["download_url"], data={
            "sql": SQL, "parameters": json.dumps(parameters), "title": TITLE,
            "selected_columns": json.dumps([2, 0]),
        }) as response:
            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertEqual(response.mimetype, "text/html")
            self.assertIn("attachment", response.headers["Content-Disposition"])
            self.assertEqual(response.headers["X-SQLite-Scout-Row-Count"], "2")
            document = response.get_data(as_text=True)
        self.assertNotIn("内部备注", document)
        data = self.result_data(document)
        self.assertEqual(data, {"columns": ["姓名", "编号"], "rows": [[NAME, 1], [None, 2]]})

        result = self.run_cli(SQL, "姓名,编号", "--param", "上限=2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("共 2 行", result.stdout)
        self.assertRegex(result.stdout, r"导出列.*姓名.*编号")
        self.assertEqual(self.result_data(self.destination.read_text(encoding="utf-8")), data)

    def test_invalid_indices_and_ambiguous_names_do_not_fall_back_to_all_columns(self) -> None:
        client = create_app(self.database).test_client()
        for indices in ([], [-1], [3], [True], [0, 0]):
            with self.subTest(indices=indices):
                with client.post("/query.html", json={
                    "sql": DUPLICATE_SQL, "selected_columns": indices,
                }) as response:
                    self.assertEqual(response.status_code, 400)
                    self.assertTrue(response.get_json()["error"])
        result = self.run_cli(DUPLICATE_SQL, "同名")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("别名", result.stderr)
        self.assertFalse(self.destination.exists())


if __name__ == "__main__":
    unittest.main()
