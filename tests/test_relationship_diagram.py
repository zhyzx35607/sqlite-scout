"""表关系图的 CLI 和只读网页功能烟测。"""

import contextlib
import hashlib
import io
import os
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from sqlite_scout.cli import main
from sqlite_scout.db import SQLiteReader
from sqlite_scout.relationship_diagram import build_diagram, render_html, render_svg
from sqlite_scout.web import create_app


def create_related_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(
            """
            CREATE TABLE customers (
                customer_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                normalized_name TEXT GENERATED ALWAYS AS (lower(name)) STORED
            );
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
                placed_at TEXT
            );
            CREATE TABLE order_items (
                order_id INTEGER NOT NULL REFERENCES orders(order_id),
                item_no INTEGER NOT NULL,
                sku TEXT NOT NULL,
                PRIMARY KEY (order_id, item_no)
            );
            """
        )


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RelationshipDiagramTests(unittest.TestCase):
    def test_cli_exports_and_read_only_web_page_show_real_foreign_keys(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "orders.sqlite3"
            create_related_database(database)
            original_digest = file_digest(database)

            with SQLiteReader(database) as reader:
                self.assertEqual(reader.connection.execute("PRAGMA query_only").fetchone()[0], 1)
                diagram = build_diagram(reader.connection)

            tables = {table["name"]: table for table in diagram["tables"]}
            self.assertEqual(tables["order_items"]["primary_key"], ["order_id", "item_no"])
            self.assertIn("normalized_name", [field["name"] for field in tables["customers"]["fields"]])
            self.assertEqual(
                [(relation["from_table"], relation["to_table"], relation["columns"]) for relation in diagram["relationships"]],
                [
                    ("order_items", "orders", [{"from": "order_id", "to": "order_id"}]),
                    ("orders", "customers", [{"from": "customer_id", "to": "customer_id"}]),
                ],
            )

            html_path = root / "relationship.html"
            svg_path = root / "relationship.svg"
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(
                    main(["关系图", str(database), "--html", str(html_path), "--table", "orders"]),
                    0,
                )
                self.assertEqual(main(["关系图", str(database), "--svg", str(svg_path)]), 0)

            html_document = html_path.read_text(encoding="utf-8")
            svg_document = svg_path.read_text(encoding="utf-8")
            self.assertRegex(
                html_document,
                r'<details\b(?=[^>]*\bdata-table-name="orders")(?=[^>]*\bopen(?:\s|=|>))[^>]*>',
            )
            self.assertIn("<svg", html_document)
            self.assertIn("table-detail-", html_document)
            self.assertIn("order_items", html_document)
            self.assertIn("customer_id → customer_id", svg_document)
            self.assertIn("order_id → order_id", svg_document)
            self.assertIn("主键", svg_document)
            self.assertIn("外键", svg_document)

            browser = create_app(database).test_client()
            response = browser.get("/relationship-diagram/")
            self.assertEqual(response.status_code, 200)
            page = response.get_data(as_text=True)
            self.assertIn("table-node", page)
            self.assertIn('id="table-detail-', page)
            self.assertIn('role="group"', page)
            self.assertIn("customer_id", page)
            self.assertIn("order_items", page)

            focused_diagram = browser.get("/relationship-diagram/?table=orders")
            self.assertEqual(focused_diagram.status_code, 200)
            focused_page = focused_diagram.get_data(as_text=True)
            self.assertRegex(
                focused_page,
                r'<details\b(?=[^>]*\bdata-table-name="orders")(?=[^>]*\bopen(?:\s|=|>))[^>]*>',
            )
            self.assertIn('href="/?table=orders"', focused_page)

            table_page = browser.get("/?table=orders")
            self.assertEqual(table_page.status_code, 200)
            self.assertRegex(
                table_page.get_data(as_text=True),
                r'<a\b(?=[^>]*\bid="open-relationship-diagram")(?=[^>]*\bhref="/schema-diagram/\?table=orders")[^>]*>',
            )
            self.assertEqual(file_digest(database), original_digest)

    def test_cli_refuses_to_export_over_a_hard_link_to_the_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "orders.sqlite3"
            alias = root / "database-alias.sqlite3"
            create_related_database(database)
            os.link(database, alias)
            original_digest = file_digest(database)

            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                status = main(["关系图", str(database), "--svg", str(alias)])

            self.assertEqual(status, 2)
            self.assertIn("不能覆盖源数据库文件", errors.getvalue())
            self.assertTrue(os.path.samefile(database, alias))
            self.assertEqual(file_digest(database), original_digest)

    def test_composite_implicit_foreign_key_and_quoted_script_table_name(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "特殊名称.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    '''
                    CREATE TABLE "货架""</script>" (
                        "货架编号" TEXT NOT NULL,
                        "租户编号" TEXT NOT NULL,
                        PRIMARY KEY ("租户编号", "货架编号")
                    );
                    CREATE TABLE "储位" (
                        "行号" INTEGER PRIMARY KEY,
                        "货架" TEXT NOT NULL,
                        "租户" TEXT NOT NULL,
                        FOREIGN KEY ("租户", "货架") REFERENCES "货架""</script>"
                    );
                    '''
                )

            with SQLiteReader(database) as reader:
                diagram = build_diagram(reader.connection)

            self.assertEqual(
                diagram["relationships"][0]["columns"],
                [
                    {"from": "租户", "to": "租户编号"},
                    {"from": "货架", "to": "货架编号"},
                ],
            )
            svg = render_svg(diagram)
            ET.fromstring(svg)
            document = render_html(diagram)
            self.assertIn("货架&quot;&lt;/script&gt;", document)
            self.assertEqual(document.count("</script>"), 1)


if __name__ == "__main__":
    unittest.main()
