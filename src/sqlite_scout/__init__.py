"""sqlite-scout：本地 SQLite 浏览、查询与导出工具。"""

from .db import DatabaseError, QueryResult, SQLiteReader, format_table, result_to_csv

__all__ = ["DatabaseError", "QueryResult", "SQLiteReader", "format_table", "result_to_csv"]
__version__ = "1.0.0"
