import sqlite3
import unittest

from sqlite_scout.query_plan_viewer import (
    explain_query_plan,
    query_plan_tree,
    summarize_query_plan,
)


class QueryPlanViewerTests(unittest.TestCase):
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

        for table in ("x USING INDEX", "x VIRTUAL TABLE suffix"):
            with self.subTest(table=table):
                step = explain_query_plan(connection, f'SELECT * FROM "{table}"')[0]
                self.assertEqual(step["table"], table)
                self.assertFalse(step["uses_index"])
                self.assertTrue(step["full_scan"])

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

    def test_nested_cte_name_collision_keeps_unresolved_scan_detail(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(
            "CREATE TABLE q(value INTEGER);"
            "CREATE TABLE records(value INTEGER);"
        )
        sql = (
            "SELECT * FROM q WHERE EXISTS ("
            "WITH q AS MATERIALIZED (SELECT value FROM records) "
            "SELECT * FROM q)"
        )

        steps = explain_query_plan(connection, sql)
        outer_scan = next(step for step in steps if step["detail"] == "SCAN q")
        cte_scan = next(step for step in steps if step["detail"] == "SCAN q" and step["parent"] != outer_scan["parent"])

        self.assertEqual(outer_scan["kind"], "other")
        self.assertEqual(outer_scan["summary"], outer_scan["detail"])
        self.assertFalse(outer_scan["full_scan"])
        self.assertEqual(cte_scan["kind"], "materialized_scan")
        self.assertFalse(cte_scan["full_scan"])

    def test_shared_materialized_cte_reference_in_another_scope_is_unresolved(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE records(value INTEGER)")
        sql = (
            "WITH q AS MATERIALIZED (SELECT value FROM records) "
            "SELECT (SELECT value FROM q), (SELECT value FROM q)"
        )

        steps = explain_query_plan(connection, sql)
        cte_scans = [step for step in steps if step["detail"] == "SCAN q"]

        self.assertEqual(len(cte_scans), 2)
        self.assertEqual(sum(step["kind"] == "materialized_scan" for step in cte_scans), 1)
        unresolved = next(step for step in cte_scans if step["kind"] == "other")
        self.assertEqual(unresolved["summary"], unresolved["detail"])
        self.assertFalse(unresolved["full_scan"])

    def test_parenthesized_indexed_column_keeps_index_name(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(
            'CREATE TABLE unusual("a(b)" INTEGER);'
            'CREATE INDEX idx_unusual_column ON unusual("a(b)");'
        )

        step = explain_query_plan(connection, 'SELECT * FROM unusual WHERE "a(b)" = 1')[0]

        self.assertEqual(
            step["detail"],
            "SEARCH unusual USING COVERING INDEX idx_unusual_column (a(b)=?)",
        )
        self.assertEqual(step["index"], "idx_unusual_column")
        self.assertTrue(step["uses_index"])
        self.assertEqual(step["kind"], "index_search")
