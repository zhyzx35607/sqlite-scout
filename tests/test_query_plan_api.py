import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sqlite_scout.web as web


class QueryPlanApiTests(unittest.TestCase):
    def test_query_plan_endpoint_only_executes_explain_statement(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "queries.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE entries (value TEXT)")
                connection.execute("INSERT INTO entries VALUES ('target')")

            app = web.create_app(database)
            executed_statements = []
            original_connect = web._connect

            def traced_connect(path):
                connection = original_connect(path)

                class RecordingConnection:
                    def __enter__(self):
                        connection.__enter__()
                        return self

                    def __exit__(self, exception_type, exception, traceback):
                        return connection.__exit__(exception_type, exception, traceback)

                    def execute(self, statement, parameters=()):
                        executed_statements.append((statement, parameters))
                        return connection.execute(statement, parameters)

                    def __getattr__(self, name):
                        return getattr(connection, name)

                return RecordingConnection()

            sql = "SELECT value FROM entries WHERE value = 'target'"
            with (
                patch("sqlite_scout.web._connect", side_effect=traced_connect),
                patch("sqlite_scout.web.QueryRunner.run") as run_query,
            ):
                response = app.test_client().post("/api/query-plan", json={"sql": sql})

            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertEqual(
                executed_statements,
                [(f"EXPLAIN QUERY PLAN {sql}", {})],
            )
            run_query.assert_not_called()

    def test_query_plan_endpoint_rejects_write_statements_without_changes(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "queries.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE entries (value TEXT)")
                connection.execute("INSERT INTO entries VALUES ('target')")
            before = database.read_bytes()

            response = web.create_app(database).test_client().post(
                "/api/query-plan",
                json={"sql": "DELETE FROM entries WHERE value = 'target'"},
            )

            self.assertEqual(response.status_code, 400)
            self.assertEqual(database.read_bytes(), before)
            with sqlite3.connect(database) as connection:
                self.assertEqual(connection.execute("SELECT value FROM entries").fetchone(), ("target",))


if __name__ == "__main__":
    unittest.main()
