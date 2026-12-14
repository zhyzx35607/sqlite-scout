import sqlite3
import unittest

from sqlite_scout.query_plan_viewer import explain_query_plan, format_query_plan, summarize_query_plan


class QueryPlanExplanationTests(unittest.TestCase):
    def test_index_scan_is_not_reported_as_a_full_table_scan(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(
            "CREATE TABLE records(value INTEGER, description TEXT);"
            "CREATE INDEX idx_records_value ON records(value);"
        )

        step = explain_query_plan(
            connection,
            "SELECT description FROM records INDEXED BY idx_records_value",
        )[0]

        self.assertEqual(step["detail"], "SCAN records USING INDEX idx_records_value")
        self.assertEqual(step["kind"], "index_scan")
        self.assertEqual(step["summary"], "扫描索引 idx_records_value（records）")
        self.assertTrue(step["uses_index"])
        self.assertFalse(step["full_scan"])
        self.assertFalse(summarize_query_plan([step])["full_scan"])

    def test_temporary_btree_operations_are_explained_by_purpose(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE records(category TEXT, value INTEGER)")
        queries = (
            ("SELECT value FROM records ORDER BY value", "ORDER BY", "temporary_sort", "排序"),
            (
                "SELECT category, COUNT(*) FROM records GROUP BY category",
                "GROUP BY",
                "temporary_group",
                "对结果分组",
            ),
            (
                "SELECT DISTINCT value FROM records",
                "DISTINCT",
                "temporary_distinct",
                "去除重复结果",
            ),
        )

        for sql, purpose, expected_kind, expected_explanation in queries:
            with self.subTest(purpose=purpose):
                steps = explain_query_plan(connection, sql)
                step = next(item for item in steps if item["detail"].startswith("USE TEMP B-TREE"))
                self.assertEqual(step["detail"], f"USE TEMP B-TREE FOR {purpose}")
                self.assertEqual(step["kind"], expected_kind)
                self.assertIn(expected_explanation, step["explanation"])

    def test_right_part_of_order_by_is_explained_as_temporary_sort(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(
            "CREATE TABLE records(category TEXT, value INTEGER);"
            "CREATE INDEX idx_records_category ON records(category);"
        )

        steps = explain_query_plan(
            connection,
            "SELECT category, value FROM records ORDER BY category, value",
        )
        step = next(item for item in steps if "RIGHT PART OF ORDER BY" in item["detail"])

        self.assertEqual(
            step["detail"], "USE TEMP B-TREE FOR RIGHT PART OF ORDER BY"
        )
        self.assertEqual(step["kind"], "temporary_sort")
        self.assertEqual(step["summary"], "使用临时 B 树排序结果")

    def test_coroutine_result_scan_is_not_reported_as_a_full_table_scan(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE records(value INTEGER)")

        steps = explain_query_plan(
            connection,
            "WITH grouped AS ("
            "SELECT value, COUNT(*) AS count FROM records GROUP BY value"
            ") SELECT * FROM grouped",
        )
        step = next(item for item in steps if item["detail"] == "SCAN grouped")

        self.assertEqual(step["kind"], "coroutine_scan")
        self.assertEqual(step["summary"], "扫描协程结果 grouped")
        self.assertFalse(step["full_scan"])
        self.assertNotIn("grouped", summarize_query_plan(steps)["scanned_tables"])

    def test_unknown_plan_node_keeps_raw_detail_without_interpretation(self):
        detail = "UNRECOGNIZED OPERATION records"

        class Cursor:
            def fetchall(self):
                return [(1, 0, 0, detail)]

        class Connection:
            def execute(self, statement, parameters):
                self.assert_statement = statement
                self.assert_parameters = parameters
                return Cursor()

        connection = Connection()
        step = explain_query_plan(connection, "SELECT 1")[0]

        self.assertEqual(connection.assert_statement, "EXPLAIN QUERY PLAN SELECT 1")
        self.assertEqual(connection.assert_parameters, {})
        self.assertEqual(step["detail"], detail)
        self.assertEqual(step["kind"], "other")
        self.assertEqual(step["summary"], detail)
        self.assertFalse(step["full_scan"])
        self.assertFalse(step["uses_index"])

    def test_cli_explanation_disclaims_timing_and_index_speed_guarantees(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE records(value INTEGER)")
        connection.execute("CREATE INDEX idx_records_value ON records(value)")
        steps = explain_query_plan(connection, "SELECT value FROM records WHERE value = 1")

        formatted = format_query_plan(steps)

        self.assertIn("不代表实际耗时", formatted)
        self.assertIn("使用索引也不保证查询更快", formatted)


if __name__ == "__main__":
    unittest.main()
