#!/usr/bin/env python3
"""生成用于演示可视化条件筛选的原创订单数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from datetime import date, timedelta
from pathlib import Path


DEFAULT_DATABASE = Path(__file__).resolve().with_name("orders.db")


class ChineseArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args: object, **kwargs: object):
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)
        self.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")

    def format_usage(self) -> str:
        return super().format_usage().replace("usage:", "用法：", 1)

    def format_help(self) -> str:
        return super().format_help().replace("usage:", "用法：", 1).replace("options:", "选项：")


def create_demo_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)

    names = ("林晓", "陈默", "周宁", "林澄", "赵可", "林星")
    statuses = ("已完成", "已发货", "待付款", "已取消")
    start_date = date(2025, 1, 1)
    orders = []
    for index in range(240):
        order_number = index + 1
        remark = None if index % 4 in (0, 1) else f"第 {order_number} 笔订单备注"
        orders.append(
            (
                7001 + index,
                names[index % len(names)],
                (start_date + timedelta(days=index % 365)).isoformat(),
                float(80 + (index * 43) % 721),
                statuses[index % len(statuses)],
                remark,
            )
        )

    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer_name TEXT NOT NULL,
                order_date TEXT NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL,
                remark TEXT
            );
            CREATE INDEX idx_orders_customer_name ON orders(customer_name);
            CREATE INDEX idx_orders_order_date ON orders(order_date);
            """
        )
        connection.executemany(
            """INSERT INTO orders
               (order_id, customer_name, order_date, amount, status, remark)
               VALUES (?, ?, ?, ?, ?, ?)""",
            orders,
        )
    return path


def main() -> int:
    parser = ChineseArgumentParser(description="生成可视化筛选演示订单数据库")
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="数据库输出路径")
    args = parser.parse_args()
    print(f"示例数据库已生成：{create_demo_database(args.output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
