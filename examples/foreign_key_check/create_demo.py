#!/usr/bin/env python3
"""生成用于检查 SQLite 外键约束的示例数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


DEFAULT_DATABASE = Path(__file__).resolve().with_name("foreign_keys.sqlite")

SCHEMA = """
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY,
    customer_name TEXT NOT NULL
);
CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    order_note TEXT NOT NULL
);
CREATE TABLE departments (
    region_code TEXT NOT NULL,
    department_id INTEGER NOT NULL,
    department_name TEXT NOT NULL,
    PRIMARY KEY (region_code, department_id)
);
CREATE TABLE "人员分配" (
    assignment_id INTEGER PRIMARY KEY,
    employee_name TEXT NOT NULL,
    region_code TEXT,
    department_id INTEGER,
    FOREIGN KEY (region_code, department_id)
        REFERENCES departments(region_code, department_id)
);
"""


def create_demo_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    """Create valid and invalid references for foreign-key inspection."""
    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.executescript(SCHEMA)
        connection.executemany(
            "INSERT INTO customers(customer_id, customer_name) VALUES (?, ?)",
            [(1, "林晓"), (2, "周宁")],
        )
        connection.executemany(
            "INSERT INTO orders(order_id, customer_id, order_note) VALUES (?, ?, ?)",
            [
                (5001, 1, "已有客户"),
                (5002, 999, "客户记录不存在"),
            ],
        )
        connection.executemany(
            "INSERT INTO departments(region_code, department_id, department_name) "
            "VALUES (?, ?, ?)",
            [
                ("east", 10, "产品部"),
                ("west", 20, "运营部"),
            ],
        )
        connection.executemany(
            'INSERT INTO "人员分配"'
            "(assignment_id, employee_name, region_code, department_id) "
            "VALUES (?, ?, ?, ?)",
            [
                (9001, "陈默", "east", 10),
                (9002, "李宁", "east", 99),
                (9003, "王敏", "east", None),
            ],
        )
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 SQLite 外键检查示例数据库")
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="输出数据库路径")
    args = parser.parse_args()
    print(f"外键检查示例数据库已生成：{create_demo_database(args.output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
