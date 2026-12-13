"""验证 SQL 收藏按数据库来源保存并兼容旧收藏库。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.query_bookmarks import QueryBookmarkStore


class QueryBookmarkSourcesTests(unittest.TestCase):
    def test_queries_are_scoped_by_database_source_and_updates_keep_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = QueryBookmarkStore(Path(directory) / "bookmarks.sqlite3")
            first = store.create("订单", "SELECT 1", database_source="/data/first.sqlite3")
            second = store.create("订单", "SELECT 2", database_source="/data/second.sqlite3")

            self.assertEqual(first["database_source"], "/data/first.sqlite3")
            self.assertTrue(first["updated_at"])
            self.assertEqual(
                [query["id"] for query in store.list("/data/first.sqlite3")],
                [first["id"]],
            )
            self.assertEqual(store.get(second["id"], "/data/first.sqlite3"), None)
            self.assertIsNone(store.find("订单"))
            self.assertEqual(store.find("订单", "/data/second.sqlite3")["id"], second["id"])

            updated = store.update(first["id"], "客户订单", "SELECT 3", "备注")
            self.assertEqual(updated["database_source"], "/data/first.sqlite3")
            self.assertEqual(updated["sql"], "SELECT 3")
            self.assertEqual(updated["note"], "备注")
            self.assertEqual(store.find("客户订单", "/data/first.sqlite3")["id"], first["id"])

            with self.assertRaisesRegex(ValueError, "名称已存在"):
                store.create("订单", "SELECT 4", database_source="/data/second.sqlite3")

    def test_old_bookmark_database_migrates_without_losing_records(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy-bookmarks.sqlite3"
            with sqlite3.connect(path) as connection:
                connection.execute(
                    "CREATE TABLE query_bookmarks ("
                    "id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE, "
                    "sql TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL, "
                    "updated_at TEXT NOT NULL)"
                )
                connection.execute(
                    "INSERT INTO query_bookmarks VALUES (?, ?, ?, ?, ?, ?)",
                    ("legacy-id", "旧查询", "SELECT 5", "原备注", "2025-01-01T00:00:00+00:00", "2025-01-02T00:00:00+00:00"),
                )

            store = QueryBookmarkStore(path)
            migrated = store.get("legacy-id")
            self.assertEqual(migrated["name"], "旧查询")
            self.assertEqual(migrated["database_source"], "")
            self.assertEqual(migrated["updated_at"], "2025-01-02T00:00:00+00:00")

            scoped = store.create("旧查询", "SELECT 6", database_source="/data/orders.sqlite3")
            self.assertEqual(scoped["database_source"], "/data/orders.sqlite3")
            self.assertEqual({query["id"] for query in store.list()}, {"legacy-id", scoped["id"]})


if __name__ == "__main__":
    unittest.main()
