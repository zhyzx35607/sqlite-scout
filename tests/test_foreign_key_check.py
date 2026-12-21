"""Read-only CLI and API coverage for SQLite foreign-key inspection."""

from __future__ import annotations

import hashlib
import io
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from sqlite_scout.cli import main
from sqlite_scout.db import SQLiteReader
from sqlite_scout.foreign_key_check import inspect_foreign_keys


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_violation_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.executescript(
            '''
            CREATE TABLE "父""表" (
                region TEXT NOT NULL,
                code INTEGER NOT NULL,
                PRIMARY KEY (region, code)
            );
            CREATE TABLE "子""表" (
                id INTEGER PRIMARY KEY,
                region TEXT,
                code INTEGER,
                FOREIGN KEY (region, code) REFERENCES "父""表"
            );
            CREATE TABLE without_rowid_child (
                region TEXT NOT NULL,
                code INTEGER NOT NULL,
                note TEXT,
                PRIMARY KEY (region, code),
                FOREIGN KEY (region, code) REFERENCES "父""表"
            ) WITHOUT ROWID;
            INSERT INTO "父""表" VALUES ('east', 10);
            INSERT INTO "子""表" VALUES (1, 'east', 10);
            INSERT INTO "子""表" VALUES (2, 'west', 99);
            INSERT INTO "子""表" VALUES (3, NULL, 99);
            INSERT INTO without_rowid_child VALUES ('west', 100, 'invalid');
            '''
        )


class ForeignKeyCheckTests(unittest.TestCase):
    def test_inspection_groups_composite_implicit_mappings_and_sqlite_violations(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "foreign-keys.sqlite"
            _create_violation_database(database)
            before = _digest(database)

            with SQLiteReader(database) as reader:
                result = inspect_foreign_keys(reader.connection)

            self.assertEqual(result["foreign_key_count"], 2)
            self.assertEqual(result["violation_count"], 2)
            self.assertTrue(result["has_foreign_keys"])
            tables = {table["table"]: table for table in result["tables"]}
            quoted_child = tables['子"表']
            without_rowid_child = tables["without_rowid_child"]
            self.assertEqual(quoted_child["foreign_key_count"], 1)
            self.assertEqual(quoted_child["violation_count"], 1)
            self.assertEqual(
                quoted_child["foreign_keys"][0]["columns"],
                [("region", "region"), ("code", "code")],
            )

            ordinary_violation = quoted_child["foreign_keys"][0]["violations"][0]
            self.assertEqual(ordinary_violation["identity_type"], "rowid")
            self.assertEqual(ordinary_violation["identity"], 2)
            self.assertEqual(ordinary_violation["row"]["region"], "west")
            self.assertNotIn(
                3,
                [
                    violation["identity"]
                    for table in tables.values()
                    for foreign_key in table["foreign_keys"]
                    for violation in foreign_key["violations"]
                ],
            )

            without_rowid_violation = without_rowid_child["foreign_keys"][0]["violations"][0]
            self.assertEqual(without_rowid_violation["identity_type"], "primary_key")
            self.assertEqual(
                without_rowid_violation["identity"],
                {"region": "west", "code": 100},
            )
            self.assertEqual(_digest(database), before)

    def test_cli_reports_mappings_summaries_and_both_row_identity_forms(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "foreign-keys.sqlite"
            _create_violation_database(database)
            output = io.StringIO()

            with redirect_stdout(output):
                exit_code = main(["foreign-key-check", str(database)])

            report = output.getvalue()
            self.assertEqual(exit_code, 0)
            self.assertIn("发现 2 条外键引用错误。", report)
            self.assertIn('子表：子"表；外键约束：1；引用错误：1', report)
            self.assertIn(
                "字段映射：子字段：region → 父字段：region；"
                "子字段：code → 父字段：code",
                report,
            )
            self.assertIn("子行 rowid：2", report)
            self.assertIn('"region": "west"', report)
            self.assertIn(
                '子行主键（WITHOUT ROWID）：{"region": "west", "code": 100}',
                report,
            )
            self.assertIn("WITHOUT ROWID", report)

    def test_shadowed_rowid_aliases_report_identity_and_explain_row_unavailability(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "shadowed-rowid.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute("PRAGMA foreign_keys = OFF")
                connection.executescript(
                    """
                    CREATE TABLE parents (id INTEGER PRIMARY KEY);
                    CREATE TABLE shadowed (
                        rowid TEXT,
                        _rowid_ TEXT,
                        oid TEXT,
                        parent_id INTEGER REFERENCES parents(id)
                    );
                    INSERT INTO shadowed VALUES ('r', 'u', 'o', 404);
                    """
                )

            with SQLiteReader(database) as reader:
                result = inspect_foreign_keys(reader.connection)
            violation = next(
                foreign_key["violations"][0]
                for table in result["tables"]
                for foreign_key in table["foreign_keys"]
                if foreign_key["violations"]
            )
            self.assertEqual(violation["identity_type"], "rowid")
            self.assertEqual(violation["identity"], 1)
            self.assertIsNone(violation["row"])
            self.assertIn("均被占用", violation["identification_note"])

            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = main(["foreign-key-check", str(database)])
            self.assertEqual(exit_code, 0)
            self.assertIn("子行 rowid：1", output.getvalue())
            self.assertIn("无法读取该行的字段值", output.getvalue())

    def test_empty_and_no_foreign_key_databases_report_no_checkable_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            empty_database = Path(directory) / "empty.sqlite"
            with sqlite3.connect(empty_database):
                pass
            no_keys_database = Path(directory) / "no-keys.sqlite"
            with sqlite3.connect(no_keys_database) as connection:
                connection.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, note TEXT)")

            for database in (empty_database, no_keys_database):
                output = io.StringIO()
                with redirect_stdout(output):
                    exit_code = main(["foreign-key-check", str(database)])
                self.assertEqual(exit_code, 0)
                self.assertIn("没有可检查的外键。", output.getvalue())

    def test_declared_but_clean_foreign_key_is_reported_as_clean(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "clean.sqlite"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    """
                    CREATE TABLE parents (id INTEGER PRIMARY KEY);
                    CREATE TABLE children (id INTEGER REFERENCES parents(id));
                    INSERT INTO parents VALUES (1);
                    INSERT INTO children VALUES (1);
                    """
                )
            output = io.StringIO()

            with redirect_stdout(output):
                exit_code = main(["foreign-key-check", str(database)])

            self.assertEqual(exit_code, 0)
            self.assertIn("检查了 1 个外键约束，未发现外键引用错误。", output.getvalue())
            self.assertIn("子表：children；外键约束：1；引用错误：0", output.getvalue())


if __name__ == "__main__":
    unittest.main()
