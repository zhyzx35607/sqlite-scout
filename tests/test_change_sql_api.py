"""修改 SQL 网页 API 的真实 SQLite 集成验证。"""

import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.web import create_app


class ChangeSqlApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp_dir.name)
        self.database = self.directory / "source.sqlite"
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "CREATE TABLE entries (tenant TEXT, entry_id INTEGER, value TEXT, PRIMARY KEY (tenant, entry_id))"
            )
            connection.execute("INSERT INTO entries VALUES ('北区', 7, '旧值')")
            connection.execute("CREATE TABLE notes (name TEXT, detail TEXT)")
            connection.execute("INSERT INTO notes VALUES ('模板源', '内容')")
        self.client = create_app(self.database).test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _digest(self):
        return hashlib.sha256(self.database.read_bytes()).hexdigest()

    def test_composite_primary_key_previews_execute_on_copy_without_writing_source(self):
        original_hash = self._digest()
        detail = self.client.get(
            "/api/record/entries?key="
            + __import__("urllib.parse", fromlist=["quote"]).quote(
                json.dumps({"tenant": "北区", "entry_id": 7}, ensure_ascii=False)
            )
        )
        self.assertEqual(detail.status_code, 200, detail.get_json())
        self.assertEqual(detail.get_json()["values"]["value"], "旧值")

        update = self.client.post(
            "/api/change-sql/record/entries",
            json={"action": "update", "key": {"tenant": "北区", "entry_id": 7}, "changes": {"value": "O'Brien"}},
        )
        self.assertEqual(update.status_code, 200, update.get_json())
        self.assertEqual(update.get_json()["differences"], [
            {"column": "value", "before": "旧值", "after": "O'Brien"}
        ])
        self.assertIn('"tenant" = \'北区\'', update.get_json()["sql"])
        self.assertIn('"entry_id" = 7', update.get_json()["sql"])

        delete = self.client.post(
            "/api/change-sql/record/entries",
            json={"action": "delete", "key": {"tenant": "北区", "entry_id": 7}},
        )
        self.assertEqual(delete.status_code, 200, delete.get_json())

        copy = self.directory / "copy.sqlite"
        shutil.copy2(self.database, copy)
        with sqlite3.connect(copy) as connection:
            connection.executescript(update.get_json()["sql"])
            self.assertEqual(
                connection.execute("SELECT value FROM entries WHERE tenant='北区' AND entry_id=7").fetchone()[0],
                "O'Brien",
            )
            connection.executescript(delete.get_json()["sql"])
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0], 0)

        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT value FROM entries").fetchone()[0], "旧值")
        self.assertEqual(self._digest(), original_hash)

    def test_rowid_update_and_schema_insert_template_execute_on_copy(self):
        original_hash = self._digest()
        update = self.client.post(
            "/api/change-sql/record/notes",
            json={"action": "update", "key": {"__rowid__": 1}, "changes": {"detail": "新内容"}},
        )
        self.assertEqual(update.status_code, 200, update.get_json())
        self.assertRegex(update.get_json()["sql"], r'WHERE "(?:rowid|_rowid_|oid)" = 1')

        insert = self.client.get("/api/change-sql/insert/notes")
        self.assertEqual(insert.status_code, 200, insert.get_json())
        self.assertEqual(insert.get_json()["columns"], ["name", "detail"])

        copy = self.directory / "copy.sqlite"
        shutil.copy2(self.database, copy)
        with sqlite3.connect(copy) as connection:
            connection.executescript(update.get_json()["sql"])
            connection.executescript(insert.get_json()["sql"])
            self.assertEqual(connection.execute("SELECT detail FROM notes WHERE rowid=1").fetchone()[0], "新内容")
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0], 2)
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT detail FROM notes WHERE rowid=1").fetchone()[0], "内容")
        self.assertEqual(self._digest(), original_hash)

    def test_blob_primary_key_round_trips_through_detail_and_update_api(self):
        with sqlite3.connect(self.database) as connection:
            connection.execute("CREATE TABLE blob_keys (id BLOB PRIMARY KEY, value TEXT)")
            connection.execute("INSERT INTO blob_keys VALUES (?, ?)", (b"\x00\x01\x02", "旧值"))
        original_hash = self._digest()
        key = {"id": {"base64": "AAEC"}}
        encoded = __import__("urllib.parse", fromlist=["quote"]).quote(
            json.dumps(key, ensure_ascii=False)
        )
        detail = self.client.get(f"/api/record/blob_keys?key={encoded}")
        self.assertEqual(detail.status_code, 200, detail.get_json())
        self.assertEqual(detail.get_json()["record_key"], key)

        update = self.client.post(
            "/api/change-sql/record/blob_keys",
            json={"action": "update", "key": key, "changes": {"value": "新值"}},
        )
        self.assertEqual(update.status_code, 200, update.get_json())
        self.assertIn('"id" = X\'000102\'', update.get_json()["sql"])
        copy = self.directory / "copy.sqlite"
        shutil.copy2(self.database, copy)
        with sqlite3.connect(copy) as connection:
            connection.executescript(update.get_json()["sql"])
            self.assertEqual(
                connection.execute("SELECT value FROM blob_keys WHERE id = ?", (b"\x00\x01\x02",)).fetchone()[0],
                "新值",
            )
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT value FROM blob_keys").fetchone()[0], "旧值")
        self.assertEqual(self._digest(), original_hash)


if __name__ == "__main__":
    unittest.main()
