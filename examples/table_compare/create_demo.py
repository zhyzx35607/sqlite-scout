#!/usr/bin/env python3
"""生成两份可用于行数据比较的订单快照。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


BEFORE_ROWS = [
    (1001, "林晓", "已发货", 128.50, None, "旧系统-A"),
    (1002, "周宁", "待付款", 65.00, "等待确认", "旧系统-B"),
    (1003, "陈默", "已取消", 35.00, "地址待确认", "旧系统-C"),
    (1004, "赵晨", "处理中", 88.00, "电话确认中", "旧系统-D"),
    (1006, "顾宁", "已完成", 42.00, None, "旧系统-F"),
]

AFTER_ROWS = [
    (1001, "林晓", "已发货", 128.50, "地址已补录", "网页"),
    (1003, "陈默", "已处理", 35.00, None, "网页"),
    (1004, "赵晨", "已发货", 92.00, "电话确认完成", "网页"),
    (1005, "苏晴", "待发货", 120.00, "首笔订单", "网页"),
    (1006, "顾宁", "已完成", 42.00, None, "旧系统"),
]


def create_database(path: Path, rows: list[tuple[object, ...]], source_column: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            f"""CREATE TABLE orders (
                id INTEGER NOT NULL,
                customer TEXT,
                status TEXT,
                amount REAL,
                note TEXT,
                {source_column} TEXT
            )"""
        )
        connection.executemany(
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?)", rows
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="生成两份用于比较订单行数据的 SQLite 快照")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="快照输出目录（默认：本脚本所在目录）",
    )
    args = parser.parse_args()
    output_dir = args.output_dir.expanduser().resolve()
    before = output_dir / "before.db"
    after = output_dir / "after.db"
    create_database(before, BEFORE_ROWS, "legacy_source")
    create_database(after, AFTER_ROWS, "source")
    print(f"已生成订单快照：\n  对比前：{before}\n  对比后：{after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
