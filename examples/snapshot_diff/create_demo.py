#!/usr/bin/env python3
"""生成 SQLite 快照对比使用的两份小型示例数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


def create_database(path: Path, *, after: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        if after:
            connection.executescript(
                """
                CREATE TABLE customers (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    city TEXT NOT NULL,
                    tier TEXT NOT NULL DEFAULT '普通'
                );
                INSERT INTO customers VALUES
                    (1, '林晓', '上海', '金卡'),
                    (3, '周宁', '杭州', '普通');

                CREATE TABLE items (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    price INTEGER NOT NULL
                );
                INSERT INTO items VALUES
                    (1, '机械键盘', 150),
                    (2, '无线鼠标', 50),
                    (4, '扩展坞', 30);

                CREATE TABLE order_lines (
                    order_id INTEGER NOT NULL,
                    line_no INTEGER NOT NULL,
                    sku TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    PRIMARY KEY (order_id, line_no)
                );
                INSERT INTO order_lines VALUES
                    (100, 1, 'KB-01', 2),
                    (101, 1, 'MN-01', 1),
                    (102, 1, 'HD-01', 1);

                -- 故意不声明主键；演示时用 --key sync_items=source_ref 指定关联键。
                CREATE TABLE sync_items (
                    source_ref TEXT NOT NULL,
                    label TEXT NOT NULL,
                    quantity INTEGER NOT NULL
                );
                CREATE UNIQUE INDEX sync_items_source_ref ON sync_items(source_ref);
                INSERT INTO sync_items VALUES
                    ('erp-A', '库存商品 A', 5),
                    ('erp-C', '库存商品 C', 3);

                CREATE TABLE audit_log (
                    id INTEGER PRIMARY KEY,
                    message TEXT NOT NULL
                );
                INSERT INTO audit_log VALUES (1, '完成一次快照同步');
                """
            )
        else:
            connection.executescript(
                """
                CREATE TABLE customers (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL
                );
                INSERT INTO customers VALUES
                    (1, '林晓', 'lin@example.test'),
                    (2, '陈默', 'chen@example.test');

                CREATE TABLE items (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    price INTEGER NOT NULL
                );
                INSERT INTO items VALUES
                    (1, '机械键盘', 100),
                    (2, '无线鼠标', 50),
                    (3, '显示器', 900);

                CREATE TABLE order_lines (
                    order_id INTEGER NOT NULL,
                    line_no INTEGER NOT NULL,
                    sku TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    PRIMARY KEY (order_id, line_no)
                );
                INSERT INTO order_lines VALUES
                    (100, 1, 'KB-01', 1),
                    (100, 2, 'MN-01', 2),
                    (101, 1, 'MN-01', 1);

                -- 故意不声明主键，默认报告只提示如何指定关联键，不推测行映射。
                CREATE TABLE sync_items (
                    source_ref TEXT NOT NULL,
                    label TEXT NOT NULL,
                    quantity INTEGER NOT NULL
                );
                CREATE UNIQUE INDEX sync_items_source_ref ON sync_items(source_ref);
                INSERT INTO sync_items VALUES
                    ('erp-A', '库存商品 A', 1),
                    ('erp-B', '待下架商品 B', 2);

                CREATE TABLE legacy_notes (
                    id INTEGER PRIMARY KEY,
                    note TEXT NOT NULL
                );
                INSERT INTO legacy_notes VALUES (1, '旧系统备注表');
                """
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 SQLite 快照对比的两份中文示例数据库")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="数据库输出目录（默认：本脚本所在目录）",
    )
    args = parser.parse_args()
    output_dir = args.output_dir.expanduser().resolve()
    before = output_dir / "before.db"
    after = output_dir / "after.db"
    create_database(before, after=False)
    create_database(after, after=True)
    print(f"已生成快照样例：\n  {before}\n  {after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
