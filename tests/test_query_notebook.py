"""具名查询的持久化、参数绑定与只读网页入口测试。"""

import csv
import io
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlite_scout.query_bookmarks import QueryBookmarkStore
from sqlite_scout.query_notebook import QueryNotebookStore, parameter_names, validate_parameters
from sqlite_scout.web import create_app


ORDER_QUERY = """SELECT order_id, customer_id, order_date, total
FROM orders
WHERE customer_id = :customer_id
  AND order_date >= :start_date
  AND order_date <= :end_date
ORDER BY order_id"""


class QueryNotebookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.database_path = self.root / "orders.sqlite3"
        self.notebook_path = self.root / "data" / "query-notebook.sqlite3"
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                "CREATE TABLE orders "
                "(order_id INTEGER PRIMARY KEY, customer_id INTEGER, order_date TEXT, total REAL)"
            )
            connection.executemany(
                "INSERT INTO orders VALUES (?, ?, ?, ?)",
                [
                    (101, 7, "2025-01-03", 12.5),
                    (102, 7, "2025-02-04", 28.0),
                    (201, 9, "2025-02-10", 45.0),
                ],
            )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_parameter_names_ignore_literals_and_comments(self) -> None:
        sql = "SELECT ':literal', \"quoted:identifier\", :customer_id, :start_date, :customer_id " \
            "-- :comment\n/* @hidden */ WHERE value = $end_date"

        self.assertEqual(parameter_names(sql), ["customer_id", "start_date", "end_date"])
        self.assertEqual(
            validate_parameters("SELECT :customer_id", {"customer_id": 9}),
            {"customer_id": 9},
        )
        with self.assertRaisesRegex(ValueError, "命名参数"):
            parameter_names("SELECT ?")
        with self.assertRaisesRegex(ValueError, "请填写查询参数"):
            validate_parameters("SELECT :customer_id", {})

    def test_definitions_can_be_copied_edited_and_reopened(self) -> None:
        store = QueryNotebookStore(self.notebook_path)
        original = store.create(
            "客户订单",
            ORDER_QUERY,
            {"customer_id": "客户编号", "start_date": "开始日期", "end_date": "结束日期"},
        )

        reopened = QueryNotebookStore(self.notebook_path)
        self.assertEqual(reopened.get(original["id"])["parameter_descriptions"]["customer_id"], "客户编号")
        copied = reopened.copy(original["id"])
        self.assertEqual(copied["name"], "客户订单 副本")
        updated = reopened.update(
            copied["id"],
            "重点客户订单",
            ORDER_QUERY,
            {"customer_id": "重点客户编号"},
        )
        self.assertEqual(updated["parameter_descriptions"]["customer_id"], "重点客户编号")
        self.assertTrue(reopened.delete(original["id"]))
        self.assertIsNone(reopened.get(original["id"]))
        self.assertEqual([query["name"] for query in reopened.list()], ["重点客户订单"])

    def test_database_sources_scope_names_and_persist_across_reopen(self) -> None:
        first_source = str((self.root / "first.sqlite3").resolve())
        second_source = str((self.root / "second.sqlite3").resolve())
        store = QueryNotebookStore(self.notebook_path)
        first = store.create("客户查询", "SELECT 1", database_source=first_source)
        second = store.create("客户查询", "SELECT 2", database_source=second_source)

        self.assertEqual(first["database_source"], first_source)
        self.assertEqual(second["database_source"], second_source)
        self.assertIsNone(store.find("客户查询"))
        self.assertEqual(store.find(first["id"])["id"], first["id"])
        with self.assertRaisesRegex(ValueError, "查询名称已存在"):
            store.create("客户查询", "SELECT 3", database_source=first_source)

        copied = store.copy(first["id"])
        self.assertEqual(copied["database_source"], first_source)
        updated = store.update(copied["id"], "客户查询副本", "SELECT 4")
        self.assertEqual(updated["database_source"], first_source)

        reopened = QueryNotebookStore(self.notebook_path)
        self.assertEqual(reopened.get(first["id"])["database_source"], first_source)
        self.assertEqual(reopened.get(second["id"])["database_source"], second_source)
        self.assertEqual(reopened.get(copied["id"])["database_source"], first_source)

    def test_legacy_schema_migrates_to_source_scoped_names(self) -> None:
        legacy_id = "legacy-query-id"
        self.notebook_path.parent.mkdir(parents=True)
        with sqlite3.connect(self.notebook_path) as connection:
            connection.execute(
                "CREATE TABLE saved_queries ("
                "id TEXT PRIMARY KEY, "
                "name TEXT NOT NULL COLLATE NOCASE UNIQUE, "
                "sql TEXT NOT NULL, "
                "parameter_descriptions TEXT NOT NULL, "
                "note TEXT NOT NULL DEFAULT '', "
                "source_bookmark_id TEXT UNIQUE, "
                "created_at TEXT NOT NULL, "
                "updated_at TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO saved_queries VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    legacy_id,
                    "旧版客户查询",
                    "SELECT 1",
                    "{}",
                    "保留备注",
                    "legacy-bookmark-id",
                    "2025-01-01T00:00:00+00:00",
                    "2025-01-02T00:00:00+00:00",
                ),
            )

        store = QueryNotebookStore(self.notebook_path)
        migrated = store.get(legacy_id)
        self.assertEqual(migrated["database_source"], "")
        self.assertEqual(migrated["note"], "保留备注")
        self.assertEqual(migrated["sql"], "SELECT 1")
        self.assertEqual(migrated["created_at"], "2025-01-01T00:00:00+00:00")

        source = str(self.database_path.resolve())
        same_name_other_source = store.create("旧版客户查询", "SELECT 2", database_source=source)
        self.assertEqual(same_name_other_source["database_source"], source)
        with self.assertRaisesRegex(ValueError, "查询名称已存在"):
            store.create("旧版客户查询", "SELECT 3")

        reopened = QueryNotebookStore(self.notebook_path)
        self.assertEqual(reopened.get(legacy_id)["database_source"], "")
        self.assertEqual(reopened.get(same_name_other_source["id"])["sql"], "SELECT 2")

    def test_legacy_bookmarks_migrate_with_notes_and_remain_available(self) -> None:
        legacy = QueryBookmarkStore(self.notebook_path.with_name("query-bookmarks.sqlite3"))
        source = str(self.database_path.resolve())
        original = legacy.create(
            "旧订单查询", ORDER_QUERY, "按客户和日期筛选", database_source=source
        )
        store = QueryNotebookStore(self.notebook_path)

        migrated = store.find("旧订单查询")
        self.assertEqual(migrated["sql"], ORDER_QUERY)
        self.assertEqual(migrated["note"], "按客户和日期筛选")
        self.assertEqual(migrated["database_source"], source)
        self.assertEqual(migrated["updated_at"], original["updated_at"])
        self.assertEqual(migrated["parameter_descriptions"], {
            "customer_id": "",
            "start_date": "",
            "end_date": "",
        })
        self.assertEqual(legacy.get(original["id"])["note"], "按客户和日期筛选")

        updated = store.update(
            migrated["id"], "已重命名订单查询", ORDER_QUERY, {"customer_id": "客户编号"}
        )
        self.assertEqual(updated["note"], "按客户和日期筛选")
        self.assertEqual(store.copy(updated["id"])["note"], "按客户和日期筛选")

        added_later = legacy.create("后来新增的旧收藏", "SELECT 1", "继续兼容旧入口")
        self.assertEqual(store.find("后来新增的旧收藏")["id"], added_later["id"])
        self.assertEqual(len(store.list()), 3)

    def test_main_editor_bookmarks_are_not_imported_into_query_notebook(self) -> None:
        data_directory = self.root / "data"
        with patch.dict(os.environ, {"SQLITE_SCOUT_DATA_DIR": str(data_directory)}):
            client = create_app(self.database_path).test_client()
            created = client.post(
                "/api/query-bookmarks",
                json={"name": "主编辑器收藏", "sql": "SELECT 1"},
            )
            self.assertEqual(created.status_code, 201)

            notebook = QueryNotebookStore()
            self.assertEqual(notebook.list(), [])

            legacy = QueryBookmarkStore(data_directory / "query-bookmarks.sqlite3")
            added_later = legacy.create("后来新增的旧收藏", "SELECT 2")
            self.assertEqual(notebook.find(added_later["id"])["id"], added_later["id"])
            self.assertEqual([query["name"] for query in notebook.list()], ["后来新增的旧收藏"])

    def test_deleted_migrated_bookmark_stays_deleted_after_restart(self) -> None:
        legacy = QueryBookmarkStore(self.notebook_path.with_name("query-bookmarks.sqlite3"))
        original = legacy.create("应迁入一次的旧查询", ORDER_QUERY)
        store = QueryNotebookStore(self.notebook_path)
        migrated = store.find(original["id"])
        self.assertIsNotNone(migrated)
        self.assertTrue(store.delete(migrated["id"]))

        reopened = QueryNotebookStore(self.notebook_path)
        self.assertIsNone(reopened.find(original["id"]))
        self.assertEqual(legacy.get(original["id"])["name"], "应迁入一次的旧查询")

        added_later = legacy.create("后来新增的旧查询", "SELECT 1")
        self.assertEqual(reopened.find(added_later["id"])["id"], added_later["id"])

    def test_find_prefers_exact_name_and_matches_unique_unicode_casefold(self) -> None:
        store = QueryNotebookStore(self.notebook_path)
        uppercase_sigma = store.create("Σ", "SELECT 1")
        lowercase_sigma = store.create("σ", "SELECT 2")
        ascii_name = store.create("Orders", "SELECT 3")
        unicode_name = store.create("Ä CLI 参数查询", "SELECT 4")

        self.assertEqual(store.find("Σ")["id"], uppercase_sigma["id"])
        self.assertEqual(store.find("σ")["id"], lowercase_sigma["id"])
        self.assertIsNone(store.find("ς"))
        self.assertEqual(store.find("orders")["id"], ascii_name["id"])
        self.assertEqual(store.find("ä cli 参数查询")["id"], unicode_name["id"])

    def test_web_reopen_binds_parameters_pages_exports_and_keeps_database_read_only(self) -> None:
        with sqlite3.connect(self.database_path) as connection:
            before = connection.execute("SELECT * FROM orders ORDER BY order_id").fetchall()

        with patch.dict(os.environ, {"SQLITE_SCOUT_DATA_DIR": str(self.root / "data")}):
            first_client = create_app(self.database_path).test_client()
            self.assertEqual(first_client.get("/query-notebook/").status_code, 200)
            created = first_client.post(
                "/query-notebook/api/query-notebook",
                json={
                    "name": "客户订单",
                    "sql": ORDER_QUERY,
                    "parameter_descriptions": {
                        "customer_id": "客户编号",
                        "start_date": "开始日期",
                        "end_date": "结束日期",
                    },
                },
            )
            self.assertEqual(created.status_code, 201)
            query_id = created.get_json()["query"]["id"]
            self.assertEqual(created.get_json()["query"]["database_source"], str(self.database_path.resolve()))

            # 构造新的应用实例，模拟程序关闭后再次启动。
            client = create_app(self.database_path).test_client()
            listed = client.get("/query-notebook/api/query-notebook").get_json()["queries"]
            self.assertEqual([query["id"] for query in listed], [query_id])
            parameters = {"customer_id": 7, "start_date": "2025-01-01", "end_date": "2025-12-31"}
            first_page = client.post(
                f"/query-notebook/api/query-notebook/{query_id}/run",
                json={"parameters": parameters, "page": 1, "page_size": 1},
            ).get_json()
            second_page = client.post(
                f"/query-notebook/api/query-notebook/{query_id}/run",
                json={"parameters": parameters, "page": 2, "page_size": 1},
            ).get_json()
            other_customer = client.post(
                f"/query-notebook/api/query-notebook/{query_id}/run",
                json={"parameters": {**parameters, "customer_id": 9}},
            ).get_json()

            self.assertEqual(first_page["rows"], [[101, 7, "2025-01-03", 12.5]])
            self.assertEqual(second_page["rows"], [[102, 7, "2025-02-04", 28.0]])
            self.assertEqual(other_customer["rows"], [[201, 9, "2025-02-10", 45.0]])
            self.assertEqual(first_page["pages"], 2)

            exported = client.post(
                f"/query-notebook/api/query-notebook/{query_id}/csv",
                json={"parameters": {**parameters, "customer_id": 9}},
            )
            self.assertEqual(exported.status_code, 200)
            csv_rows = list(csv.reader(io.StringIO(exported.get_data(as_text=True).lstrip("\ufeff"))))
            self.assertEqual(csv_rows, [["order_id", "customer_id", "order_date", "total"], ["201", "9", "2025-02-10", "45.0"]])

            write_query = client.post(
                "/query-notebook/api/query-notebook",
                json={"name": "禁止写入", "sql": "UPDATE orders SET total = 0"},
            ).get_json()["query"]
            denied = client.post(f"/query-notebook/api/query-notebook/{write_query['id']}/run", json={})
            self.assertEqual(denied.status_code, 400)

        with sqlite3.connect(self.database_path) as connection:
            after = connection.execute("SELECT * FROM orders ORDER BY order_id").fetchall()
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
