#!/usr/bin/env python3
"""生成用于对比 SQLite 查询计划的示例数据库。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sqlite3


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


def create_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    """创建初始没有 customer_id 索引的订单示例表。"""
    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)

    orders = [
        (order_id, order_id % 100 + 1, f"客户{order_id % 100 + 1:03d}", (order_id * 17) % 5000)
        for order_id in range(1, 5001)
    ]

    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL,
                customer_name TEXT NOT NULL,
                total_amount INTEGER NOT NULL
            );
            """
        )
        connection.executemany(
            "INSERT INTO orders (order_id, customer_id, customer_name, total_amount) VALUES (?, ?, ?, ?)",
            orders,
        )

    return path


if __name__ == "__main__":
    parser = ChineseArgumentParser(description="生成查询计划演示用的 SQLite 数据库")
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="数据库输出路径")
    args = parser.parse_args()
    print(f"查询计划示例数据库已生成：{create_database(args.output)}")
