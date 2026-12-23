#!/usr/bin/env python3
"""生成用于 sqlite-scout related 命令的脱敏演示数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


DEFAULT_DATABASE = Path(__file__).resolve().with_name("related.sqlite")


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
    customer_id INTEGER NOT NULL,
    region TEXT NOT NULL,
    display_name TEXT NOT NULL,
    PRIMARY KEY (customer_id, region)
);
CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER,
    customer_region TEXT,
    status TEXT NOT NULL,
    FOREIGN KEY (customer_id, customer_region)
        REFERENCES customers (customer_id, region)
);
CREATE TABLE order_items (
    order_id INTEGER NOT NULL REFERENCES orders (order_id),
    line_no INTEGER NOT NULL,
    item_label TEXT NOT NULL,
    PRIMARY KEY (order_id, line_no)
);
"""


def create_demo_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    path = Path(destination).expanduser().resolve()
    if path.exists():
        raise FileExistsError(f"演示数据库已存在，拒绝覆盖：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA)
        connection.executemany(
            "INSERT INTO customers (customer_id, region, display_name) VALUES (?, ?, ?)",
            [
                (101, "华东", "示例客户甲"),
                (102, "华南", "示例客户乙"),
            ],
        )
        connection.executemany(
            "INSERT INTO orders (order_id, customer_id, customer_region, status) "
            "VALUES (?, ?, ?, ?)",
            [
                (5001, 101, "华东", "已完成"),
                (5002, 101, "华东", "已发货"),
                (5003, 102, "华南", "待付款"),
            ],
        )
        connection.executemany(
            "INSERT INTO order_items (order_id, line_no, item_label) VALUES (?, ?, ?)",
            [
                (5001, 1, "演示商品甲"),
                (5001, 2, "演示商品乙"),
                (5002, 1, "演示商品丙"),
            ],
        )
    return path


def main() -> int:
    parser = ChineseArgumentParser(description="生成 related 命令的合成 SQLite 示例数据库")
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="输出数据库路径")
    args = parser.parse_args()
    print(f"演示数据库已生成：{create_demo_database(args.output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
