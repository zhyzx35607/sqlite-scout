#!/usr/bin/env python3
"""生成两份原创订单快照，供 CLI 与网页差异示例使用。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


BEFORE_ROWS = [
    (1001, "林晓", "已发货", 12800),
    (1002, "周宁", "待付款", 6500),
    (1003, "陈默", "已取消", 3500),
    (1004, "赵晨", "处理中", 8800),
]
AFTER_ROWS = [
    (1001, "林晓", "已发货", 12800),
    (1002, "周宁", "已付款", 6500),
    (1004, "赵晨", "已发货", 9200),
    (1005, "苏晴", "待发货", 12000),
    (1006, "陈默", "待发货", 5700),
]


def create_database(path: Path, rows: list[tuple[int, str, str, int]], extra_field: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            f"""CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer TEXT NOT NULL,
                status TEXT NOT NULL,
                total_cents INTEGER NOT NULL,
                {extra_field}
            )"""
        )
        connection.executemany(
            "INSERT INTO orders (order_id, customer, status, total_cents) VALUES (?, ?, ?, ?)", rows
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="生成两份原创订单数据库，供 SQLite 差异比较")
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
    create_database(before, BEFORE_ROWS, "legacy_note TEXT")
    create_database(after, AFTER_ROWS, "channel TEXT NOT NULL DEFAULT '网页'")
    print(f"已生成订单快照：\n  变化前：{before}\n  变化后：{after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
