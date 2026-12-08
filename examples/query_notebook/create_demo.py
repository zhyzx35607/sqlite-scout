#!/usr/bin/env python3
"""生成查询笔记客户订单示例数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


DEFAULT_DATABASE = Path(__file__).resolve().with_name("orders.sqlite")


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


SCHEMA = """
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY,
    customer_name TEXT NOT NULL,
    region TEXT NOT NULL
);
CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    order_date TEXT NOT NULL,
    status TEXT NOT NULL,
    total_amount REAL NOT NULL
);
CREATE INDEX idx_orders_customer_date ON orders(customer_id, order_date);
"""


def create_demo_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA)
        connection.executemany(
            "INSERT INTO customers(customer_id, customer_name, region) VALUES (?, ?, ?)",
            [
                (101, "林晓", "上海"),
                (102, "周宁", "杭州"),
                (103, "陈默", "深圳"),
            ],
        )
        connection.executemany(
            "INSERT INTO orders(order_id, customer_id, order_date, status, total_amount) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (5001, 101, "2025-03-10", "已完成", 178.00),
                (5002, 101, "2025-03-18", "已发货", 528.00),
                (5003, 101, "2025-04-02", "已完成", 219.00),
                (5004, 102, "2025-03-12", "待付款", 349.00),
                (5005, 102, "2025-03-26", "已完成", 89.00),
                (5006, 103, "2025-03-20", "已完成", 599.00),
            ],
        )
    return path


def main() -> int:
    parser = ChineseArgumentParser(description="生成客户订单参数查询示例数据库")
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="输出数据库路径")
    args = parser.parse_args()
    print(f"示例数据库已生成：{create_demo_database(args.output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
