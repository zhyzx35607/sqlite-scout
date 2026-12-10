#!/usr/bin/env python3
"""生成用于对比 SQLite 查询计划的示例数据库。"""

from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3


DEFAULT_DATABASE = Path(__file__).resolve().with_name("orders.sqlite")


def create_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    """创建两张数据相同、索引不同的订单表。"""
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
            CREATE TABLE orders_without_index (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL,
                customer_name TEXT NOT NULL,
                total_amount INTEGER NOT NULL
            );
            CREATE TABLE orders_with_index (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL,
                customer_name TEXT NOT NULL,
                total_amount INTEGER NOT NULL
            );
            CREATE INDEX idx_orders_customer_id
                ON orders_with_index(customer_id);
            """
        )
        rows = "INSERT INTO {} (order_id, customer_id, customer_name, total_amount) VALUES (?, ?, ?, ?)"
        connection.executemany(rows.format("orders_without_index"), orders)
        connection.executemany(rows.format("orders_with_index"), orders)

    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成查询计划演示用的 SQLite 数据库")
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="数据库输出路径")
    args = parser.parse_args()
    print(f"查询计划示例数据库已生成：{create_database(args.output)}")
