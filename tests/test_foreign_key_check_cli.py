"""外键违规 CLI 的真实 SQLite 输出测试。"""

import contextlib
import io
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.cli import main


class ForeignKeyCheckCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.database = Path(self.temporary_directory.name) / "foreign-keys.sqlite"
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "CREATE TABLE parent ("
                "owner_id TEXT, area_id TEXT, PRIMARY KEY (owner_id, area_id)) WITHOUT ROWID"
            )
            connection.execute(
                "INSERT INTO parent (owner_id, area_id) VALUES ('known-owner', 'west')"
            )
            connection.execute(
                "CREATE TABLE assignments ("
                "id INTEGER PRIMARY KEY, owner_ref TEXT, area_ref TEXT, note TEXT, "
                "FOREIGN KEY (owner_ref, area_ref) REFERENCES parent (owner_id, area_id))"
            )
            connection.executemany(
                "INSERT INTO assignments (id, owner_ref, area_ref, note) VALUES (?, ?, ?, ?)",
                [
                    (1, "known-owner", "west", "valid-composite"),
                    (2, None, "west", "null-key-is-valid"),
                    (3, "missing-owner", "north", "orphan-composite"),
                ],
            )
            connection.execute(
                "CREATE TABLE hidden_assignments ("
                "key TEXT PRIMARY KEY, owner_ref TEXT, area_ref TEXT, note TEXT, "
                "FOREIGN KEY (owner_ref, area_ref) REFERENCES parent (owner_id, area_id)) WITHOUT ROWID"
            )
            connection.execute(
                "INSERT INTO hidden_assignments VALUES "
                "('hidden-key', 'missing-owner', 'south', 'orphan-without-rowid')"
            )
            connection.execute(
                "CREATE TABLE clean_assignments ("
                "id INTEGER PRIMARY KEY, owner_ref TEXT, area_ref TEXT, "
                "FOREIGN KEY (owner_ref, area_ref) REFERENCES parent (owner_id, area_id))"
            )
            connection.execute(
                "INSERT INTO clean_assignments VALUES (1, 'known-owner', 'west')"
            )
            connection.execute("CREATE TABLE plain_records (id INTEGER PRIMARY KEY, note TEXT)")
            connection.execute("INSERT INTO plain_records VALUES (1, 'no-foreign-key')")
            connection.execute("CREATE TABLE rowid_parent (id INTEGER PRIMARY KEY)")
            connection.execute(
                "CREATE TABLE rowid_records ("
                "parent_id INTEGER, note TEXT, "
                "FOREIGN KEY (parent_id) REFERENCES rowid_parent (id))"
            )
            connection.execute(
                "INSERT INTO rowid_records (rowid, parent_id, note) "
                "VALUES (-42, 999, 'rowid-orphan')"
            )
            connection.execute(
                "CREATE TABLE affinity_parent (parent_key, PRIMARY KEY (parent_key)) WITHOUT ROWID"
            )
            connection.execute("INSERT INTO affinity_parent VALUES ('01')")
            connection.execute(
                "CREATE TABLE affinity_child ("
                "parent_ref INTEGER, note TEXT PRIMARY KEY, "
                "FOREIGN KEY (parent_ref) REFERENCES affinity_parent (parent_key)) WITHOUT ROWID"
            )
            connection.execute("INSERT INTO affinity_child VALUES (1, 'affinity-orphan')")

    def run_check(self, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main(["foreign-key-check", str(self.database), *arguments])
        return status, output.getvalue()

    def test_composite_violation_is_one_record_with_both_column_mappings_and_raw_row(self) -> None:
        status, output = self.run_check("--table", "assignments")

        self.assertEqual(status, 0)
        self.assertIn("owner_ref → owner_id", output)
        self.assertIn("area_ref → area_id", output)
        self.assertIn('"note": "orphan-composite"', output)
        self.assertEqual(output.count("orphan-composite"), 1)
        self.assertNotIn("null-key-is-valid", output)

    def test_table_filter_excludes_other_violating_tables(self) -> None:
        status, output = self.run_check("--table", "assignments")

        self.assertEqual(status, 0)
        self.assertIn("assignments", output)
        self.assertNotIn("hidden_assignments", output)
        self.assertNotIn("orphan-without-rowid", output)

    def test_no_foreign_key_and_foreign_key_without_violations_are_explained(self) -> None:
        plain_status, plain_output = self.run_check("--table", "plain_records")
        clean_status, clean_output = self.run_check("--table", "clean_assignments")

        self.assertEqual(plain_status, 0)
        self.assertIn("plain_records", plain_output)
        self.assertRegex(plain_output, r"无外键|没有外键")
        self.assertEqual(clean_status, 0)
        self.assertIn("clean_assignments", clean_output)
        self.assertRegex(clean_output, r"无违规|没有违规|未发现.*违规")

    def test_without_rowid_violation_is_reported_with_location_limitation(self) -> None:
        status, output = self.run_check("--table", "hidden_assignments")

        self.assertEqual(status, 0)
        self.assertIn("hidden_assignments", output)
        self.assertIn('"note": "orphan-without-rowid"', output)
        self.assertRegex(
            output,
            re.compile(
                r"(无法|不能|不可).{0,20}(定位|rowid|行号)"
                r"|(定位|rowid|行号).{0,20}(无法|不能|不可)"
                r"|WITHOUT ROWID",
                re.IGNORECASE,
            ),
        )

    def test_without_rowid_fallback_uses_parent_foreign_key_affinity(self) -> None:
        status, output = self.run_check("--table", "affinity_child")

        self.assertEqual(status, 0)
        self.assertIn('"note": "affinity-orphan"', output)
        self.assertIn('"parent_key": 1', output)
        self.assertIn("已按外键字段核验并展开原始行", output)

    def test_rowid_is_printed_for_locatable_rows_without_declared_primary_key(self) -> None:
        status, output = self.run_check("--table", "rowid_records")

        self.assertEqual(status, 0)
        self.assertIn('"note": "rowid-orphan"', output)
        self.assertIn("原始行定位：SQLite rowid = -42", output)

    def test_generated_rowid_column_does_not_select_an_unrelated_valid_row(self) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.execute("INSERT INTO rowid_parent VALUES (1)")
            for storage in ("VIRTUAL", "STORED"):
                table = f"generated_{storage.lower()}"
                connection.execute(
                    f"CREATE TABLE {table} ("
                    "id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES rowid_parent (id), "
                    f"note TEXT, rowid INTEGER GENERATED ALWAYS AS (3 - id) {storage})"
                )
                connection.executemany(
                    f"INSERT INTO {table} (id, parent_id, note) VALUES (?, ?, ?)",
                    [(1, 1, "generated-valid"), (2, 999, "generated-orphan")],
                )

        for storage in ("VIRTUAL", "STORED"):
            with self.subTest(storage=storage):
                status, output = self.run_check("--table", f"generated_{storage.lower()}")

                self.assertEqual(status, 0)
                self.assertIn('rowid_parent {"id": 999}', output)
                self.assertIn('"note": "generated-orphan"', output)
                self.assertNotIn("generated-valid", output)
                self.assertIn("原始行定位：SQLite rowid = 2", output)

    def test_unicode_table_names_that_casefold_identically_keep_violations_separate(self) -> None:
        with sqlite3.connect(self.database) as connection:
            connection.execute('CREATE TABLE "ß_parent" (id INTEGER PRIMARY KEY)')
            connection.execute(
                'CREATE TABLE "ß_child" (parent_id INTEGER REFERENCES "ß_parent" (id), note TEXT)'
            )
            connection.execute('INSERT INTO "ß_child" VALUES (1, \'sharp-s-orphan\')')
            connection.execute('CREATE TABLE "ss_parent" (id INTEGER PRIMARY KEY)')
            connection.execute(
                'CREATE TABLE "ss_child" (parent_id INTEGER REFERENCES "ss_parent" (id), note TEXT)'
            )
            connection.execute('INSERT INTO "ss_child" VALUES (2, \'double-s-orphan\')')

        status, output = self.run_check()

        self.assertEqual(status, 0)
        self.assertIn('表：ß_child', output)
        self.assertIn('表：ss_child', output)
        self.assertIn('"note": "sharp-s-orphan"', output)
        self.assertIn('"note": "double-s-orphan"', output)
