"""两个真实 SQLite 文件的结构比较及网页导出冒烟测试。"""

import contextlib
import csv
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.cli import main
from sqlite_scout.schema_compare import compare_databases, format_report
from sqlite_scout.web import create_app


def create_databases(directory: Path) -> tuple[Path, Path]:
    before = directory / "before.sqlite"
    after = directory / "after.sqlite"
    with sqlite3.connect(before) as connection:
        connection.executescript(
            """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, active INTEGER, legacy_code CHAR(8));
            CREATE INDEX idx_customers_name ON customers(name);
            CREATE TABLE retired_orders (id INTEGER PRIMARY KEY);
            """
        )
    with sqlite3.connect(after) as connection:
        connection.executescript(
            """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, active INTEGER, name VARCHAR(80), email TEXT);
            CREATE UNIQUE INDEX idx_customers_email ON customers(email);
            CREATE TABLE new_orders (id INTEGER PRIMARY KEY, total DECIMAL(10, 2));
            """
        )
    return before, after


def database_hash(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


class SchemaCompareSmokeTests(unittest.TestCase):
    def test_cli_and_web_compare_real_schemas_and_export_reports(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sqlite-scout-schema-compare-test-") as temporary_directory:
            root = Path(temporary_directory)
            before, after = create_databases(root)
            before_hash, after_hash = database_hash(before), database_hash(after)

            cli_csv = root / "schema.csv"
            cli_html = root / "schema.html"
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(
                    main([
                        "schema-compare", str(before), str(after),
                        "--csv", str(cli_csv), "--html", str(cli_html),
                    ]),
                    0,
                )
            self.assertIn("customers", output.getvalue())
            self.assertIn("new_orders", output.getvalue())
            self.assertIn("idx_customers_email", cli_html.read_text(encoding="utf-8"))
            with cli_csv.open(encoding="utf-8-sig", newline="") as handle:
                csv_text = "\n".join(",".join(row) for row in csv.reader(handle))
            for changed_name in (
                "new_orders", "retired_orders", "legacy_code", "email", "name",
                "TEXT", "VARCHAR(80)", "idx_customers_name", "idx_customers_email",
            ):
                self.assertIn(changed_name, csv_text)

            app = create_app(before)
            app.testing = True
            client = app.test_client()
            page = client.get("/schema-compare/")
            self.assertEqual(page.status_code, 200)
            self.assertIn("before".encode(), page.data)
            self.assertIn(b'id="change-filter"', page.data)
            self.assertIn(b'data-catalog-url="/schema-compare/catalog/"', page.data)

            def upload(endpoint: str):
                with before.open("rb") as before_file, after.open("rb") as after_file:
                    return client.post(
                        endpoint,
                        data={
                            "before": (before_file, before.name),
                            "after": (after_file, after.name),
                        },
                        content_type="multipart/form-data",
                    )

            compared = upload("/schema-compare/api/compare")
            self.assertEqual(compared.status_code, 200, compared.get_data(as_text=True))
            result = compared.get_json()
            self.assertIsInstance(result, dict)
            comparison_id = result["comparison_id"]
            table_changes = {table["name"]: table for table in result["tables"]}
            self.assertIn("new_orders", table_changes)
            self.assertIn("retired_orders", table_changes)
            customers = table_changes["customers"]
            self.assertIn("legacy_code", [change["name"] for change in customers["column_changes"]])
            self.assertIn("email", [change["name"] for change in customers["column_changes"]])
            changed_indexes = [change["name"] for change in customers["index_changes"]]
            self.assertIn("idx_customers_name", changed_indexes)
            self.assertIn("idx_customers_email", changed_indexes)
            name_change = next(change for change in customers["column_changes"] if change["name"] == "name")
            self.assertEqual(name_change["before"]["type"], "TEXT")
            self.assertEqual(name_change["after"]["type"], "VARCHAR(80)")
            self.assertEqual(
                customers["column_order_change"],
                {"before": ["id", "name", "active"], "after": ["id", "active", "name"]},
            )

            before_name = client.get(
                f"/schema-compare/catalog/{comparison_id}/before",
                query_string={"table": "customers", "kind": "column", "item": "name"},
            )
            after_name = client.get(
                f"/schema-compare/catalog/{comparison_id}/after",
                query_string={"table": "customers", "kind": "column", "item": "name"},
            )
            self.assertEqual(before_name.status_code, 200, before_name.get_data(as_text=True))
            self.assertEqual(after_name.status_code, 200, after_name.get_data(as_text=True))
            self.assertIn("TEXT", before_name.get_data(as_text=True))
            self.assertIn("VARCHAR(80)", after_name.get_data(as_text=True))
            self.assertIn(b'id="catalog-target" class="catalog-focus"', after_name.data)
            self.assertNotIn(str(root), after_name.get_data(as_text=True))

            before_index = client.get(
                f"/schema-compare/catalog/{comparison_id}/before",
                query_string={"table": "customers", "kind": "index", "item": "idx_customers_name"},
            )
            after_index = client.get(
                f"/schema-compare/catalog/{comparison_id}/after",
                query_string={"table": "customers", "kind": "index", "item": "idx_customers_email"},
            )
            self.assertEqual(before_index.status_code, 200, before_index.get_data(as_text=True))
            self.assertEqual(after_index.status_code, 200, after_index.get_data(as_text=True))
            self.assertIn("idx_customers_name", before_index.get_data(as_text=True))
            self.assertNotIn("idx_customers_email", before_index.get_data(as_text=True))
            self.assertIn("idx_customers_email", after_index.get_data(as_text=True))
            self.assertNotIn("idx_customers_name", after_index.get_data(as_text=True))
            missing_comparison = client.get(f"/schema-compare/catalog/unknown/after?table=customers")
            self.assertEqual(missing_comparison.status_code, 404)
            self.assertEqual(client.get(f"/schema-compare/catalog/{comparison_id}/other").status_code, 404)
            self.assertEqual(
                client.get(f"/schema-compare/catalog/{comparison_id}/after?table=retired_orders").status_code,
                404,
            )
            # 新一轮上传不能覆盖已有快照，不同应用实例也不能读取该快照。
            newer = upload("/schema-compare/api/compare").get_json()
            self.assertNotEqual(newer["comparison_id"], comparison_id)
            self.assertEqual(client.get(f"/schema-compare/catalog/{comparison_id}/before").status_code, 200)
            self.assertEqual(
                create_app(before).test_client().get(f"/schema-compare/catalog/{comparison_id}/before").status_code,
                404,
            )

            report = upload("/schema-compare/api/report")
            self.assertEqual(report.status_code, 200)
            self.assertIn("new_orders", report.get_data(as_text=True))
            csv_response = upload("/schema-compare/api/csv")
            self.assertEqual(csv_response.status_code, 200)
            web_csv = csv_response.get_data(as_text=True)
            for changed_name in ("legacy_code", "email", "idx_customers_name", "idx_customers_email", "VARCHAR(80)"):
                self.assertIn(changed_name, web_csv)

            self.assertEqual(database_hash(before), before_hash)
            self.assertEqual(database_hash(after), after_hash)

    def test_generated_column_expression_changes_are_reported(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sqlite-scout-generated-column-test-") as temporary_directory:
            root = Path(temporary_directory)
            before = root / "before.sqlite"
            after = root / "after.sqlite"
            with sqlite3.connect(before) as connection:
                connection.execute(
                    "CREATE TABLE orders (amount INTEGER, taxed INTEGER AS (amount * 2) STORED)"
                )
            with sqlite3.connect(after) as connection:
                connection.execute(
                    "CREATE TABLE orders (amount INTEGER, taxed INTEGER AS (amount * 3) STORED)"
                )

            result = compare_databases(before, after)
            table = result["tables"][0]
            self.assertEqual(table["status"], "字段变化")
            changed_column = table["column_changes"][0]
            self.assertEqual(changed_column["name"], "taxed")
            self.assertEqual(changed_column["before"]["generated_expression"], "amount * 2")
            self.assertEqual(changed_column["after"]["generated_expression"], "amount * 3")
            report = format_report(result)
            self.assertIn("生成式 (amount * 2)", report)
            self.assertIn("生成式 (amount * 3)", report)


if __name__ == "__main__":
    unittest.main()
