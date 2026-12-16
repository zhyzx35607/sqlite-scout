import unittest

from sqlite_scout.query_runner import _query_error


class ErrorWithOffset(Exception):
    def __init__(self, message: str, offset: int):
        super().__init__(message)
        self.sqlite_error_offset = offset


class QueryRunnerErrorTests(unittest.TestCase):
    def test_maps_stripped_utf8_offset_to_original_line_and_column(self) -> None:
        sql = " \tSELECT '雪',\r\n  FROM orders  "
        statement = sql.strip()
        offset = statement.encode("utf-8").index(b"FROM")

        error = _query_error(sql, ErrorWithOffset("syntax error", offset))

        self.assertEqual(error.location, {"line": 2, "column": 3})

    def test_does_not_guess_location_without_a_valid_offset(self) -> None:
        sql = "SELECT '雪' FRM orders"
        snow_offset = sql.encode("utf-8").index("雪".encode("utf-8"))
        invalid_utf8_offset = snow_offset + 1

        errors = [
            Exception("near 'FRM': syntax error"),
            ErrorWithOffset("syntax error", -1),
            ErrorWithOffset("syntax error", len(sql.encode("utf-8")) + 1),
            ErrorWithOffset("syntax error", invalid_utf8_offset),
            ErrorWithOffset("syntax error", True),
        ]

        for error in errors:
            with self.subTest(error=error):
                self.assertIsNone(_query_error(sql, error).location)


if __name__ == "__main__":
    unittest.main()
