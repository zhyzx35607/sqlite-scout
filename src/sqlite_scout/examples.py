"""生成原创订单示例数据库。"""
from __future__ import annotations

import sqlite3
from pathlib import Path


SCHEMA = """
CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    city TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price REAL NOT NULL CHECK (price >= 0)
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    order_date TEXT NOT NULL,
    status TEXT NOT NULL,
    total_amount REAL NOT NULL CHECK (total_amount >= 0)
);
CREATE TABLE order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price REAL NOT NULL CHECK (unit_price >= 0)
);
CREATE INDEX idx_orders_customer ON orders(customer_id);
CREATE INDEX idx_order_items_order ON order_items(order_id);
"""


def create_demo_database(path: str | Path, *, overwrite: bool = False) -> Path:
    destination = Path(path).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not overwrite:
        # Validate that an existing file is at least a SQLite database.
        try:
            with sqlite3.connect(destination) as connection:
                connection.execute("PRAGMA schema_version").fetchone()
        except sqlite3.Error as exc:
            raise RuntimeError(f"示例数据库已存在但无法读取：{destination}") from exc
        return destination
    if destination.exists():
        destination.unlink()
    with sqlite3.connect(destination) as connection:
        connection.executescript(SCHEMA)
        connection.executemany(
            "INSERT INTO customers(id,name,email,city,created_at) VALUES (?,?,?,?,?)",
            [
                (1, "林晓", "lin.xiao@example.com", "上海", "2025-01-08"),
                (2, "周宁", "zhou.ning@example.com", "杭州", "2025-01-15"),
                (3, "陈默", "chen.mo@example.com", "深圳", "2025-02-02"),
                (4, "赵晨", "zhao.chen@example.com", "北京", "2025-02-20"),
                (5, "苏晴", "su.qing@example.com", "成都", "2025-03-03"),
            ],
        )
        connection.executemany(
            "INSERT INTO products(id,name,category,price) VALUES (?,?,?,?)",
            [
                (1, "轻量帆布包", "生活", 89.0),
                (2, "木纹保温杯", "生活", 129.0),
                (3, "机械键盘", "数码", 399.0),
                (4, "无线鼠标", "数码", 169.0),
                (5, "阅读灯", "家居", 219.0),
                (6, "旅行收纳袋", "生活", 59.0),
            ],
        )
        connection.executemany(
            "INSERT INTO orders(id,customer_id,order_date,status,total_amount) VALUES (?,?,?,?,?)",
            [
                (1001, 1, "2025-03-10", "已完成", 178.0),
                (1002, 2, "2025-03-11", "已发货", 528.0),
                (1003, 3, "2025-03-12", "待付款", 219.0),
                (1004, 1, "2025-03-13", "已完成", 568.0),
                (1005, 4, "2025-03-14", "已取消", 59.0),
                (1006, 5, "2025-03-15", "已完成", 258.0),
            ],
        )
        connection.executemany(
            "INSERT INTO order_items(id,order_id,product_id,quantity,unit_price) VALUES (?,?,?,?,?)",
            [
                (1, 1001, 1, 2, 89.0),
                (2, 1002, 3, 1, 399.0),
                (3, 1002, 4, 1, 169.0),
                (4, 1003, 5, 1, 219.0),
                (5, 1004, 2, 1, 129.0),
                (6, 1004, 3, 1, 399.0),
                (7, 1004, 6, 1, 59.0),
                (8, 1005, 6, 1, 59.0),
                (9, 1006, 2, 2, 129.0),
            ],
        )
    return destination
