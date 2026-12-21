#!/usr/bin/env python3
"""生成跨表文本搜索示例数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


DEFAULT_DATABASE = Path(__file__).resolve().with_name("cross_table_search.sqlite")

SCHEMA = """
CREATE TABLE "客户 档案" (
    "客户编号" TEXT PRIMARY KEY,
    "客户姓名" TEXT NOT NULL,
    "联系备注" TEXT
);
CREATE TABLE "订单 明细" (
    "订单编号" TEXT NOT NULL,
    "行号" INTEGER NOT NULL,
    "商品名称" TEXT NOT NULL,
    "订单备注" TEXT,
    PRIMARY KEY ("订单编号", "行号")
);
CREATE TABLE "服务 记录" (
    "记录编号" INTEGER PRIMARY KEY,
    "客户编号" TEXT NOT NULL,
    "处理说明" TEXT NOT NULL
);
"""


def create_demo_database(destination: str | Path = DEFAULT_DATABASE) -> Path:
    """Create a small database with searchable text in several user tables."""
    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA)
        connection.executemany(
            'INSERT INTO "客户 档案" ("客户编号", "客户姓名", "联系备注") VALUES (?, ?, ?)',
            [
                ("C-001", "林晓", '负责“云杉计划”；关键字样例：100%_"安全"'),
                ("C-002", "周宁", "偏好邮件联系"),
            ],
        )
        connection.executemany(
            'INSERT INTO "订单 明细" ("订单编号", "行号", "商品名称", "订单备注") '
            "VALUES (?, ?, ?, ?)",
            [
                ("SO-1001", 1, "云杉智能终端", "发给林晓的设备"),
                ("SO-1001", 2, "备用电源", "云杉计划配套商品"),
                ("SO-1002", 1, "蓝牙键盘", "常规订单"),
            ],
        )
        connection.executemany(
            'INSERT INTO "服务 记录" ("记录编号", "客户编号", "处理说明") VALUES (?, ?, ?)',
            [
                (7001, "C-001", "已完成云杉设备安装，联系人林晓"),
                (7002, "C-002", "已完成常规咨询"),
            ],
        )
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成跨表文本搜索演示数据库")
    parser.add_argument("--output", type=Path, default=DEFAULT_DATABASE, help="输出数据库路径")
    args = parser.parse_args()
    print(f"跨表搜索示例数据库已生成：{create_demo_database(args.output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
