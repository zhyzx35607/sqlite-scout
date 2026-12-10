"""数据库结构说明书的真实 SQLite CLI 冒烟测试。"""

import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.db import SQLiteReader
from sqlite_scout.web import create_app


class SchemaCatalogSmokeTests(unittest.TestCase):
    def test_cli_exports_searchable_markdown_without_writing_database(self) -> None:
        workspace = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(dir=workspace, prefix=".schema-catalog-test-") as temporary_directory:
            root = Path(temporary_directory)
            database = root / "shop.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    """
                    CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT NOT NULL);
                    CREATE UNIQUE INDEX idx_customers_email ON customers(email);
                    CREATE TABLE orders (
                        id INTEGER PRIMARY KEY,
                        customer_id INTEGER NOT NULL REFERENCES customers(id),
                        total NUMERIC NOT NULL
                    );
                    CREATE INDEX idx_orders_customer_id ON orders(customer_id);
                    """
                )
            original_digest = hashlib.sha256(database.read_bytes()).digest()
            environment = os.environ.copy()
            source_path = str(workspace / "src")
            environment["PYTHONPATH"] = os.pathsep.join(
                part for part in (source_path, environment.get("PYTHONPATH", "")) if part
            )

            markdown_path = root / "schema.md"
            exported = subprocess.run(
                [sys.executable, "-m", "sqlite_scout", "catalog", str(database), "--markdown", str(markdown_path)],
                cwd=workspace,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(exported.returncode, 0, exported.stderr)
            markdown = markdown_path.read_text(encoding="utf-8")
            for expected in (
                "# SQLite 数据库结构说明",
                "## 表：customers",
                "## 表：orders",
                "| email | TEXT |",
                "| total | NUMERIC |",
                "idx_customers_email",
                "idx_orders_customer_id",
                "orders.customer_id",
                "customers.id",
            ):
                self.assertIn(expected, markdown)

            for query, expected in (("email", "customers"), ("orders", "customer_id")):
                searched = subprocess.run(
                    [sys.executable, "-m", "sqlite_scout", "catalog", str(database), "--search", query, "--markdown", "-"],
                    cwd=workspace,
                    env=environment,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(searched.returncode, 0, searched.stderr)
                self.assertIn(expected, searched.stdout)

            client = create_app(database).test_client()
            page = client.get("/schema-catalog/?q=email")
            self.assertEqual(page.status_code, 200)
            self.assertIn("customers", page.get_data(as_text=True))
            self.assertIn("email", page.get_data(as_text=True))
            download = client.get("/schema-catalog/markdown")
            self.assertEqual(download.status_code, 200)
            self.assertEqual(download.mimetype, "text/markdown")
            self.assertIn("orders.customer_id", download.get_data(as_text=True))

            with SQLiteReader(database) as reader:
                self.assertEqual(reader.connection.execute("PRAGMA query_only").fetchone()[0], 1)
                with self.assertRaises(sqlite3.OperationalError):
                    reader.connection.execute("CREATE TABLE write_probe (id INTEGER)")
            self.assertEqual(hashlib.sha256(database.read_bytes()).digest(), original_digest)


if __name__ == "__main__":
    unittest.main()
