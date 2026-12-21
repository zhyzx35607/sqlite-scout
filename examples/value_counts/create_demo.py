#!/usr/bin/env python3
"""生成用于查看字段值频次的合成 SQLite 数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


ROWS = [
    ("电子产品", "已完成"),
    ("电子产品", "已完成"),
    ("电子产品", "待发货"),
    ("家居用品", "已完成"),
    ("家居用品", "已完成"),
    ("家居用品", "待发货"),
    ("服饰", "已完成"),
    ("服饰", "已取消"),
    ("电子产口", "已完成"),
    (None, "待处理"),
    ("", "已取消"),
]


def create_demo_database(destination: Path) -> Path:
    path = destination.expanduser().resolve()
    if path.exists():
        raise FileExistsError(f"输出文件已存在：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            'CREATE TABLE "商品 销售" '
            '("商品 类别" TEXT, "订单 状态" TEXT)'
        )
        connection.executemany(
            'INSERT INTO "商品 销售" ("商品 类别", "订单 状态") VALUES (?, ?)',
            ROWS,
        )
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成合成字段值频次示例数据库")
    parser.add_argument("--output", type=Path, required=True, help="新数据库的输出路径（不会覆盖已有文件）")
    args = parser.parse_args()
    try:
        database = create_demo_database(args.output)
    except FileExistsError as error:
        parser.error(str(error))
    print(f"已生成示例数据库：{database}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
