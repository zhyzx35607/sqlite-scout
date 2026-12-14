"""Verify the query-plan CLI reports plans without running SQL."""

from __future__ import annotations

import contextlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlite_scout.cli import main
from sqlite_scout.db import SQLiteReader


class QueryPlanOnlyCliTests(unittest.TestCase):
    def test_sql_file_binding_reports_full_scan_index_lookup_and_temporary_sort(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "records.sqlite"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    "CREATE TABLE records (id INTEGER PRIMARY KEY, category TEXT, value INTEGER);"
                    "CREATE INDEX idx_records_value ON records(value);"
                    "INSERT INTO records VALUES (1, 'beta', 7), (2, 'alpha', 8);"
                )
            before = database.read_bytes()

            def run(sql: str, *options: str) -> str:
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(
                        main(["query-plan", str(database), sql, *options]),
                        0,
                    )
                return output.getvalue()

            sql_file = root / "lookup.sql"
            sql_file.write_text(
                "SELECT category FROM records WHERE value = :value",
                encoding="utf-8",
            )
            file_output = io.StringIO()
            with contextlib.redirect_stdout(file_output):
                self.assertEqual(
                    main([
                        "query-plan", str(database), "--sql-file", str(sql_file),
                        "--param", "value=7",
                    ]),
                    0,
                )
            self.assertIn(
                "SEARCH records USING INDEX idx_records_value (value=?)",
                file_output.getvalue(),
            )

            full_scan = run("SELECT category FROM records")
            self.assertIn("SCAN records", full_scan)
            temporary_sort = run("SELECT category FROM records ORDER BY category")
            self.assertIn("USE TEMP B-TREE FOR ORDER BY", temporary_sort)
            self.assertEqual(database.read_bytes(), before)

    def test_original_sql_is_not_executed_or_sent_to_query_runner(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "records.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE records (id INTEGER PRIMARY KEY)")
                connection.execute("INSERT INTO records VALUES (1)")

            calls: list[int] = []
            traces: list[str] = []
            reader = SQLiteReader(database)
            reader.connection.create_function("record_call", 0, lambda: calls.append(1) or 1)
            reader.connection.set_trace_callback(traces.append)
            sql = "SELECT record_call() FROM records WHERE id = 1"
            output = io.StringIO()

            with patch("sqlite_scout.cli.SQLiteReader", return_value=reader), \
                    patch(
                        "sqlite_scout.query_runner.QueryRunner.run",
                        side_effect=AssertionError("query-plan must not run QueryRunner"),
                    ), \
                    contextlib.redirect_stdout(output):
                self.assertEqual(main(["query-plan", str(database), sql]), 0)

            self.assertEqual(calls, [])
            self.assertNotIn(sql, traces)
            self.assertIn("SEARCH records USING INTEGER PRIMARY KEY", output.getvalue())
            self.assertNotIn("1 |", output.getvalue())

            ordinary_traces: list[str] = []
            ordinary_calls: list[int] = []
            with sqlite3.connect(database) as connection:
                connection.create_function("record_call", 0, lambda: ordinary_calls.append(1) or 1)
                connection.set_trace_callback(ordinary_traces.append)
                connection.execute(sql).fetchall()
            self.assertEqual(ordinary_calls, [1])
            self.assertTrue(
                any(statement.startswith("SELECT record_call()") for statement in ordinary_traces)
            )

    def test_write_statement_is_rejected_without_changing_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "records.sqlite"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT)")
                connection.execute("INSERT INTO records VALUES (1, 'before')")
            before = database.read_bytes()
            error_output = io.StringIO()

            with contextlib.redirect_stderr(error_output):
                status = main([
                    "query-plan",
                    str(database),
                    "DELETE FROM records WHERE id = 1",
                ])

            self.assertEqual(status, 2)
            self.assertIn("not authorized", error_output.getvalue())
            self.assertEqual(database.read_bytes(), before)
            with sqlite3.connect(database) as connection:
                self.assertEqual(connection.execute("SELECT value FROM records").fetchone(), ("before",))


if __name__ == "__main__":
    unittest.main()
