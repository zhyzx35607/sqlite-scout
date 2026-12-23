"""外键关联记录查询的精简真实 SQLite 烟测。"""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from examples.related_records.create_demo import create_demo_database
from sqlite_scout.cli import main
from sqlite_scout.db import SQLiteReader
from sqlite_scout.related_records import record_payload, related_payload
from sqlite_scout.web import create_app


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE customers (
                region TEXT NOT NULL,
                customer_no INTEGER NOT NULL,
                name TEXT NOT NULL,
                PRIMARY KEY (region, customer_no)
            );
            CREATE TABLE orders (
                store_id TEXT NOT NULL,
                order_id INTEGER NOT NULL,
                region TEXT,
                customer_no INTEGER,
                PRIMARY KEY (store_id, order_id),
                FOREIGN KEY (region, customer_no)
                    REFERENCES customers (region, customer_no)
            );
            CREATE TABLE order_items (
                store_id TEXT NOT NULL,
                order_id INTEGER NOT NULL,
                line_no INTEGER NOT NULL,
                sku TEXT NOT NULL,
                PRIMARY KEY (store_id, order_id, line_no),
                FOREIGN KEY (store_id, order_id)
                    REFERENCES orders (store_id, order_id)
            );
            INSERT INTO customers VALUES ('北区', 10, '林客户');
            INSERT INTO customers VALUES ('南区', 20, '周客户');
            INSERT INTO orders VALUES ('A', 101, '北区', 10);
            INSERT INTO orders VALUES ('A', 102, NULL, 10);
            INSERT INTO orders VALUES ('A', 103, '无此区域', 999);
            INSERT INTO order_items VALUES ('A', 101, 1, '商品-1');
            """
        )


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RelatedRowsTests(unittest.TestCase):
    def test_demo_database_generator_does_not_overwrite_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "existing.sqlite"
            original = b"keep existing file"
            database.write_bytes(original)

            with self.assertRaises(FileExistsError):
                create_demo_database(database)

            self.assertEqual(database.read_bytes(), original)

    def test_related_cli_lists_relation_ids_and_paginates_selected_relation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "related-cli.sqlite3"
            create_database(database)
            with sqlite3.connect(database) as connection:
                connection.execute("INSERT INTO order_items VALUES ('A', 101, 2, '商品-2')")

            output = io.StringIO()
            with redirect_stdout(output):
                result = main(
                    [
                        "related",
                        str(database),
                        "orders",
                        "--key",
                        '{"store_id":"A","order_id":101}',
                    ]
                )
            self.assertEqual(result, 0)
            self.assertIn("关系ID：out:0", output.getvalue())
            self.assertIn("关系ID：in:order_items:0", output.getvalue())

            output = io.StringIO()
            with redirect_stdout(output):
                result = main(
                    [
                        "related",
                        str(database),
                        "orders",
                        "--key",
                        '{"store_id":"A","order_id":101}',
                        "--relation",
                        "in:order_items:0",
                        "--page",
                        "2",
                        "--page-size",
                        "1",
                    ]
                )
            self.assertEqual(result, 0)
            self.assertIn("第 2 页 / 共 2 页", output.getvalue())
            self.assertIn("商品-2", output.getvalue())

    def test_related_cli_selected_relation_without_matches_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "related-cli-empty.sqlite3"
            create_database(database)
            output = io.StringIO()
            with redirect_stdout(output):
                result = main(
                    [
                        "related",
                        str(database),
                        "orders",
                        "--key",
                        '{"store_id":"A","order_id":102}',
                        "--relation",
                        "out:0",
                    ]
                )
            self.assertEqual(result, 0)
            self.assertIn("没有匹配的关联记录", output.getvalue())

    def test_related_cli_rejects_pagination_without_relation(self) -> None:
        output = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            result = main(["related", "database.sqlite", "orders", "--key", "{}", "--page", "2"])
        self.assertEqual(result, 2)
        self.assertIn("--page 和 --page-size 只能与 --relation 一起使用", errors.getvalue())

    def test_web_related_api_decodes_blob_record_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "blob-foreign-key.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    """
                    CREATE TABLE parents (id BLOB PRIMARY KEY, name TEXT);
                    CREATE TABLE children (
                        child_id INTEGER PRIMARY KEY,
                        parent_id BLOB REFERENCES parents(id)
                    );
                    INSERT INTO parents VALUES (X'000102', '父记录');
                    INSERT INTO children VALUES (1, X'000102');
                    """
                )

            client = create_app(database).test_client()
            encoded_key = {"id": {"base64": "AAEC"}}
            detail = client.get(
                "/api/record/parents",
                query_string={"key": json.dumps(encoded_key)},
            )
            self.assertEqual(detail.status_code, 200, detail.get_json())
            relation = next(
                item for item in detail.get_json()["relationships"] if item["direction"] == "incoming"
            )
            related = client.get(
                "/api/related/parents",
                query_string={
                    "key": json.dumps(detail.get_json()["record_key"]),
                    "relation": relation["id"],
                },
            )

            self.assertEqual(related.status_code, 200, related.get_json())
            self.assertEqual(related.get_json()["rows"], [{"child_id": 1, "parent_id": {"base64": "AAEC"}}])

            child_detail = client.get(
                "/api/record/children",
                query_string={"key": json.dumps({"child_id": 1})},
            )
            self.assertEqual(child_detail.status_code, 200, child_detail.get_json())
            parent_relation = next(
                item
                for item in child_detail.get_json()["relationships"]
                if item["direction"] == "outgoing"
            )
            related_parent = client.get(
                "/api/related/children",
                query_string={
                    "key": json.dumps(child_detail.get_json()["record_key"]),
                    "relation": parent_relation["id"],
                },
            )

            self.assertEqual(related_parent.status_code, 200, related_parent.get_json())
            self.assertEqual(related_parent.get_json()["record_keys"], [encoded_key])

    def test_incoming_foreign_key_uses_parent_collation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "collation.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    """
                    CREATE TABLE parents (code TEXT COLLATE NOCASE UNIQUE, name TEXT);
                    CREATE TABLE children (
                        child_id INTEGER PRIMARY KEY,
                        parent_code TEXT REFERENCES parents(code)
                    );
                    INSERT INTO parents VALUES ('A', '父记录');
                    INSERT INTO children VALUES (1, 'a');
                    """
                )

            with SQLiteReader(database) as reader:
                parent = record_payload(reader.connection, "parents", {"__rowid__": 1})
                relation = next(
                    item for item in parent["relationships"] if item["direction"] == "incoming"
                )
                children = related_payload(
                    reader.connection, "parents", parent["record_key"], relation["id"]
                )

            self.assertEqual(relation["count"], 1)
            self.assertEqual(children["rows"], [{"child_id": 1, "parent_code": "a"}])

    def test_record_with_null_composite_primary_key_can_be_opened(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "nullable-key.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute(
                    "CREATE TABLE records (region TEXT, sequence INTEGER, body TEXT, PRIMARY KEY (region, sequence))"
                )
                connection.execute("INSERT INTO records VALUES (NULL, 7, '可查看')")

            with SQLiteReader(database) as reader:
                payload = record_payload(
                    reader.connection, "records", {"region": None, "sequence": 7}
                )

            self.assertEqual(payload["values"], {"region": None, "sequence": 7, "body": "可查看"})

    def test_related_rows_keep_generated_columns_in_schema_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "generated.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    """
                    CREATE TABLE customers (
                        customer_id INTEGER PRIMARY KEY,
                        first_name TEXT NOT NULL,
                        last_name TEXT NOT NULL,
                        display_name TEXT GENERATED ALWAYS AS (first_name || ' ' || last_name) STORED,
                        name_length INTEGER GENERATED ALWAYS AS (length(first_name || last_name)) VIRTUAL
                    );
                    CREATE TABLE orders (
                        order_id INTEGER PRIMARY KEY,
                        customer_id INTEGER REFERENCES customers(customer_id)
                    );
                    INSERT INTO customers (customer_id, first_name, last_name) VALUES (1, '林', '客户');
                    INSERT INTO orders VALUES (101, 1);
                    """
                )

            with SQLiteReader(database) as reader:
                order = record_payload(reader.connection, "orders", {"order_id": 101})
                relation = next(item for item in order["relationships"] if item["direction"] == "outgoing")
                related = related_payload(
                    reader.connection, "orders", order["record_key"], relation["id"]
                )

            self.assertEqual(
                related["columns"],
                ["customer_id", "first_name", "last_name", "display_name", "name_length"],
            )
            self.assertEqual(
                related["rows"],
                [{
                    "customer_id": 1,
                    "first_name": "林",
                    "last_name": "客户",
                    "display_name": "林 客户",
                    "name_length": 3,
                }],
            )

    def test_foreign_key_column_case_uses_schema_spelling(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "case.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    """
                    CREATE TABLE Parent (ID INTEGER PRIMARY KEY, name TEXT);
                    CREATE TABLE Child (
                        child_id INTEGER PRIMARY KEY,
                        parent_ID INTEGER,
                        FOREIGN KEY (parent_ID) REFERENCES parent(id)
                    );
                    INSERT INTO Parent VALUES (1, '上级记录');
                    INSERT INTO Child VALUES (10, 1);
                    """
                )

            with SQLiteReader(database) as reader:
                child = record_payload(reader.connection, "Child", {"child_id": 10})
                parent_relation = next(
                    item for item in child["relationships"] if item["direction"] == "outgoing"
                )
                self.assertEqual(parent_relation["table"], "Parent")
                self.assertEqual(parent_relation["count"], 1)
                self.assertEqual(
                    parent_relation["columns"],
                    [
                        {"record_column": "parent_ID", "related_column": "ID"},
                    ],
                )
                related_parent = related_payload(
                    reader.connection, "Child", child["record_key"], parent_relation["id"]
                )
                self.assertEqual(related_parent["rows"], [{"ID": 1, "name": "上级记录"}])

                parent = record_payload(reader.connection, "Parent", {"ID": 1})
                child_relation = next(
                    item
                    for item in parent["relationships"]
                    if item["direction"] == "incoming" and item["table"] == "Child"
                )
                self.assertEqual(child_relation["count"], 1)
                related_child = related_payload(
                    reader.connection, "Parent", parent["record_key"], child_relation["id"]
                )
                self.assertEqual(related_child["rows"][0]["parent_ID"], 1)

    def test_foreign_key_column_matching_only_folds_ascii_letters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "unicode-column.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    '''
                    CREATE TABLE parent (ss TEXT UNIQUE, "ß" TEXT UNIQUE);
                    CREATE TABLE child (
                        child_id INTEGER PRIMARY KEY,
                        parent_value TEXT REFERENCES parent(ss)
                    );
                    INSERT INTO parent VALUES ('target', 'different');
                    INSERT INTO child VALUES (1, 'target');
                    '''
                )

            with SQLiteReader(database) as reader:
                child = record_payload(reader.connection, "child", {"child_id": 1})
                relation = next(
                    item for item in child["relationships"] if item["direction"] == "outgoing"
                )
                related = related_payload(
                    reader.connection, "child", child["record_key"], relation["id"]
                )

            self.assertEqual(relation["columns"][0]["related_column"], "ss")
            self.assertEqual(relation["count"], 1)
            self.assertEqual(related["rows"], [{"ss": "target", "ß": "different"}])

    def test_foreign_key_table_matching_only_folds_ascii_letters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "unicode-table.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    '''
                    CREATE TABLE ss (id INTEGER PRIMARY KEY, name TEXT);
                    CREATE TABLE "ß" (id INTEGER PRIMARY KEY, name TEXT);
                    CREATE TABLE child (
                        child_id INTEGER PRIMARY KEY,
                        target_id INTEGER REFERENCES "ß"(id)
                    );
                    INSERT INTO ss VALUES (2, 'ASCII table');
                    INSERT INTO "ß" VALUES (1, 'Unicode table');
                    INSERT INTO child VALUES (1, 1);
                    '''
                )

            with SQLiteReader(database) as reader:
                child = record_payload(reader.connection, "child", {"child_id": 1})
                relation = next(
                    item for item in child["relationships"] if item["direction"] == "outgoing"
                )
                related = related_payload(
                    reader.connection, "child", child["record_key"], relation["id"]
                )

            self.assertEqual(relation["table"], "ß")
            self.assertEqual(relation["count"], 1)
            self.assertEqual(related["rows"], [{"id": 1, "name": "Unicode table"}])

    def test_incoming_foreign_key_pagination_is_stable_and_reports_totals(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "orders.sqlite3"
            create_database(database)
            with sqlite3.connect(database) as connection:
                connection.executemany(
                    "INSERT INTO order_items VALUES ('A', 101, ?, ?)",
                    [(line_no, f"商品-{line_no}") for line_no in range(2, 6)],
                )

            with SQLiteReader(database) as reader:
                order = record_payload(
                    reader.connection, "orders", {"store_id": "A", "order_id": 101}
                )
                relation = next(
                    item
                    for item in order["relationships"]
                    if item["direction"] == "incoming" and item["table"] == "order_items"
                )
                first_page = related_payload(
                    reader.connection,
                    "orders",
                    order["record_key"],
                    relation["id"],
                    page=1,
                    page_size=2,
                )
                middle_page = related_payload(
                    reader.connection,
                    "orders",
                    order["record_key"],
                    relation["id"],
                    page=2,
                    page_size=2,
                )
                last_page = related_payload(
                    reader.connection,
                    "orders",
                    order["record_key"],
                    relation["id"],
                    page=3,
                    page_size=2,
                )
                out_of_range_page = related_payload(
                    reader.connection,
                    "orders",
                    order["record_key"],
                    relation["id"],
                    page=4,
                    page_size=2,
                )

            self.assertEqual(
                [
                    row["line_no"]
                    for page in (first_page, middle_page, last_page)
                    for row in page["rows"]
                ],
                [1, 2, 3, 4, 5],
            )
            self.assertEqual(middle_page["total"], 5)
            self.assertEqual(middle_page["pages"], 3)
            self.assertEqual([row["line_no"] for row in last_page["rows"]], [5])
            self.assertEqual(out_of_range_page["total"], 5)
            self.assertEqual(out_of_range_page["pages"], 3)
            self.assertEqual(out_of_range_page["rows"], [])

    def test_composite_foreign_keys_work_in_both_directions_on_readonly_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "orders.sqlite3"
            create_database(database)
            original_digest = digest(database)

            with SQLiteReader(database) as reader:
                connection = reader.connection
                self.assertEqual(connection.execute("PRAGMA query_only").fetchone()[0], 1)

                order = record_payload(connection, "orders", {"store_id": "A", "order_id": 101})
                customer_relation = next(
                    item for item in order["relationships"] if item["direction"] == "outgoing"
                )
                self.assertEqual(customer_relation["table"], "customers")
                self.assertEqual(customer_relation["count"], 1)
                self.assertEqual(
                    customer_relation["columns"],
                    [
                        {"record_column": "region", "related_column": "region"},
                        {"record_column": "customer_no", "related_column": "customer_no"},
                    ],
                )
                customer_rows = related_payload(
                    connection, "orders", order["record_key"], customer_relation["id"]
                )
                self.assertEqual(customer_rows["rows"], [{"region": "北区", "customer_no": 10, "name": "林客户"}])

                customer = record_payload(
                    connection, "customers", {"region": "北区", "customer_no": 10}
                )
                orders_relation = next(
                    item
                    for item in customer["relationships"]
                    if item["direction"] == "incoming" and item["table"] == "orders"
                )
                self.assertEqual(orders_relation["count"], 1)
                orders = related_payload(
                    connection,
                    "customers",
                    customer["record_key"],
                    orders_relation["id"],
                )
                self.assertEqual(orders["rows"][0]["order_id"], 101)
                self.assertEqual(orders["relation"]["columns"][0]["related_column"], "region")

                item = record_payload(
                    connection,
                    "order_items",
                    {"store_id": "A", "order_id": 101, "line_no": 1},
                )
                order_relation = next(
                    item for item in item["relationships"] if item["direction"] == "outgoing"
                )
                self.assertEqual(order_relation["table"], "orders")
                self.assertEqual(order_relation["count"], 1)

            self.assertEqual(digest(database), original_digest)

    def test_null_and_unmatched_composite_foreign_keys_have_no_related_rows(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "orders.sqlite3"
            create_database(database)

            with SQLiteReader(database) as reader:
                for order_id in (102, 103):
                    payload = record_payload(
                        reader.connection,
                        "orders",
                        {"store_id": "A", "order_id": order_id},
                    )
                    customer_relation = next(
                        item
                        for item in payload["relationships"]
                        if item["direction"] == "outgoing"
                    )
                    self.assertEqual(customer_relation["count"], 0)
                    rows = related_payload(
                        reader.connection,
                        "orders",
                        payload["record_key"],
                        customer_relation["id"],
                    )
                    self.assertEqual(rows["total"], 0)
                    self.assertEqual(rows["rows"], [])


if __name__ == "__main__":
    unittest.main()
