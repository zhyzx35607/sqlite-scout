"""数据字典 CLI 与网页字段复制的真实 SQLite 冒烟测试。"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path

from sqlite_scout.web import create_app


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_DATABASE = ROOT / "examples" / "related_rows" / "shop.db"
DEFAULT_EXAMPLE_DATABASE = ROOT / "examples" / "snapshot_diff" / "after.db"


class _CopyButtons(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.payloads: list[str] = []
        self.labels: list[str] = []
        self._copying = False
        self._label: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "button" and "copy-field" in (attributes.get("class") or "").split():
            self._copying = True
            self._label = []
            self.payloads.append(attributes.get("data-copy") or "")

    def handle_data(self, data: str) -> None:
        if self._copying:
            self._label.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "button" and self._copying:
            self.labels.append("".join(self._label).strip())
            self._copying = False


class DataDictionarySmokeTests(unittest.TestCase):
    @staticmethod
    def run_cli(database: Path, *arguments: str) -> str:
        environment = os.environ.copy()
        source_path = str(ROOT / "src")
        environment["PYTHONPATH"] = os.pathsep.join(
            part for part in (source_path, environment.get("PYTHONPATH", "")) if part
        )
        completed = subprocess.run(
            [sys.executable, "-m", "sqlite_scout", "data-dictionary", str(database), *arguments],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode:
            raise AssertionError(completed.stderr)
        return completed.stdout

    def test_cli_extracts_and_searches_the_example_database_schema(self) -> None:
        with sqlite3.connect(EXAMPLE_DATABASE) as connection:
            table_names = [
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            ]
            orders_columns = connection.execute("PRAGMA table_info(orders)").fetchall()
            orders_indexes = connection.execute("PRAGMA index_list(orders)").fetchall()

        markdown = self.run_cli(EXAMPLE_DATABASE, "--markdown", "-")
        for table_name in table_names:
            self.assertIn(f"## 表：{table_name}", markdown)
        for column in orders_columns:
            name, declared_type, not_null, default, primary_key_position = column[1:6]
            self.assertIn(f"| {name} | {declared_type or '无类型'} |", markdown)
            if primary_key_position:
                self.assertIn("主键", markdown)
            if default is not None:
                self.assertIn(str(default), markdown)
        for index in orders_indexes:
            self.assertIn(index[1], markdown)

        searched = self.run_cli(EXAMPLE_DATABASE, "--search", "customer_id", "--markdown", "-")
        self.assertIn("customer_id", searched)
        self.assertIn("idx_orders_customer", searched)
        self.assertNotIn("unit_price", searched)

        with sqlite3.connect(DEFAULT_EXAMPLE_DATABASE) as connection:
            channel = next(row for row in connection.execute("PRAGMA table_info(orders)") if row[1] == "channel")
        self.assertEqual(channel[4], "'网页'")
        defaults = self.run_cli(DEFAULT_EXAMPLE_DATABASE, "--search", "channel", "--markdown", "-")
        self.assertIn("'网页'", defaults)

    def test_web_search_lists_field_copy_payloads_with_schema_details(self) -> None:
        client = create_app(EXAMPLE_DATABASE).test_client()
        searched = client.get("/schema-catalog/?q=customer_id")
        self.assertEqual(searched.status_code, 200)
        self.assertIn("customer_id", searched.get_data(as_text=True))

        page = client.get("/schema-catalog/")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn("navigator.clipboard.writeText", html)
        self.assertIn("已复制", html)
        buttons = _CopyButtons()
        buttons.feed(html)
        self.assertTrue(buttons.payloads)
        self.assertTrue(all(label == "复制字段信息" for label in buttons.labels))
        order_id_payload = next(
            payload for payload in buttons.payloads
            if "orders" in payload and "order_id" in payload
        )
        self.assertIn("INTEGER", order_id_payload)
        self.assertRegex(order_id_payload.casefold(), r"主键|primary.?key|pk")
        self.assertIn("非空约束：", order_id_payload)

        default_page = create_app(DEFAULT_EXAMPLE_DATABASE).test_client().get("/schema-catalog/")
        default_buttons = _CopyButtons()
        default_buttons.feed(default_page.get_data(as_text=True))
        channel_payload = next(
            payload for payload in default_buttons.payloads
            if "orders" in payload and "channel" in payload
        )
        self.assertIn("TEXT", channel_payload)
        self.assertIn("'网页'", channel_payload)


if __name__ == "__main__":
    unittest.main()
