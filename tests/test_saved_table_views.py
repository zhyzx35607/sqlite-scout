"""通过真实 Flask 与 SQLite 验证命名表格视图的保存和恢复。"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlite_scout.saved_table_views import SavedTableViewsStore
from sqlite_scout.web import create_app


class SavedTableViewsTests(unittest.TestCase):
    def test_store_persists_table_state_and_rejects_invalid_views(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "shop.sqlite3"
            other_database = root / "other.sqlite3"
            storage = root / "saved-views.sqlite3"
            state = {
                "table": "orders",
                "filters": [{"field": "status", "op": "eq", "value": "未支付"}],
                "search": "客户",
                "sort_by": "total",
                "descending": True,
                "columns": ["total", "order_id"],
                "column_order": ["total", "status", "order_id"],
            }

            created = SavedTableViewsStore(storage).create(database, "未支付订单", state)
            reopened = SavedTableViewsStore(storage)

            self.assertEqual(reopened.get(database, created["id"])["state"], state)
            self.assertEqual(reopened.list(other_database), [])
            with self.assertRaisesRegex(ValueError, "必须指定数据表"):
                reopened.create(database, "无效视图", {"filters": []})

    def test_two_table_views_survive_restart_and_restore_browser_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "orders-and-jobs.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    """
                    CREATE TABLE orders (order_id INTEGER, status TEXT, total REAL, customer TEXT);
                    INSERT INTO orders VALUES
                        (1, '未支付', 18.5, '林一'),
                        (2, '已支付', 42.0, '周二'),
                        (3, '未支付', 75.0, '陈三');
                    CREATE TABLE jobs (task_id INTEGER, status TEXT, failed_at TEXT, worker TEXT);
                    INSERT INTO jobs VALUES
                        (11, '失败', '2026-12-08', 'worker-a'),
                        (12, '完成', '2026-12-09', 'worker-b'),
                        (13, '失败', '2026-12-10', 'worker-c');
                    """
                )

            orders_state = {
                "table": "orders",
                "filters": [{"field": "status", "op": "eq", "value": "未支付"}],
                "search": "",
                "sort_by": "total",
                "descending": True,
                "columns": ["total", "order_id"],
                "column_order": ["total", "status", "order_id", "customer"],
            }
            jobs_state = {
                "table": "jobs",
                "filters": [{"field": "status", "op": "eq", "value": "失败"}],
                "search": "",
                "sort_by": "failed_at",
                "descending": True,
                "columns": ["worker", "task_id"],
                "column_order": ["worker", "failed_at", "task_id", "status"],
            }

            with patch.dict(os.environ, {"SQLITE_SCOUT_DATA_DIR": str(root / "app-data")}):
                first_client = create_app(database).test_client()
                orders_created = first_client.post(
                    "/api/saved-views", json={"name": "未支付订单", **orders_state}
                )
                jobs_created = first_client.post(
                    "/api/saved-views", json={"name": "最近失败任务", **jobs_state}
                )
                self.assertEqual(orders_created.status_code, 201)
                self.assertEqual(jobs_created.status_code, 201)

                orders_id = orders_created.json["view"]["id"]
                renamed = first_client.patch(
                    f"/api/saved-views/{orders_id}", json={"name": "待付款订单"}
                )
                self.assertEqual(renamed.status_code, 200)
                self.assertEqual(renamed.json["view"]["name"], "待付款订单")

                # 新建应用实例模拟 Web 服务重启，再从持久化清单读取并逐个应用视图状态。
                reopened_client = create_app(database).test_client()
                saved_views = {view["name"]: view for view in reopened_client.get(
                    "/api/saved-views"
                ).json["views"]}
                self.assertEqual(set(saved_views), {"待付款订单", "最近失败任务"})

                for name, expected_state, expected_rows in (
                    ("待付款订单", orders_state, [[75.0, 3], [18.5, 1]]),
                    ("最近失败任务", jobs_state, [["worker-c", 13], ["worker-a", 11]]),
                ):
                    view = saved_views[name]
                    state = {key: view[key] for key in expected_state}
                    self.assertEqual(state, expected_state)
                    result = reopened_client.post("/api/table-browser", json=state)
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.json["columns"], expected_state["columns"])
                    self.assertEqual(result.json["rows"], expected_rows)

                deleted = reopened_client.delete(f"/api/saved-views/{jobs_created.json['view']['id']}")
                self.assertEqual(deleted.status_code, 200)
                self.assertEqual(deleted.json, {"deleted": True})
                self.assertEqual(
                    [view["name"] for view in reopened_client.get("/api/saved-views").json["views"]],
                    ["待付款订单"],
                )


if __name__ == "__main__":
    unittest.main()
