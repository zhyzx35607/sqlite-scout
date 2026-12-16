"""用真实临时 SQLite 数据库检查查询结果的三种完整导出。"""

from __future__ import annotations

import csv
from datetime import datetime
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from sqlite_scout.db import SQLiteReader
from sqlite_scout.query_runner import QueryRunner
from sqlite_scout.web import create_app


SQL = 'SELECT "编号", "姓名", "备注" FROM "同事" WHERE "编号" <= :上限 ORDER BY "编号"'


def make_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE "同事" ("编号" INTEGER, "姓名" TEXT, "备注" TEXT)')
        connection.executemany(
            'INSERT INTO "同事" VALUES (?, ?, ?)',
            [
                (1, "林小雨", "来自上海\n第二行 | <同事>"),
                (2, "周宁", None),
                *[(number, f"同事{number}", f"记录 {number}") for number in range(3, 605)],
            ],
        )


class QueryExportTests(unittest.TestCase):
    def test_csv_default_header_round_trips_special_characters_and_empty_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "special-characters.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute(
                    "CREATE TABLE samples (comma_text TEXT, quote_text TEXT, lf_text TEXT, "
                    "crlf_text TEXT, empty_text TEXT, null_text TEXT)"
                )
                connection.execute(
                    "INSERT INTO samples VALUES (?, ?, ?, ?, ?, ?)",
                    ("上海,杭州", '她说"你好"', "第一行\n第二行", "第一行\r\n第二行", "", None),
                )

            sql = (
                'SELECT comma_text AS "含逗号", quote_text AS "含引号", lf_text AS "换行", '
                'crlf_text AS "回车换行", empty_text AS "空字符串", null_text AS "空值" '
                "FROM samples"
            )
            expected_rows = [
                ["含逗号", "含引号", "换行", "回车换行", "空字符串", "空值"],
                ["上海,杭州", '她说"你好"', "第一行\n第二行", "第一行\r\n第二行", "", ""],
            ]
            destination = root / "special-characters.csv"
            with SQLiteReader(database) as reader:
                self.assertEqual(QueryRunner(reader).export(sql, destination, format="csv"), 1)
            with destination.open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual(list(csv.reader(handle)), expected_rows)

            client = create_app(database).test_client()
            with client.post("/query.csv", json={"sql": sql}) as response:
                self.assertEqual(response.status_code, 200, response.get_json())
                document = response.get_data().decode("utf-8-sig")
                self.assertEqual(list(csv.reader(io.StringIO(document, newline=""))), expected_rows)

    def test_csv_header_option_preserves_all_rows_and_empty_results(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "同事.sqlite"
            make_database(database)
            original_database = database.read_bytes()

            with SQLiteReader(database) as reader:
                runner = QueryRunner(reader)
                for include_header in (True, False):
                    for row_count in (604, 0):
                        with self.subTest(include_header=include_header, row_count=row_count):
                            destination = root / f"结果-{include_header}-{row_count}.csv"
                            self.assertEqual(
                                runner.export(
                                    SQL, destination, format="csv",
                                    parameters={"上限": row_count}, include_header=include_header,
                                ),
                                row_count,
                            )
                            with destination.open(encoding="utf-8-sig", newline="") as handle:
                                rows = list(csv.reader(handle))
                            expected_rows = []
                            if row_count:
                                expected_rows = [
                                    ["1", "林小雨", "来自上海\n第二行 | <同事>"],
                                    ["2", "周宁", ""],
                                    *[[str(number), f"同事{number}", f"记录 {number}"]
                                      for number in range(3, 605)],
                                ]
                            if include_header:
                                expected_rows.insert(0, ["编号", "姓名", "备注"])
                            self.assertEqual(rows, expected_rows)

            self.assertEqual(database.read_bytes(), original_database)

    def test_csv_header_option_does_not_remove_other_formats_columns(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "同事.sqlite"
            make_database(database)

            with SQLiteReader(database) as reader:
                runner = QueryRunner(reader)
                for output_format, suffix in (("json", ".json"), ("markdown", ".md"), ("html", ".html")):
                    with self.subTest(format=output_format):
                        destination = root / f"结果{suffix}"
                        self.assertEqual(
                            runner.export(
                                SQL, destination, format=output_format,
                                parameters={"上限": 2}, include_header=False,
                            ),
                            2,
                        )
                        document = destination.read_text(encoding="utf-8")
                        if output_format == "markdown":
                            self.assertTrue(document.startswith("| 编号 | 姓名 | 备注 |\n"))
                            self.assertIn("| 2 | 周宁 | NULL |", document)
                        else:
                            if output_format == "html":
                                marker = '<script id="result-data" type="application/json">'
                                self.assertIn(marker, document)
                                document = document.partition(marker)[2].partition("</script>")[0]
                            data = json.loads(document)
                            self.assertEqual(data["columns"], ["编号", "姓名", "备注"])
                            self.assertEqual(data["rows"][1], [2, "周宁", None])
                            self.assertEqual(len(data["rows"]), 2)

    def test_csv_and_json_exports_encode_blob_values_consistently(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "binary.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE payloads (payload BLOB, empty_payload BLOB)")
                connection.execute("INSERT INTO payloads VALUES (X'00FF', X'')")

            with SQLiteReader(database) as reader:
                runner = QueryRunner(reader)
                csv_path = root / "payloads.csv"
                json_path = root / "payloads.json"
                sql = "SELECT payload, empty_payload FROM payloads"

                self.assertEqual(runner.export(sql, csv_path, format="csv"), 1)
                self.assertEqual(runner.export(sql, json_path, format="json"), 1)

            with csv_path.open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual(list(csv.reader(handle)), [["payload", "empty_payload"], ["00ff", ""]])
            document = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(document["columns"], ["payload", "empty_payload"])
            self.assertEqual(
                document["rows"],
                [[
                    {"$type": "blob", "base64": "AP8="},
                    {"$type": "blob", "base64": ""},
                ]],
            )
            self.assertEqual(document["metadata"]["row_count"], 1)
            self.assertIsNotNone(datetime.fromisoformat(document["metadata"]["generated_at"]).tzinfo)

    def test_streams_all_formats_and_preserves_empty_chinese_and_markdown_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "同事.sqlite"
            make_database(database)
            parameters = {"上限": 604}

            with SQLiteReader(database) as reader:
                runner = QueryRunner(reader)
                first_page = runner.run(SQL, page=1, page_size=7, parameters=parameters)
                self.assertEqual(first_page.columns, ["编号", "姓名", "备注"])
                self.assertEqual(len(first_page.rows), 7)
                self.assertTrue(first_page.has_more)
                preview = runner.export_preview(SQL, parameters=parameters)
                self.assertEqual(preview, {"columns": ["编号", "姓名", "备注"], "row_count": 604})

                exported: dict[str, Path] = {}
                for output_format, suffix in (("csv", ".csv"), ("json", ".json"), ("markdown", ".md")):
                    destination = root / f"完整结果{suffix}"
                    self.assertEqual(
                        runner.export(SQL, destination, format=output_format, parameters=parameters),
                        604,
                    )
                    exported[output_format] = destination

                with exported["csv"].open(encoding="utf-8-sig", newline="") as handle:
                    rows = list(csv.reader(handle))
                self.assertEqual(rows[0], ["编号", "姓名", "备注"])
                self.assertEqual(rows[1], ["1", "林小雨", "来自上海\n第二行 | <同事>"])
                self.assertEqual(rows[2], ["2", "周宁", ""])
                self.assertEqual(len(rows), 605)

                document = json.loads(exported["json"].read_text(encoding="utf-8"))
                self.assertEqual(document["columns"], ["编号", "姓名", "备注"])
                self.assertEqual(document["rows"][0], [1, "林小雨", "来自上海\n第二行 | <同事>"])
                self.assertEqual(document["rows"][1], [2, "周宁", None])
                self.assertEqual(len(document["rows"]), 604)
                self.assertEqual(document["metadata"]["row_count"], 604)
                self.assertIsNotNone(datetime.fromisoformat(document["metadata"]["generated_at"]).tzinfo)

                markdown = exported["markdown"].read_text(encoding="utf-8")
                self.assertIn("| 编号 | 姓名 | 备注 |", markdown)
                self.assertIn(r"第二行 \| &lt;同事&gt;", markdown)
                self.assertIn("| 2 | 周宁 | NULL |", markdown)
                self.assertEqual(markdown.count("\n"), 606)

                empty_sql = 'SELECT "姓名" AS "中文列名", "备注" FROM "同事" WHERE 0'
                self.assertEqual(
                    runner.export_preview(empty_sql),
                    {"columns": ["中文列名", "备注"], "row_count": 0},
                )
                for output_format, path in exported.items():
                    destination = root / f"空结果{path.suffix}"
                    self.assertEqual(runner.export(empty_sql, destination, format=output_format), 0)
                    if output_format == "csv":
                        with destination.open(encoding="utf-8-sig", newline="") as handle:
                            self.assertEqual(list(csv.reader(handle)), [["中文列名", "备注"]])
                    elif output_format == "json":
                        document = json.loads(destination.read_text(encoding="utf-8"))
                        self.assertEqual(document["columns"], ["中文列名", "备注"])
                        self.assertEqual(document["rows"], [])
                        self.assertEqual(document["metadata"]["row_count"], 0)
                        self.assertIsNotNone(datetime.fromisoformat(document["metadata"]["generated_at"]).tzinfo)
                    else:
                        self.assertIn("| 中文列名 | 备注 |", destination.read_text(encoding="utf-8"))

    def test_web_and_cli_preview_and_export_real_files_in_all_formats(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "同事.sqlite"
            make_database(database)
            parameters = {"上限": 3}
            client = create_app(database).test_client()

            for output_format, suffix, download_url in (
                ("csv", ".csv", "/query.csv"),
                ("json", ".json", "/query.json"),
                ("markdown", ".md", "/query.md"),
            ):
                preview = client.post(
                    "/api/query/export-preview",
                    json={"sql": SQL, "parameters": parameters, "format": output_format},
                )
                self.assertEqual(preview.status_code, 200, preview.get_json())
                self.assertEqual(preview.get_json()["sql"], SQL)
                self.assertEqual(preview.get_json()["columns"], ["编号", "姓名", "备注"])
                self.assertEqual(preview.get_json()["row_count"], 3)
                self.assertEqual(preview.get_json()["filename"], f"query{suffix}")

                response = client.post(download_url, json={"sql": SQL, "parameters": parameters})
                self.assertEqual(response.status_code, 200, response.get_json())
                body = response.get_data(as_text=True)
                response.close()
                if output_format == "csv":
                    rows = list(csv.reader(io.StringIO(body.lstrip("\ufeff"), newline="")))
                    self.assertEqual(rows[0], ["编号", "姓名", "备注"])
                    self.assertEqual(rows[1], ["1", "林小雨", "来自上海\n第二行 | <同事>"])
                    self.assertEqual(rows[2], ["2", "周宁", ""])
                    self.assertEqual(len(rows), 4)
                elif output_format == "json":
                    data = json.loads(body)
                    self.assertEqual(data["columns"], ["编号", "姓名", "备注"])
                    self.assertEqual(data["rows"], [[1, "林小雨", "来自上海\n第二行 | <同事>"], [2, "周宁", None], [3, "同事3", "记录 3"]])
                else:
                    self.assertIn(r"第二行 \| &lt;同事&gt;", body)
                    self.assertEqual(body.count("\n"), 5)

            environment = os.environ.copy()
            environment["PYTHONPATH"] = os.pathsep.join(
                part for part in (str(Path(__file__).resolve().parents[1] / "src"), environment.get("PYTHONPATH", "")) if part
            )
            environment["SQLITE_SCOUT_DATA_DIR"] = str(root / "app-data")
            for output_format, suffix in (("csv", ".csv"), ("json", ".json"), ("markdown", ".md")):
                destination = root / f"cli-export{suffix}"
                command = [
                    sys.executable, "-m", "sqlite_scout", "query", str(database), SQL,
                    "--param", "上限=3", "--export", str(destination), "--format", output_format,
                ]
                result = subprocess.run(command, env=environment, capture_output=True, text=True, check=True)
                self.assertIn("当前查询：", result.stdout)
                self.assertIn("共 3 行", result.stdout)
                self.assertIn(destination.name, result.stdout)
                self.assertIn(str(destination.resolve()), result.stdout)
                if output_format == "csv":
                    with destination.open(encoding="utf-8-sig", newline="") as handle:
                        self.assertEqual(list(csv.reader(handle))[2], ["2", "周宁", ""])
                elif output_format == "json":
                    self.assertEqual(
                        json.loads(destination.read_text(encoding="utf-8"))["rows"][1], [2, "周宁", None]
                    )
                else:
                    self.assertIn("| 2 | 周宁 | NULL |", destination.read_text(encoding="utf-8"))

            legacy_path = root / "legacy.csv"
            subprocess.run(
                [sys.executable, "-m", "sqlite_scout", "query", str(database), SQL,
                 "--param", "上限=3", "--csv", str(legacy_path)],
                env=environment, capture_output=True, text=True, check=True,
            )
            with legacy_path.open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual(len(list(csv.reader(handle))), 4)


if __name__ == "__main__":
    unittest.main()
