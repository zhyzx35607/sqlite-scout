#!/usr/bin/env python3
"""生成字段分布与数据质量示例数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


DEFAULT_DATABASE = Path(__file__).resolve().with_name("orders.sqlite")

ORDERS = [
    (1, "华东", 120.5, 2, "已完成", "2025-03-01", "加急"),
    (2, "华东", 88.0, 1, "已发货", "2025-03-02", ""),
    (3, "华南", None, 3, "已完成", "2025-03-02", "补货"),
    (4, "华东", 250.0, 2, "已完成", "2025-03-03", "加急"),
    (5, None, 99.5, None, "待付款", None, None),
    (6, "华南", 88.0, 1, "已发货", "2025-03-04", "补货"),
    (7, "华北", 310.0, 4, "已完成", "2025-03-05", "加急"),
    (8, "华东", None, 1, "已取消", "2025-03-05", "加急"),
]


def create_demo_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    """重新生成包含数值、文本、重复值和空值的订单数据库。"""
    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                region TEXT,
                amount REAL,
                quantity INTEGER,
                status TEXT,
                order_date TEXT,
                note TEXT
            );
            """
        )
        connection.executemany(
            """INSERT INTO orders
               (order_id, region, amount, quantity, status, order_date, note)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ORDERS,
        )
    return path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="生成包含数值、文本、重复值和空值的字段分析演示数据库。",
        epilog=(
            "示例：\n"
            "  python3 examples/data_profile/create_demo.py\n"
            "  sqlite-scout profile examples/data_profile/orders.sqlite --table orders"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="数据库输出路径")
    args = parser.parse_args()
    print(f"字段分析示例数据库已生成：{create_demo_database(args.output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
