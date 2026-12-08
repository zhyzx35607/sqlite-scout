#!/usr/bin/env python3
"""生成分组汇总功能使用的订单示例数据库。"""

from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3


DEFAULT_DATABASE = Path(__file__).resolve().with_name("orders.db")

ORDERS = [
    (1, "华东", "笔记本", 1200),
    (2, "华东", "笔记本", 800),
    (3, "华东", "咖啡机", 300),
    (4, "华东", "咖啡机", None),
    (5, "华南", "笔记本", 1500),
    (6, "华南", "咖啡机", 600),
    (7, "华南", "咖啡机", 400),
    (8, "华北", "键盘", 200),
    (9, None, "笔记本", 1000),
    (10, None, "笔记本", None),
    (11, "华北", None, 50),
    (12, None, None, 100),
]


def create_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    """重新生成含有缺失地区、商品和金额的订单数据库。"""
    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            DROP TABLE IF EXISTS orders;
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                region TEXT,
                product TEXT,
                amount INTEGER
            );
            """
        )
        connection.executemany(
            "INSERT INTO orders (id, region, product, amount) VALUES (?, ?, ?, ?)",
            ORDERS,
        )
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成分组汇总演示用的订单数据库")
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="数据库输出路径")
    args = parser.parse_args()
    print(f"订单示例数据库已生成：{create_database(args.output)}")
