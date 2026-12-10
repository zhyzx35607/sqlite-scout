import sqlite3
import unittest

from sqlite_scout.change_sql_builder import (
    build_delete_sql,
    build_insert_sql,
    build_update_sql,
    value_differences,
)


class ChangeSqlBuilderTests(unittest.TestCase):
    def test_generated_sql_executes_for_primary_key_and_rowid_records(self):
        connection = sqlite3.connect(":memory:")
        connection.execute('CREATE TABLE "odd table" (id INTEGER PRIMARY KEY, label TEXT)')
        connection.execute('INSERT INTO "odd table" VALUES (1, ?)', ("before",))
        original = {"id": 1, "label": "before"}
        changes = {"label": "O'Brien"}

        self.assertEqual(
            value_differences(original, changes),
            [{"column": "label", "before": "before", "after": "O'Brien"}],
        )
        connection.execute(build_update_sql("odd table", original, changes, {"id": 1}))
        self.assertEqual(
            connection.execute('SELECT label FROM "odd table" WHERE id = 1').fetchone()[0],
            "O'Brien",
        )

        # A real primary-key column may use the internal rowid marker's name.
        connection.execute('CREATE TABLE rowid_named_pk ("__rowid__" INTEGER PRIMARY KEY, body TEXT)')
        connection.execute("INSERT INTO rowid_named_pk VALUES (1, 'before')")
        connection.execute(
            build_update_sql(
                "rowid_named_pk",
                {"__rowid__": 1, "body": "before"},
                {"body": "after"},
                {"__rowid__": 1},
            )
        )
        self.assertEqual(
            connection.execute("SELECT body FROM rowid_named_pk WHERE \"__rowid__\" = 1").fetchone()[0],
            "after",
        )

        # A declared _rowid_ column shadows that alias, so callers use the rowid alias "rowid".
        connection.execute("CREATE TABLE notes (_rowid_ TEXT, body TEXT)")
        connection.execute(build_insert_sql("notes", {"body": "copied"}))
        rowid = connection.execute("SELECT rowid FROM notes").fetchone()[0]
        connection.execute(
            build_delete_sql("notes", {"__rowid__": rowid}, rowid_column="rowid", rowid=True)
        )
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0], 0)
        connection.close()

    def test_generated_sql_escapes_identifiers_literals_and_composite_keys(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            'CREATE TABLE "odd"" table" ('
            '"left key" TEXT, "right key" TEXT, "select" BLOB, '
            'PRIMARY KEY ("left key", "right key"))'
        )
        # Use a quoted table with a composite key, including a nullable key part.
        connection.execute(
            'INSERT INTO "odd"" table" ("left key", "right key", "select") VALUES (?, ?, ?)',
            ("O'Brien", None, b"before"),
        )
        update = build_update_sql(
            'odd" table',
            {"left key": "O'Brien", "right key": None, "select": b"before"},
            {"select": b"after", "right key": None},
            {"left key": "O'Brien", "right key": None},
        )
        self.assertEqual(
            update,
            'UPDATE "odd"" table" SET "select" = X\'6166746572\' WHERE "left key" = \'O\'\'Brien\' AND "right key" IS NULL;',
        )
        connection.execute(update)
        self.assertEqual(
            connection.execute('SELECT "select" FROM "odd"" table"').fetchone()[0],
            b"after",
        )

        insert = build_insert_sql(
            'odd" table', {"left key": "new", "right key": None, "select": b"x"}
        )
        connection.execute(insert)
        self.assertEqual(
            connection.execute(
                'SELECT "select" FROM "odd"" table" WHERE "left key" = \'new\''
            ).fetchone()[0],
            b"x",
        )
        connection.close()


if __name__ == "__main__":
    unittest.main()
