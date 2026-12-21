#!/usr/bin/env python3
"""生成用于体验外键关联浏览的演示数据库。

数据库包含指向复合主键的复合外键、空外键、悬空外键，以及没有声明外键的
``legacy_orders`` 表，便于在 SQLite Scout 中比较不同关联场景。
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


DEFAULT_DATABASE = Path(__file__).resolve().with_name("shop.db")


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
PRAGMA foreign_keys = OFF;
CREATE TABLE customers (
    customer_id INTEGER NOT NULL,
    region TEXT NOT NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    PRIMARY KEY (customer_id, region)
);
CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER,
    customer_region TEXT,
    order_date TEXT NOT NULL,
    status TEXT NOT NULL,
    total_amount REAL NOT NULL,
    FOREIGN KEY (customer_id, customer_region)
        REFERENCES customers(customer_id, region)
);
CREATE TABLE order_items (
    order_id INTEGER NOT NULL REFERENCES orders(order_id),
    line_no INTEGER NOT NULL,
    item_name TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price REAL NOT NULL,
    PRIMARY KEY (order_id, line_no)
);
-- 旧系统迁移数据没有声明外键，用于演示手动配置关联字段。
CREATE TABLE legacy_orders (
    legacy_order_id INTEGER PRIMARY KEY,
    legacy_customer_id INTEGER,
    legacy_customer_region TEXT,
    order_date TEXT NOT NULL,
    description TEXT NOT NULL
);
CREATE INDEX idx_orders_customer ON orders(customer_id, customer_region);
CREATE INDEX idx_order_items_order ON order_items(order_id);
CREATE INDEX idx_legacy_orders_customer ON legacy_orders(legacy_customer_id, legacy_customer_region);
"""


def create_demo_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA)
        connection.executemany(
            "INSERT INTO customers(customer_id,region,name,email) VALUES (?,?,?,?)",
            [
                (101, "上海", "林晓", "lin.xiao@example.com"),
                (102, "杭州", "周宁", "zhou.ning@example.com"),
                (103, "深圳", "陈默", "chen.mo@example.com"),
                (104, "成都", "无订单客户", "empty@example.com"),
            ],
        )
        # 关闭约束检查后保留 5999 的悬空复合外键，作为浏览演示数据。
        connection.executemany(
            "INSERT INTO orders(order_id,customer_id,customer_region,order_date,status,total_amount) "
            "VALUES (?,?,?,?,?,?)",
            [
                (5001, 101, "上海", "2025-03-10", "已完成", 178.0),
                (5002, 101, "上海", "2025-03-11", "已发货", 528.0),
                (5003, 102, "杭州", "2025-03-12", "待付款", 219.0),
                (5998, None, None, "2025-03-13", "未关联客户", 0.0),
                (5999, 999, "不存在的地区", "2025-03-13", "待核对", 59.0),
            ],
        )
        connection.executemany(
            "INSERT INTO order_items(order_id,line_no,item_name,quantity,unit_price) VALUES (?,?,?,?,?)",
            [
                (5001, 1, "轻量帆布包", 2, 89.0),
                (5001, 2, "木纹保温杯", 1, 129.0),
                (5002, 1, "机械键盘", 1, 399.0),
                (5003, 1, "阅读灯", 1, 219.0),
                (5999, 1, "旅行收纳袋", 1, 59.0),
            ],
        )
        connection.executemany(
            "INSERT INTO legacy_orders(legacy_order_id,legacy_customer_id,legacy_customer_region,order_date,description) "
            "VALUES (?,?,?,?,?)",
            [
                (8001, 101, "上海", "2024-12-18", "旧系统订单 A"),
                (8002, 101, "上海", "2024-12-20", "旧系统订单 B"),
                (8003, 102, "杭州", "2024-12-22", "旧系统订单 C"),
                (8998, None, None, "2024-12-28", "未填写客户"),
                (8999, 999, "不存在的地区", "2024-12-29", "客户待核对"),
            ],
        )
    return path


def main() -> int:
    parser = ChineseArgumentParser(description="生成外键关联浏览演示数据库")
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="输出数据库路径")
    args = parser.parse_args()
    print(f"演示数据库已生成：{create_demo_database(args.output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
