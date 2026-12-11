"""用真实 SQLite 文件验证数据库结构图元数据、页面和导出。"""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from html import unescape
from pathlib import Path
from urllib.parse import quote

from sqlite_scout.schema_diagram import build_diagram, render_html, render_svg
from sqlite_scout.web import create_app


ROOT = Path(__file__).resolve().parents[1]


def create_database(path: Path, *, foreign_keys: bool = True) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            CREATE UNIQUE INDEX idx_customers_name ON customers(name);
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES customers(id),
                total NUMERIC NOT NULL
            );
            CREATE INDEX idx_orders_customer ON orders(customer_id);
            CREATE TABLE import_notes (source TEXT, note TEXT);
            """
            if foreign_keys
            else """
                CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, total NUMERIC);
                CREATE TABLE import_notes (source TEXT, note TEXT);
            """
        )


class SchemaDiagramTests(unittest.TestCase):
    def test_relationship_links_resolve_declared_foreign_key_target_case(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary_directory:
            database = Path(temporary_directory) / "mixed-case.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    """
                    CREATE TABLE Parent (id INTEGER PRIMARY KEY);
                    CREATE TABLE Child (parent_id INTEGER REFERENCES parent(id));
                    """
                )
                diagram = build_diagram(connection)

            self.assertEqual(diagram["relationships"][0]["to_table"], "parent")
            browser = create_app(database).test_client()
            web_page = browser.get("/schema-diagram/")
            self.assertEqual(web_page.status_code, 200)
            for document in (render_html(diagram), web_page.get_data(as_text=True)):
                relations = re.search(r'<ul class="relations">.*?</ul>', document)
                self.assertIsNotNone(relations)
                links = ET.fromstring(relations.group()).findall(".//a")
                self.assertEqual([link.attrib["href"] for link in links], ["/?table=Child", "/?table=Parent"])
                parent_page = browser.get(links[1].attrib["href"])
                self.assertEqual(parent_page.status_code, 200)
                self.assertIn(
                    'class="table-item active" data-table="Parent"',
                    parent_page.get_data(as_text=True),
                )

    def test_unicode_names_keep_distinct_edges_and_focus_with_ascii_case_matching(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary_directory:
            database = Path(temporary_directory) / "unicode.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    '''
                    CREATE TABLE "SS" (id INTEGER PRIMARY KEY);
                    CREATE TABLE "ß" (id INTEGER PRIMARY KEY);
                    CREATE TABLE item (parent INTEGER REFERENCES ss(id));
                    '''
                )
                diagram = build_diagram(connection)

            svg = ET.fromstring(render_svg(diagram))
            namespace = "{http://www.w3.org/2000/svg}"
            target = next(
                node.find(f"{namespace}rect")
                for node in svg.iter(f"{namespace}g")
                if node.attrib.get("data-table-name") == "SS"
            )
            edge = next(node for node in svg if "marker-end" in node.attrib)
            self.assertEqual(
                [float(value) for value in edge.attrib["d"].split()[-2:]],
                [float(target.attrib["x"]) + float(target.attrib["width"]) * 0.28,
                 float(target.attrib["y"]) - 2],
            )

            browser = create_app(database).test_client()
            for requested, expected in (("ß", "ß"), ("ss", "SS")):
                with self.subTest(table=requested):
                    page = browser.get("/schema-diagram/", query_string={"table": requested})
                    self.assertEqual(page.status_code, 200)
                    for document in (page.get_data(as_text=True), render_html(diagram, focus_table=requested)):
                        self.assertEqual(
                            re.findall(r'<details[^>]*data-table-name="([^"]+)" open>', document),
                            [expected],
                        )
            self.assertEqual(
                browser.get("/schema-diagram/", query_string={"table": "ẞ"}).status_code,
                404,
            )
            with self.assertRaises(ValueError):
                render_html(diagram, focus_table="ẞ")

    def test_metadata_includes_indexes_foreign_keys_and_independent_tables(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary_directory:
            database = Path(temporary_directory) / "shop.sqlite3"
            create_database(database)
            with sqlite3.connect(database) as connection:
                diagram = build_diagram(connection)

            tables = {table["name"]: table for table in diagram["tables"]}
            self.assertEqual(len(diagram["relationships"]), 1)
            self.assertEqual(diagram["relationships"][0]["from_table"], "orders")
            self.assertEqual(diagram["relationships"][0]["to_table"], "customers")
            self.assertFalse(tables["customers"]["independent"])
            self.assertFalse(tables["orders"]["independent"])
            self.assertTrue(tables["import_notes"]["independent"])
            self.assertTrue(tables["customers"]["indexes"][0]["unique"])
            self.assertEqual(
                [index["name"] for index in tables["orders"]["indexes"]],
                ["idx_orders_customer"],
            )
            self.assertEqual(
                tables["orders"]["indexes"][0]["columns"][0]["name"],
                "customer_id",
            )

    def test_cli_exports_svg_and_html_and_web_opens_linked_and_no_fk_tables(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary_directory:
            root = Path(temporary_directory)
            database = root / "shop.sqlite3"
            create_database(database)
            environment = os.environ.copy()
            source_path = str(ROOT / "src")
            environment["PYTHONPATH"] = os.pathsep.join(
                part for part in (source_path, environment.get("PYTHONPATH", "")) if part
            )

            svg_path = root / "schema #1.svg"
            exported_svg = subprocess.run(
                [sys.executable, "-m", "sqlite_scout", "schema-diagram", str(database), "--svg", str(svg_path)],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(exported_svg.returncode, 0, exported_svg.stderr)
            svg = svg_path.read_text(encoding="utf-8")
            svg_document = ET.fromstring(svg)
            self.assertEqual(svg_document.tag.rsplit("}", 1)[-1], "svg")
            self.assertIn("import_notes", svg)
            self.assertIn("customer_id", svg)
            self.assertIn("idx_orders_customer", svg)

            html_path = root / "offline #1.html"
            exported_html = subprocess.run(
                [sys.executable, "-m", "sqlite_scout", "schema-diagram", str(database), "--html", str(html_path), "--table", "orders"],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(exported_html.returncode, 0, exported_html.stderr)
            document = html_path.read_text(encoding="utf-8")
            for expected in ("idx_orders_customer", "import_notes", "customer_id", "搜索", "放大", "缩小"):
                self.assertIn(expected, document)
            self.assertFalse(html_path.with_suffix(".svg").exists())
            self.assertIn('data-export="svg" download="offline #1.svg"', document)
            self.assertIn('data-export="html" download="offline #1.html"', document)
            self.assertIn('href="offline%20%231.svg"', document)
            self.assertIn('href="offline%20%231.html"', document)

            browser = create_app(database).test_client()
            page = browser.get("/schema-diagram/")
            self.assertEqual(page.status_code, 200)
            html = page.get_data(as_text=True)
            for expected in ("idx_orders_customer", "import_notes", "table=orders", "query-panel"):
                self.assertIn(expected, html)
            self.assertIn('href="../schema-diagram.svg"', html)
            self.assertIn('href="../schema-diagram.html"', html)
            self.assertEqual(browser.get("/schema-diagram.svg").status_code, 200)
            exported_page = browser.get("/schema-diagram.html")
            self.assertEqual(exported_page.status_code, 200)
            exported_document = exported_page.get_data(as_text=True)
            export_stem = quote("shop-结构图", safe="")
            self.assertIn(f'href="{export_stem}.svg"', exported_document)
            self.assertIn(f'href="{export_stem}.html"', exported_document)

            links = {
                link.attrib["aria-label"]: link.attrib["href"]
                for link in svg_document.iter("{http://www.w3.org/2000/svg}a")
            }
            self.assertEqual(browser.get(links["浏览 orders 表数据"]).status_code, 200)
            sql_page = browser.get(links["在 SQL 编辑器中查询 orders"])
            self.assertEqual(sql_page.status_code, 200)
            self.assertIn(
                'SELECT * FROM "orders" LIMIT 100;',
                unescape(sql_page.get_data(as_text=True)),
            )

            independent_db = root / "independent.sqlite3"
            create_database(independent_db, foreign_keys=False)
            independent_browser = create_app(independent_db).test_client()
            independent_page = independent_browser.get("/schema-diagram/")
            self.assertEqual(independent_page.status_code, 200)
            independent_html = independent_page.get_data(as_text=True)
            for table_name in ("customers", "orders", "import_notes"):
                self.assertIn(table_name, independent_html)
            self.assertIn("没有显式外键关系", independent_html)
            independent_svg = independent_browser.get("/schema-diagram.svg")
            self.assertEqual(independent_svg.status_code, 200)
            independent_labels = [
                element.text
                for element in ET.fromstring(independent_svg.data).iter()
                if element.attrib.get("class") == "independent"
            ]
            self.assertEqual(independent_labels, ["独立表 · 无外键"] * 3)


if __name__ == "__main__":
    unittest.main()
