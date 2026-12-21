"""正式多字段重复记录分析的测试。"""

import contextlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlite_scout.cli import main
from sqlite_scout.duplicates import find_duplicates


class DuplicateRowsApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row

    def tearDown(self) -> None:
        self.connection.close()

    def test_uses_declared_collations_and_preserves_spaces(self) -> None:
        self.connection.execute(
            "CREATE TABLE contacts ("
            "id INTEGER PRIMARY KEY, "
            "name TEXT COLLATE NOCASE NOT NULL, "
            "code TEXT COLLATE BINARY NOT NULL, "
            "payload TEXT NOT NULL)"
        )
        self.connection.executemany(
            "INSERT INTO contacts VALUES (?, ?, ?, ?)",
            [
                (1, "Alice", "A", "first"),
                (2, "alice", "A", "second"),
                (3, "ALICE", "a", "third"),
                (4, "alice", "a", "fourth"),
                (5, "Alice", "A ", "fifth"),
                (6, "ALICE", "A ", "sixth"),
            ],
        )

        result = find_duplicates(self.connection, "contacts", ["name", "code"])

        self.assertEqual(result["fields"], ["name", "code"])
        self.assertEqual(result["duplicate_count"], 3)
        self.assertEqual(result["duplicate_row_count"], 6)
        groups_by_code = {
            next(iter({record["row"]["code"] for record in group["records"]})): group
            for group in result["duplicates"]
        }
        self.assertEqual(set(groups_by_code), {"A", "a", "A "})
        self.assertEqual(
            {record["row"]["name"] for record in groups_by_code["A"]["records"]},
            {"Alice", "alice"},
        )

        for group in result["duplicates"]:
            codes = {record["row"]["code"] for record in group["records"]}
            self.assertEqual(len(codes), 1)
            self.assertIn(next(iter(codes)), {"A", "a", "A "})
            names = {record["row"]["name"].casefold() for record in group["records"]}
            self.assertEqual(names, {"alice"})

    def test_rtrim_collation_and_null_values_follow_sqlite_grouping(self) -> None:
        self.connection.execute(
            "CREATE TABLE contacts ("
            "id INTEGER PRIMARY KEY, "
            "name TEXT COLLATE RTRIM, "
            "payload TEXT NOT NULL)"
        )
        self.connection.executemany(
            "INSERT INTO contacts VALUES (?, ?, ?)",
            [
                (1, "Alice", "first"),
                (2, "Alice ", "second"),
                (3, "Alice  ", "third"),
                (4, None, "null first"),
                (5, None, "null second"),
                (6, "Bob", "unique"),
            ],
        )

        result = find_duplicates(self.connection, "contacts", ["name"])

        self.assertEqual(result["duplicate_count"], 2)
        self.assertEqual(result["duplicate_row_count"], 5)
        groups = {group["key"]["name"]: group for group in result["duplicates"]}
        self.assertEqual(set(groups), {"Alice", None})
        self.assertEqual(
            {record["row"]["name"] for record in groups["Alice"]["records"]},
            {"Alice", "Alice ", "Alice  "},
        )
        self.assertEqual(
            [record["row"]["payload"] for record in groups[None]["records"]],
            ["null first", "null second"],
        )

    def test_integer_primary_key_is_returned_as_locator(self) -> None:
        self.connection.execute(
            "CREATE TABLE events ("
            "id INTEGER PRIMARY KEY, duplicate_key TEXT, payload TEXT)"
        )
        self.connection.executemany(
            "INSERT INTO events VALUES (?, ?, ?)",
            [(7, "same", "first complete row"), (11, "same", "second complete row")],
        )

        result = find_duplicates(self.connection, "events", ["duplicate_key"])

        records = result["duplicates"][0]["records"]
        by_id = {record["row"]["id"]: record for record in records}
        self.assertEqual(set(by_id), {7, 11})
        self.assertEqual(by_id[7]["locator"], {"kind": "primary_key", "values": {"id": 7}})
        self.assertEqual(by_id[11]["locator"], {"kind": "primary_key", "values": {"id": 11}})
        self.assertEqual(by_id[7]["row"]["payload"], "first complete row")
        self.assertEqual(by_id[11]["row"]["payload"], "second complete row")

    def test_table_without_declared_primary_key_uses_rowid_locator(self) -> None:
        self.connection.execute("CREATE TABLE events (duplicate_key TEXT, payload TEXT)")
        self.connection.executemany(
            "INSERT INTO events VALUES (?, ?)",
            [("same", "first"), ("same", "second")],
        )
        source_rows = {
            row["payload"]: row["rowid"]
            for row in self.connection.execute("SELECT rowid, payload FROM events")
        }

        result = find_duplicates(self.connection, "events", ["duplicate_key"])

        records = result["duplicates"][0]["records"]
        self.assertEqual(
            {record["locator"]["values"] for record in records},
            set(source_rows.values()),
        )
        for record in records:
            self.assertEqual(record["locator"]["kind"], "rowid")
            self.assertIsInstance(record["locator"]["values"], int)
            self.assertEqual(
                record["locator"]["values"],
                source_rows[record["row"]["payload"]],
            )

    def test_without_rowid_composite_primary_key_is_returned_as_locator(self) -> None:
        self.connection.execute(
            "CREATE TABLE events ("
            "tenant TEXT NOT NULL, sequence INTEGER NOT NULL, "
            "duplicate_key TEXT NOT NULL, payload TEXT NOT NULL, "
            "PRIMARY KEY (tenant, sequence)) WITHOUT ROWID"
        )
        self.connection.executemany(
            "INSERT INTO events VALUES (?, ?, ?, ?)",
            [
                ("north", 2, "same", "second"),
                ("north", 1, "same", "first"),
            ],
        )

        result = find_duplicates(self.connection, "events", ["duplicate_key"])

        locators = {
            frozenset(record["locator"]["values"].items())
            for record in result["duplicates"][0]["records"]
        }
        self.assertEqual(
            locators,
            {
                frozenset({("tenant", "north"), ("sequence", 1)}),
                frozenset({("tenant", "north"), ("sequence", 2)}),
            },
        )
        for record in result["duplicates"][0]["records"]:
            self.assertEqual(record["locator"]["kind"], "primary_key")
            self.assertEqual(record["row"]["tenant"], "north")

    def test_unique_chinese_rows_report_no_duplicates(self) -> None:
        self.connection.execute('CREATE TABLE "客户" ("姓名" TEXT, "城市" TEXT)')
        self.connection.executemany(
            'INSERT INTO "客户" VALUES (?, ?)',
            [("张三", "北京"), ("李四", "上海")],
        )

        result = find_duplicates(self.connection, "客户", ["姓名", "城市"])

        self.assertEqual(result["duplicates"], [])
        self.assertEqual(result["duplicate_count"], 0)
        self.assertEqual(result["duplicate_row_count"], 0)
        self.assertEqual(result["message"], "未发现重复记录。")


class DuplicateRowsCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database = Path(self.temporary_directory.name) / "duplicates.sqlite"
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                'CREATE TABLE "订单" ('
                '"订单 编号" INTEGER PRIMARY KEY, '
                '"客户 姓名" TEXT COLLATE NOCASE, '
                '"订单 状态" TEXT COLLATE BINARY, '
                '"备注 内容" TEXT)'
            )
            connection.executemany(
                'INSERT INTO "订单" VALUES (?, ?, ?, ?)',
                [
                    (1, "张三", "已付款", "第一条"),
                    (2, "张三", "已付款", "第二条"),
                    (3, "李四", "已发货", "唯一"),
                ],
            )
            connection.execute('CREATE TABLE "唯一客户" ("姓名" TEXT, "城市" TEXT)')
            connection.executemany(
                'INSERT INTO "唯一客户" VALUES (?, ?)',
                [("王五", "广州"), ("赵六", "深圳")],
            )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_formal_command_supports_multiple_fields_and_is_read_only(self) -> None:
        original_database = self.database.read_bytes()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main(
                [
                    "duplicates",
                    str(self.database),
                    "--table",
                    "订单",
                    "--field",
                    "客户 姓名",
                    "--column",
                    "订单 状态",
                ]
            )

        text = output.getvalue()
        self.assertEqual(status, 0)
        self.assertIn("表：订单，分组字段：客户 姓名、订单 状态", text)
        self.assertIn("共发现 1 个重复组，涉及 2 条原始记录。", text)
        self.assertIn('重复键：{"客户 姓名": "张三", "订单 状态": "已付款"}', text)
        self.assertIn('主键：{"订单 编号": 1}', text)
        self.assertIn('原始行：{"订单 编号": 1', text)
        self.assertEqual(self.database.read_bytes(), original_database)

    def test_legacy_duplicate_records_command_remains_available(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main(
                [
                    "duplicate-records",
                    str(self.database),
                    "--table",
                    "订单",
                    "--field",
                    "客户 姓名",
                    "--field",
                    "订单 状态",
                ]
            )

        self.assertEqual(status, 0)
        self.assertIn("共发现 1 个重复组，涉及 2 条原始记录。", output.getvalue())

    def test_formal_command_reports_unique_chinese_table(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = main(
                [
                    "duplicates",
                    str(self.database),
                    "--table",
                    "唯一客户",
                    "--field",
                    "姓名",
                    "--field",
                    "城市",
                ]
            )

        text = output.getvalue()
        self.assertEqual(status, 0)
        self.assertIn("表：唯一客户，分组字段：姓名、城市", text)
        self.assertIn("没有重复记录。", text)
        self.assertNotIn("共发现", text)


if __name__ == "__main__":
    unittest.main()
