import sqlite3
import unittest

from sqlite_scout.query_plan_viewer import explain_query_plan, query_plan_tree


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
