#!/usr/bin/env python3
"""由用户明确选择后，为订单示例库创建客户编号索引。"""

from __future__ import annotations

import argparse
import os
import sqlite3
from pathlib import Path


DEFAULT_DATABASE = (
    Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    / "sqlite-scout"
    / "query-plan"
    / "orders.sqlite"
)


class ChineseArgumentParser(argparse.ArgumentParser):
    def format_usage(self) -> str:
        return super().format_usage().replace("usage:", "用法：", 1)

    def format_help(self) -> str:
        return (
            super()
            .format_help()
            .replace("usage:", "用法：", 1)
            .replace("options:", "选项：")
            .replace("show this help message and exit", "显示此帮助信息并退出")
        )


def create_index(database: str | Path = DEFAULT_DATABASE) -> Path:
    path = Path(database).expanduser().resolve()
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_orders_customer_id ON orders(customer_id)"
        )
    return path


if __name__ == "__main__":
    parser = ChineseArgumentParser(description="在订单示例数据库中创建客户编号索引")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE, help="数据库路径")
    args = parser.parse_args()
    print(f"已在示例数据库中创建索引 idx_orders_customer_id：{create_index(args.database)}")
