#!/usr/bin/env python3
"""生成用于表数据差异比较的 SQLite 示例数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


BEFORE_ROWS = [
    ("华东", 101, "林晓", "已付款", None, 0),
    ("华东", 102, "周宁", "待发货", "", 4),
    ("华南", 101, "陈默", "已收货", "已签收", 7),
    ("华北", 103, "赵晨", "待处理", None, 0),
]

AFTER_ROWS = [
    ("华东", 101, "林晓", "已付款", "已补录发票", 1),
    ("华南", 101, "陈默", "已收货", "已签收", 7),
    ("华北", 103, "赵晨", "已处理", None, 0),
    ("华东", 104, "苏晴", "待付款", "新建订单", 0),
]


def create_database(path: Path, rows: list[tuple[object, ...]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            '''CREATE TABLE "订单" (
                "门店" TEXT NOT NULL,
                "单号" INTEGER NOT NULL,
                "客户姓名" TEXT,
                "状态" TEXT,
                "备注" TEXT,
                "库存" INTEGER,
                PRIMARY KEY ("门店", "单号")
            )'''
        )
        connection.executemany(
            'INSERT INTO "订单" VALUES (?, ?, ?, ?, ?, ?)', rows
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="生成表数据差异比较用的中文 SQLite 示例数据库")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="数据库输出目录（默认：本脚本所在目录）",
    )
    output_dir = parser.parse_args().output_dir.expanduser().resolve()
    before = output_dir / "before.db"
    after = output_dir / "after.db"
    reordered = output_dir / "reordered.db"
    create_database(before, BEFORE_ROWS)
    create_database(after, AFTER_ROWS)
    create_database(reordered, list(reversed(BEFORE_ROWS)))
    print(
        f"已生成三份订单快照：\n  变化前：{before}\n  变化后：{after}"
        f"\n  仅插入顺序变化：{reordered}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
