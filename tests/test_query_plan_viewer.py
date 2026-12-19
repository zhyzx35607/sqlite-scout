import sqlite3
import unittest

from sqlite_scout.query_plan_viewer import (
    explain_query_plan,
    normalize_query_plan_sql,
    query_plan_tree,
    summarize_query_plan,
)


class QueryPlanViewerTests(unittest.TestCase):
    def test_normalizes_explain_prefixes_and_sql_comments(self):
        cases = (
            ("/* leading */ EXPLAIN QUERY PLAN SELECT 1", "SELECT 1", True),
            ("-- leading\nEXPLAIN /* mid */ QUERY /* mid */ PLAN SELECT 1", "SELECT 1", True),
            ("\ufeff\n-- leading\nSELECT '-- /*' AS value", "SELECT '-- /*' AS value", False),
            ('SELECT "-- /*" AS value', 'SELECT "-- /*" AS value', False),
            ("EXPLAIN SELECT 1", "SELECT 1", True),
            ("EXPLAIN QUERY PLAN", "", True),
            ("EXPLAIN", "", True),
            ("SELECT [identifier]]--comment]", "SELECT [identifier]]", False),
        )

        for sql, expected_statement, expected_explain in cases:
            with self.subTest(sql=sql):
                self.assertEqual(
                    normalize_query_plan_sql(sql),
                    (expected_statement, expected_explain),
                )

    def test_explain_query_plan_rejects_empty_and_comment_only_sql(self):
        connection = sqlite3.connect(":memory:")

        for sql in ("", " \ufeff ", "/* comment */", "-- comment\n"):
            with self.subTest(sql=sql):
                with self.assertRaisesRegex(ValueError, "请输入 SQL 查询"):
                    explain_query_plan(connection, sql)

    def test_explain_query_plan_accepts_sql_with_existing_explain_prefix(self):
        connection = sqlite3.connect(":memory:")

        steps = explain_query_plan(
            connection,
            "/* leading */ EXPLAIN /* mid */ QUERY /* mid */ PLAN SELECT '-- /*'",
        )

        self.assertEqual([step["detail"] for step in steps], ["SCAN CONSTANT ROW"])

    def test_parameterized_plan_matches_sqlite_and_reports_index_and_temp_sort(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(
            "CREATE TABLE orders(customer_id INTEGER, total INTEGER);"
            "CREATE INDEX idx_orders_customer ON orders(customer_id);"
            "INSERT INTO orders VALUES (7, 40), (8, 30);"
        )
        sql = "SELECT total FROM orders WHERE customer_id = :customer ORDER BY total"
        parameters = {"customer": 7}

        actual = explain_query_plan(connection, sql, parameters)
        raw = connection.execute(
            f"EXPLAIN QUERY PLAN {sql}", parameters
        ).fetchall()

        self.assertEqual([step["detail"] for step in actual], [row[3] for row in raw])
        self.assertTrue(
            any(step["uses_index"] and step["index"] == "idx_orders_customer" for step in actual)
        )
        sort = next(step for step in actual if step["kind"] == "temporary_sort")
        self.assertEqual(sort["detail"], "USE TEMP B-TREE FOR ORDER BY")
        self.assertEqual(sort["explanation"], "使用临时 B 树排序结果")

    def test_explaining_mutating_statement_does_not_change_business_rows(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(
            "CREATE TABLE accounts(balance INTEGER);"
            "INSERT INTO accounts VALUES (100);"
        )

        plan = explain_query_plan(connection, "UPDATE accounts SET balance = :balance", {"balance": 0})

        self.assertEqual(connection.execute("SELECT balance FROM accounts").fetchall(), [(100,)])
        self.assertTrue(any(step["detail"] == "SCAN accounts" for step in plan))

    def test_cte_coroutine_scans_are_not_reported_as_full_table_scans(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE users(id INTEGER)")
        queries = (
            "WITH x AS (SELECT 1 AS n) SELECT * FROM x",
            "WITH RECURSIVE x(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM x WHERE n<3) SELECT * FROM x",
            "WITH x AS (SELECT id FROM users LIMIT -1 OFFSET 0) SELECT id FROM x",
        )

        for sql in queries:
            with self.subTest(sql=sql):
                steps = explain_query_plan(connection, sql)
                cte_scans = [step for step in steps if step["detail"] == "SCAN x"]

                self.assertTrue(cte_scans)
                self.assertTrue(all(step["kind"] == "subquery_scan" for step in cte_scans))
                self.assertTrue(all(not step["full_scan"] for step in cte_scans))

        underlying_scan = explain_query_plan(connection, queries[-1])
        users_scan = next(step for step in underlying_scan if step["detail"] == "SCAN users")
        self.assertTrue(users_scan["full_scan"])

    def test_query_plan_tree_follows_sqlite_parent_ids(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript("CREATE TABLE values_table(value INTEGER); INSERT INTO values_table VALUES (1);")
        sql = (
            "SELECT value FROM values_table WHERE value = :left_value "
            "UNION ALL SELECT value FROM values_table WHERE value = :right_value"
        )

        steps = explain_query_plan(connection, sql, {"left_value": 1, "right_value": 2})
        tree = query_plan_tree(steps)

        self.assertEqual(len(tree), 1)
        self.assertEqual(tree[0]["detail"], "COMPOUND QUERY")
        self.assertEqual(
            [child["detail"] for child in tree[0]["children"]],
            ["LEFT-MOST SUBQUERY", "UNION ALL"],
        )
        self.assertEqual(steps[0]["children"], [child["id"] for child in tree[0]["children"]])

    def test_table_names_containing_plan_keywords_are_not_misclassified(self):
        connection = sqlite3.connect(":memory:")
        connection.execute('CREATE TABLE "x USING INDEX" (value INTEGER)')
        connection.execute('CREATE TABLE "x VIRTUAL TABLE suffix" (value INTEGER)')
        connection.execute('CREATE INDEX idx_keyword_table_value ON "x USING INDEX" (value)')

        for table in ("x USING INDEX", "x VIRTUAL TABLE suffix"):
            with self.subTest(table=table):
                step = explain_query_plan(connection, f'SELECT * FROM "{table}"')[0]
                self.assertEqual(step["table"], table)
                self.assertFalse(step["uses_index"])
                self.assertTrue(step["full_scan"])

        indexed_step = explain_query_plan(
            connection, 'SELECT * FROM "x USING INDEX" WHERE value = :value', {"value": 1}
        )[0]
        self.assertEqual(indexed_step["table"], "x USING INDEX")
        self.assertEqual(indexed_step["index"], "idx_keyword_table_value")
        self.assertTrue(indexed_step["uses_index"])
        self.assertFalse(indexed_step["full_scan"])

    def test_left_join_reports_table_scan_primary_key_lookup_and_join_order(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(
            "CREATE TABLE orders(customer_id INTEGER, total INTEGER);"
            "CREATE TABLE customers(customer_id INTEGER PRIMARY KEY, name TEXT);"
            "INSERT INTO orders VALUES (7, 40), (8, 30);"
            "INSERT INTO customers VALUES (7, 'A'), (8, 'B');"
        )
        sql = (
            "SELECT orders.total, customers.name FROM orders "
            "LEFT JOIN customers ON customers.customer_id = orders.customer_id "
            "WHERE orders.customer_id >= :minimum_customer_id"
        )

        steps = explain_query_plan(connection, sql, {"minimum_customer_id": 7})
        summary = summarize_query_plan(steps)
        orders = next(step for step in steps if step.get("table") == "orders")
        customers = next(step for step in steps if step.get("table") == "customers")

        self.assertEqual([step["detail"] for step in steps], [
            "SCAN orders",
            "SEARCH customers USING INTEGER PRIMARY KEY (rowid=?) LEFT-JOIN",
        ])
        self.assertTrue(orders["full_scan"])
        self.assertEqual((orders["join_order"], orders["join_total"]), (1, 2))
        self.assertEqual(orders["join_algorithm"], "nested_loop")
        self.assertEqual(customers["index"], "INTEGER PRIMARY KEY")
        self.assertTrue(customers["uses_index"])
        self.assertEqual((customers["join_order"], customers["join_total"]), (2, 2))
        self.assertEqual(customers["join_type"], "LEFT JOIN")
        self.assertEqual(customers["summary"], "连接步骤 2/2（左连接）：通过索引 INTEGER PRIMARY KEY 检索 customers")
        self.assertEqual(summary["joins"], [{
            "algorithm": "nested_loop",
            "step_ids": [orders["id"], customers["id"]],
            "tables": ["orders", "customers"],
        }])

    def test_multi_index_or_children_are_not_reported_as_join_steps(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(
            "CREATE TABLE records(first_value INTEGER, second_value INTEGER);"
            "CREATE INDEX idx_records_first ON records(first_value);"
            "CREATE INDEX idx_records_second ON records(second_value);"
        )

        steps = explain_query_plan(
            connection,
            "SELECT * FROM records WHERE first_value = :first OR second_value = :second",
            {"first": 1, "second": 2},
        )

        self.assertTrue(any(step["kind"] == "multi_index_or" for step in steps))
        self.assertTrue(all("join_order" not in step for step in steps))
        self.assertEqual(summarize_query_plan(steps)["joins"], [])
