#!/usr/bin/env python3
"""生成用于演示重复订单复核的本地 SQLite 数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


DEFAULT_DATABASE = Path(__file__).resolve().with_name("orders.sqlite")

SCHEMA = """
CREATE TABLE orders (
    "订单 编号" INTEGER PRIMARY KEY,
    "客户 姓名" TEXT NOT NULL,
    "收货 地址" TEXT NOT NULL,
    "商品 名称" TEXT NOT NULL,
    "订单 金额" REAL NOT NULL,
    "下单 日期" TEXT NOT NULL,
    "核对 状态" TEXT NOT NULL,
    "核对 说明" TEXT NOT NULL
);
"""

ROWS = [
    (
        1001,
        "林晓",
        "上海市浦东新区云杉路 8 号",
        "无线耳机",
        299.00,
        "2026-11-02",
        "待核对",
        "疑似重复导入",
    ),
    (
        1002,
        "林晓",
        "上海市浦东新区云杉路 8 号",
        "无线耳机",
        299.00,
        "2026-11-02",
        "待核对",
        "疑似重复导入",
    ),
    (
        1003,
        "林晓",
        "上海市浦东新区云杉路 8 号",
        "无线耳机",
        299.00,
        "2026-11-03",
        "待核对",
        "疑似重复导入",
    ),
    (
        1004,
        "周宁",
        "杭州市西湖区荷花街 16 号",
        "家用咖啡机",
        899.00,
        "2026-11-04",
        "待核对",
        "疑似重复导入",
    ),
    (
        1005,
        "周宁",
        "杭州市西湖区荷花街 16 号",
        "家用咖啡机",
        899.00,
        "2026-11-04",
        "待核对",
        "疑似重复导入",
    ),
    (
        1006,
        "陈默",
        "成都市武侯区锦江路 2 号",
        "机械键盘",
        459.00,
        "2026-11-05",
        "独立记录",
        "无需合并",
    ),
]


def create_demo_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    """重新生成六条原创订单记录的示例数据库。"""

    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA)
        connection.executemany(
            """
            INSERT INTO orders (
                "订单 编号", "客户 姓名", "收货 地址", "商品 名称",
                "订单 金额", "下单 日期", "核对 状态", "核对 说明"
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ROWS,
        )
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成重复订单复核演示数据库")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_DATABASE,
        help="SQLite 数据库输出路径（默认：本脚本目录下的 orders.sqlite）",
    )
    args = parser.parse_args()
    print(f"重复订单示例数据库已生成：{create_demo_database(args.output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
