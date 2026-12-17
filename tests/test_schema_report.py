"""Schema report rendering, CLI, and web behavior using real SQLite files."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.data_dictionary import describe_database, render_markdown, render_mermaid
from sqlite_scout.web import create_app


ROOT = Path(__file__).resolve().parents[1]


def _identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _create_database(path: Path, *, empty: bool = False) -> str | None:
    parent = '父"表</script>'
    with sqlite3.connect(path) as connection:
        if empty:
            return None
        connection.execute(
            f'''CREATE TABLE {_identifier(parent)} (
                "租户" TEXT NOT NULL,
                "编号" INTEGER NOT NULL,
                PRIMARY KEY ("租户", "编号")
            ) WITHOUT ROWID'''
        )
        connection.executescript(
            """
            CREATE TABLE buyers (id INTEGER PRIMARY KEY, display_name TEXT);
            CREATE TABLE sellers (id INTEGER PRIMARY KEY);
            CREATE TABLE invoices (
                id INTEGER PRIMARY KEY,
                tenant_ref TEXT,
                code_ref INTEGER,
                buyer_id INTEGER,
                seller_id INTEGER,
                FOREIGN KEY (tenant_ref, code_ref) REFERENCES "父""表</script>",
                FOREIGN KEY (buyer_id) REFERENCES buyers(id),
                FOREIGN KEY (seller_id) REFERENCES sellers(id)
            );
            CREATE INDEX idx_invoices_parent ON invoices(tenant_ref, code_ref);
            CREATE UNIQUE INDEX uq_invoices_buyer ON invoices(buyer_id);
            CREATE TABLE nullable_text_pk (code TEXT PRIMARY KEY);
            INSERT INTO nullable_text_pk VALUES (NULL);
            """
        )
    return parent


def _column_row(markdown: str, table_name: str, column_name: str) -> str:
    heading = f"## 表：{table_name}"
    table_section = markdown.split(heading, 1)[1].split("\n## 表：", 1)[0]
    return next(
        line
        for line in table_section.splitlines()
        if re.match(rf"\|\s*{re.escape(column_name)}\s*\|", line)
    )


def _run_cli(
    database: Path,
    *arguments: str,
    command: str = "schema-report",
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    return subprocess.run(
        [sys.executable, "-m", "sqlite_scout", command, str(database), *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


class SchemaReportTests(unittest.TestCase):
    def test_renderers_preserve_composite_foreign_keys_and_safe_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "schema.sqlite3"
            parent = _create_database(database)
            catalog = describe_database(database)

            mermaid = render_mermaid(catalog)
            self.assertTrue(mermaid.startswith("erDiagram"))
            self.assertIn("父", mermaid)
            self.assertIn("租户", mermaid)
            self.assertNotIn("</script>", mermaid.casefold())
            self.assertRegex(mermaid, r"\bPK\b")
            self.assertRegex(mermaid, r"\bFK\b")
            self.assertRegex(mermaid, r"\bUK\b")

            edge_lines = [line for line in mermaid.splitlines() if "--" in line]
            self.assertEqual(len(edge_lines), 3)
            self.assertFalse(
                any(
                    re.search(r"(?:\|\||\|o|o\{|\|\{|\}o|\}\|)\s*--\s*(?:\|\||\|o|o\{|\|\{|\}o|\}\|)", line)
                    for line in edge_lines
                ),
                "foreign keys must not imply unrecorded relationship cardinality",
            )

            parent_relationships = [
                relationship
                for relationship in catalog["relationships"]
                if relationship["to_table"] == parent
            ]
            self.assertEqual(
                {(item["from"], item["to"]) for item in parent_relationships},
                {("tenant_ref", "租户"), ("code_ref", "编号")},
            )

            markdown = render_markdown(catalog, include_mermaid=True)
            self.assertRegex(markdown, r"```mermaid\s+erDiagram")
            self.assertIn("idx_invoices_parent", markdown)
            self.assertIn("uq_invoices_buyer", markdown)
            self.assertIn("唯一", markdown)
            integer_primary_key = _column_row(markdown, "invoices", "id")
            nullable_text_primary_key = _column_row(markdown, "nullable_text_pk", "code")
            self.assertIn("非空", integer_primary_key)
            self.assertNotIn("可空", integer_primary_key)
            self.assertIn("可空", nullable_text_primary_key)

    def test_empty_database_has_chinese_empty_and_no_relationship_messages(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "empty.sqlite3"
            _create_database(database, empty=True)
            catalog = describe_database(database)

            markdown = render_markdown(catalog, include_mermaid=True)
            mermaid = render_mermaid(catalog)
            self.assertRegex(markdown, r"无用户表|没有用户表")
            self.assertRegex(markdown, r"无外键|没有外键")
            self.assertTrue(mermaid.startswith("erDiagram"))
            self.assertNotIn("--", mermaid)

    def test_cli_outputs_markdown_mermaid_and_keeps_legacy_command(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "schema.sqlite3"
            _create_database(database)

            markdown = _run_cli(database)
            self.assertEqual(markdown.returncode, 0, markdown.stderr)
            self.assertIn("```mermaid", markdown.stdout)
            schema_map = _run_cli(database, command="schema-map")
            self.assertEqual(schema_map.returncode, 0, schema_map.stderr)
            self.assertEqual(schema_map.stdout, markdown.stdout)
            mermaid = _run_cli(database, "--format", "mermaid")
            self.assertEqual(mermaid.returncode, 0, mermaid.stderr)
            self.assertTrue(mermaid.stdout.startswith("erDiagram"))
            self.assertNotIn("```", mermaid.stdout)

            output_path = Path(temporary_directory) / "report.mmd"
            exported = _run_cli(database, "--format", "mermaid", "-o", str(output_path))
            self.assertEqual(exported.returncode, 0, exported.stderr)
            self.assertTrue(output_path.read_text(encoding="utf-8").startswith("erDiagram"))

            legacy_environment = os.environ.copy()
            legacy_environment["PYTHONPATH"] = os.pathsep.join(
                part for part in (str(ROOT / "src"), legacy_environment.get("PYTHONPATH", "")) if part
            )
            legacy = subprocess.run(
                [sys.executable, "-m", "sqlite_scout", "catalog", str(database), "--markdown", "-"],
                cwd=ROOT,
                env=legacy_environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(legacy.returncode, 0, legacy.stderr)
            self.assertIn("# SQLite 数据库结构说明", legacy.stdout)

    def test_cli_rejects_source_database_aliases_and_reports_corrupt_files_in_chinese(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "schema.sqlite3"
            _create_database(database, empty=True)
            original_digest = hashlib.sha256(database.read_bytes()).digest()
            hard_link = root / "hard-link.sqlite3"
            symbolic_link = root / "symbolic-link.sqlite3"
            os.link(database, hard_link)
            os.symlink(database, symbolic_link)

            for destination in (database, hard_link, symbolic_link):
                with self.subTest(destination=destination.name):
                    result = _run_cli(database, "--format", "mermaid", "--output", str(destination))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("不能覆盖源数据库文件", result.stderr)
                    self.assertEqual(hashlib.sha256(database.read_bytes()).digest(), original_digest)

            corrupt = root / "corrupt.sqlite3"
            corrupt.write_text("not a SQLite database", encoding="utf-8")
            result = _run_cli(corrupt)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("数据库", result.stderr)

    def test_web_previews_complete_report_and_serves_pure_mermaid_download(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "schema.sqlite3"
            _create_database(database)
            client = create_app(database).test_client()

            preview = client.get("/schema-catalog/?q=not-a-real-table")
            self.assertEqual(preview.status_code, 200)
            html = preview.get_data(as_text=True)
            self.assertIn("完整结构报告", html)
            self.assertIn("erDiagram", html)
            self.assertIn("invoices", html)
            self.assertEqual(html.count("</script>"), 1)

            markdown = client.get("/schema-catalog/markdown")
            self.assertEqual(markdown.status_code, 200)
            self.assertEqual(markdown.mimetype, "text/markdown")
            self.assertIn(".md", markdown.headers.get("Content-Disposition", ""))
            self.assertIn("```mermaid", markdown.get_data(as_text=True))

            mermaid = client.get("/schema-catalog/mermaid")
            self.assertEqual(mermaid.status_code, 200)
            self.assertEqual(mermaid.mimetype, "text/plain")
            self.assertIn(".mmd", mermaid.headers.get("Content-Disposition", ""))
            source = mermaid.get_data(as_text=True)
            self.assertTrue(source.startswith("erDiagram"))
            self.assertNotIn("```", source)


if __name__ == "__main__":
    unittest.main()
